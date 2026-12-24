"""Getting a certificate from Let's Encrypt (acme.py), against a made-up one that answers as RFC 8555 says."""
import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from lineagebox import acme

SITE = "https://le.test"
HOST = "maple-river-42.ourplace.test"
ACCOUNT = f"{SITE}/account/7"


def _bytes(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class LetsEncrypt:
    """The made-up server. Every request must be signed by the account's key, for its own address, with the nonce
    given last. It looks at the TXT record when told that it is up, says "processing" once before each answer, and
    signs what the certificate request asks for. checked: "valid" when the name's check was passed lately."""

    def __init__(self, checked="pending"):
        self.checked, self.asked, self.txt, self.nonces = checked, [], None, 0
        self.order = "pending"
        self.waits = {"/authz/1": 1, "/order/1": 1}
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.chain = ""

    def client(self) -> acme.Client:
        return acme.Client(f"{SITE}/directory", acme.new_key_pem(), settle=0,
                           http=httpx.Client(transport=httpx.MockTransport(self)))

    def _signed(self, request) -> dict | None:
        body = json.loads(request.content)
        protected = json.loads(_bytes(body["protected"]))
        assert request.headers["content-type"] == "application/jose+json"
        assert protected["url"] == str(request.url) and protected["nonce"] == f"n{self.nonces}"
        if request.url.path == "/new-account":
            self.jwk = protected["jwk"]
            x, y = (int.from_bytes(_bytes(self.jwk[k]), "big") for k in "xy")
            self.public = ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
        else:
            assert protected["kid"] == ACCOUNT
        signature = _bytes(body["signature"])
        self.public.verify(encode_dss_signature(int.from_bytes(signature[:32], "big"),
                                                int.from_bytes(signature[32:], "big")),
                           f"{body['protected']}.{body['payload']}".encode(), ec.ECDSA(hashes.SHA256()))
        return json.loads(_bytes(body["payload"])) if body["payload"] else None

    def _status(self, path: str, status: str) -> str:
        """"processing" the first time it is asked for, then how it came out."""
        if status in ("valid", "invalid") and self.waits.get(path):
            self.waits[path] -= 1
            return "processing"
        return status

    def _sign(self, csr: bytes) -> None:
        asked = x509.load_der_x509_csr(csr)
        names = asked.extensions.get_extension_for_class(x509.SubjectAlternativeName)
        assert names.value.get_values_for_type(x509.DNSName) == [HOST] and asked.is_signature_valid
        now = datetime.now(timezone.utc)
        self.chain = (x509.CertificateBuilder().subject_name(asked.subject).issuer_name(asked.subject)
                      .public_key(asked.public_key()).serial_number(x509.random_serial_number())
                      .not_valid_before(now).not_valid_after(now + timedelta(days=90))
                      .add_extension(names.value, critical=False).sign(self.key, hashes.SHA256())
                      .public_bytes(serialization.Encoding.PEM).decode())

    def __call__(self, request):
        path = request.url.path
        if path == "/directory":
            return httpx.Response(200, json={"newNonce": f"{SITE}/nonce", "newAccount": f"{SITE}/new-account",
                                             "newOrder": f"{SITE}/new-order"})
        headers = {}
        if path == "/nonce":
            status, body = 200, None
        else:
            sent = self._signed(request)
            self.asked.append(path)
            status, body = 200, {}
            if path == "/new-account":
                headers["Location"] = ACCOUNT
            elif path == "/new-order":
                assert sent == {"identifiers": [{"type": "dns", "value": HOST}]}
                headers["Location"] = f"{SITE}/order/1"
                body = {"status": self.order, "authorizations": [f"{SITE}/authz/1"], "finalize": f"{SITE}/finalize/1"}
            elif path == "/challenge/1":
                key = json.dumps(self.jwk, sort_keys=True, separators=(",", ":")).encode()
                proof = f"a-token.{acme.b64(hashlib.sha256(key).digest())}".encode()
                self.checked = "valid" if self.txt == acme.b64(hashlib.sha256(proof).digest()) else "invalid"
            elif path == "/authz/1":
                body = {"status": self._status(path, self.checked), "challenges": [
                    {"type": "http-01", "url": f"{SITE}/challenge/0", "token": "another-token"},
                    {"type": "dns-01", "url": f"{SITE}/challenge/1", "token": "a-token", **(
                        {"error": {"detail": "Incorrect TXT record found"}} if self.checked == "invalid" else {})}]}
            elif path == "/finalize/1":
                assert self.checked == "valid"
                self._sign(_bytes(sent["csr"]))
                self.order = "valid"
            elif path == "/order/1":
                body = {"status": self._status(path, self.order), "certificate": f"{SITE}/certificate/1"}
            elif path == "/certificate/1":
                assert request.headers["accept"] == "application/pem-certificate-chain"
                body = None
            else:
                raise AssertionError(path)
        self.nonces += 1
        headers["Replay-Nonce"] = f"n{self.nonces}"
        if body is None:
            return httpx.Response(status, text=self.chain, headers=headers)
        return httpx.Response(status, json=body, headers=headers)

    def publish(self, value):
        assert self.txt is None
        self.txt = value

    def unpublish(self):
        self.txt = None
        self.asked.append("record taken down")


@pytest.fixture(autouse=True)
def waited(monkeypatch):
    """No test waits: how long it would have."""
    seconds = []
    monkeypatch.setattr(acme.time, "sleep", seconds.append)
    return seconds


def test_a_certificate_is_made_for_the_name_once_its_record_is_seen(waited):
    le = LetsEncrypt()
    chain, key_pem = le.client().certificate(HOST, le.publish, le.unpublish)
    assert le.asked == ["/new-account", "/new-order", "/authz/1", "/challenge/1", "/authz/1", "/authz/1",
                        "record taken down", "/finalize/1", "/order/1", "/order/1", "/certificate/1"]
    assert waited == [0, 2.0, 2.0]  # the record's time to spread, then between looks at how it is going
    cert = x509.load_pem_x509_certificate(chain.encode())
    key = serialization.load_pem_private_key(key_pem.encode(), None)
    assert cert.public_key() == key.public_key()  # the key this machine made, which it never sent
    start, end = acme.lifetime(chain)
    assert 89 < (end - start) / 86400 < 91


def test_a_name_checked_lately_needs_no_record():
    le = LetsEncrypt(checked="valid")
    le.waits["/authz/1"] = 0
    assert "BEGIN CERTIFICATE" in le.client().certificate(HOST, le.publish, le.unpublish)[0]
    assert "/challenge/1" not in le.asked and "record taken down" not in le.asked


def test_a_check_turned_down_says_why_and_leaves_no_record():
    le = LetsEncrypt()
    with pytest.raises(acme.Problem, match=f"turned down the DNS check of {HOST}: Incorrect TXT record found"):
        le.client().certificate(HOST, lambda value: le.publish("something else"), le.unpublish)
    assert le.asked[-1] == "record taken down" and le.txt is None and "/finalize/1" not in le.asked


def test_a_check_that_never_ends_is_given_up_on(monkeypatch):
    le = LetsEncrypt()
    le.waits["/authz/1"] = 1000
    now = iter(range(0, 100_000, 10))
    monkeypatch.setattr(acme.time, "monotonic", lambda: next(now))
    with pytest.raises(acme.Problem, match="took too long with the DNS check"):
        le.client().certificate(HOST, le.publish, le.unpublish)
    assert le.txt is None and le.asked.count("/authz/1") < 20
