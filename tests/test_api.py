"""The API and MCP endpoint for apps (routes/api.py, api_tools.py) and letting apps in (apps.py, routes/connect.py):
an app connects through the person's browser and gets its tokens, a token acts as its account and no more, one that
may only look changes nothing, and what a family history needs (its scans, their words, who is on which page, a
family tree file, the fixes after) can all be done through it. The leak sweep of a member's token is in
test_access_web.py."""
import base64
import io
import json
import re
import sys
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from lineagebox import accounts, apps, historical, ingest, paper_reading, paper_search, scan, settings
from lineagebox.web import api_tools
from lineagebox.web import app as webapp
from lineagebox.web import common
from tests import family_fixture as fx
from tests.conftest import LAN, write_jpeg

APP = {"X-Requested-With": "lineagebox"}
VERIFIER = "a-verifier-long-enough-to-be-a-pkce-code-verifier-0123456789"
BACK = "http://127.0.0.1:33418/callback"


def _jpeg(color: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 48), color).save(out, "JPEG")
    return out.getvalue()


def _accounts_on(con, cfg):
    pid = con.execute("INSERT INTO person(name) VALUES ('Sam Miller')").lastrowid
    con.commit()
    sam = fx.account(con, pid, "sam@example.com", "admin")
    settings.save(con, cfg, {"accounts_enabled": True})
    return sam


def _browser(cfg, con, account):
    c = TestClient(webapp.create_app(cfg), client=LAN, follow_redirects=False)
    c.cookies.set(accounts.COOKIE, accounts.new_session(con, account["id"], 30))
    return c


def _connect(browser, app, scope="write", back=BACK):
    """Register an app, let it in in the browser, and trade the code: the app's tokens."""
    made = app.post("/oauth/register", json={"client_name": "Test Assistant", "redirect_uris": [BACK]})
    assert made.status_code == 201, made.text
    client_id = made.json()["client_id"]
    challenge = apps.challenge_of(VERIFIER)
    query = {"response_type": "code", "client_id": client_id, "redirect_uri": back, "code_challenge": challenge,
             "code_challenge_method": "S256", "state": "xyz", "scope": scope}
    page = browser.get("/oauth/authorize?" + urlencode(query))
    assert page.status_code == 200 and "Test Assistant" in page.text and "Let it in" in page.text
    go = browser.post("/api/oauth/approve", headers=APP, json={
        "client_id": client_id, "redirect_uri": back, "code_challenge": challenge, "state": "xyz",
        "scope": scope}).json()["go"]
    assert go.startswith(back + "?")
    answer = parse_qs(urlsplit(go).query)
    assert answer["state"] == ["xyz"] and answer["iss"] == ["http://testserver"]
    tokens = app.post("/oauth/token", data={"grant_type": "authorization_code", "code": answer["code"][0],
                                            "redirect_uri": back, "client_id": client_id,
                                            "code_verifier": VERIFIER})
    assert tokens.status_code == 200, tokens.text
    return client_id, answer["code"][0], tokens.json()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _tools(cfg, con, account_id=None, scope="write"):
    """The tools as an assistant uses them, through MCP: tool("find_people", q="ann") is the tool's answer (or, with
    refused=True, what it was refused with)."""
    http = TestClient(webapp.create_app(cfg), client=LAN, headers=_auth(apps.make_token(con, account_id, "it", scope)))

    def tool(name, /, refused=False, **arguments):
        r = http.post("/mcp", json=_call(name, **arguments))
        assert r.status_code == 200, r.text
        result = r.json()["result"]
        assert bool(result.get("isError")) == refused, result["content"][0]["text"][:300]
        return result["content"][0]["text"] if refused else result["structuredContent"]
    tool.http = http
    return tool


def _call(name, /, **arguments) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}


def _scans(con, n: int) -> list[int]:
    """n more photos in the catalog, as the worker leaves them: rows alone, for papers of many pages."""
    image = dict(con.execute("SELECT * FROM image WHERE media = 'photo' AND error IS NULL LIMIT 1").fetchone())
    file = dict(con.execute("SELECT * FROM file WHERE image_id = ?", (image["id"],)).fetchone())
    folder = file["path"].rpartition("/")[0]
    ids = []

    def put(table: str, row: dict) -> int:
        row = {k: x for k, x in row.items() if k != "id"}
        return con.execute(f"INSERT INTO {table}({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                           tuple(row.values())).lastrowid
    for i in range(n):
        ids.append(put("image", image | {"sha256": f"{i:064x}"}))
        put("file", file | {"image_id": ids[-1], "path": f"{folder}/scan-{i:04d}.jpg"})
    con.commit()
    return ids


def test_an_app_connects_through_the_browser(cfg, con):
    """The way an MCP client signs in: turned away with where to read how, it registers itself, the person lets it
    in in their browser, and it trades the code (with PKCE) for its tokens, which it refreshes; taken back, they stop."""
    sam = _accounts_on(con, cfg)
    app = TestClient(webapp.create_app(cfg), client=LAN, follow_redirects=False)
    assert app.get("/api/v1/me").headers["www-authenticate"] == \
        'Bearer resource_metadata="http://testserver/.well-known/oauth-protected-resource"'
    turned = app.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert turned.status_code == 401
    assert turned.headers["www-authenticate"] == \
        'Bearer resource_metadata="http://testserver/.well-known/oauth-protected-resource/mcp"'
    resource = app.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == "http://testserver/mcp" and resource["authorization_servers"] == ["http://testserver"]
    server = app.get("/.well-known/oauth-authorization-server").json()
    assert server["registration_endpoint"] == "http://testserver/oauth/register"
    assert server["code_challenge_methods_supported"] == ["S256"]
    # an app may be sent back only to https, this computer, or its own scheme
    for bad in (["javascript:alert(1)"], ["http://evil.example/cb"], ["data:text/html,x"], [], "x"):
        r = app.post("/oauth/register", json={"client_name": "Bad", "redirect_uris": bad})
        assert r.status_code == 400 and r.json()["error"] == "invalid_redirect_uri", bad
    assert apps.redirect_allowed("https://claude.ai/api/mcp/auth_callback")
    assert apps.redirect_allowed("cursor://anysphere.cursor-retrieval/oauth/callback")

    browser = _browser(cfg, con, sam)
    # nobody signed in: the sign-in page first, then back to this one
    away = app.get("/oauth/authorize?client_id=x")
    assert away.status_code == 303 and away.headers["location"].startswith("/signin?next=%2Foauth%2Fauthorize")
    # an app not registered, or an address it didn't register, is never sent anything
    assert browser.get("/oauth/authorize?client_id=nobody&redirect_uri=" + BACK).status_code == 400
    client_id, code, tokens = _connect(browser, app)
    assert tokens["token_type"] == "Bearer" and tokens["scope"] == "write"
    assert tokens["access_token"].startswith("lba_") and tokens["refresh_token"].startswith("lbr_")
    other = browser.get("/oauth/authorize?" + urlencode({"client_id": client_id, "redirect_uri": "https://evil.example/cb",
                                                        "response_type": "code"}))
    assert other.status_code == 400 and "didn&#39;t register" in other.text
    # the code is used once
    again = app.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": BACK,
                                           "client_id": client_id, "code_verifier": VERIFIER})
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"
    me = app.get("/api/v1/me", headers=_auth(tokens["access_token"])).json()
    assert me["you"]["email"] == "sam@example.com" and me["you"]["role"] == "admin" and me["scope"] == "write"
    # a session cookie is no way in here, only a token
    assert browser.get("/api/v1/me").status_code == 401
    # refreshed: new tokens, the old ones no good
    fresh = app.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                                           "client_id": client_id}).json()
    assert fresh["access_token"] != tokens["access_token"]
    assert app.get("/api/v1/me", headers=_auth(tokens["access_token"])).status_code == 401
    assert app.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                                          "client_id": client_id}).status_code == 400
    assert app.get("/api/v1/me", headers=_auth(fresh["access_token"])).status_code == 200
    # an app on this computer listens on whichever port is free
    _, _, on_another_port = _connect(browser, app, back="http://127.0.0.1:5555/callback")
    assert on_another_port["access_token"]
    # a wrong verifier is refused
    made = app.post("/oauth/register", json={"client_name": "X", "redirect_uris": [BACK]}).json()["client_id"]
    code = apps.new_code(con, made, sam["id"], BACK, apps.challenge_of(VERIFIER), "read")
    assert app.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": BACK,
                                          "client_id": made, "code_verifier": VERIFIER[::-1]}).status_code == 400
    # No: back to the app with no
    no = browser.post("/api/oauth/approve", headers=APP, json={"client_id": client_id, "redirect_uri": BACK,
                                                               "code_challenge": "x" * 43, "allow": False}).json()
    assert parse_qs(urlsplit(no["go"]).query)["error"] == ["access_denied"]
    # Connected apps lists it, and taking it back stops it at once
    page = browser.get("/connected-apps").text
    assert "Test Assistant" in page and "/mcp" in page
    grant = apps.listing(con, sam["id"])[-1]
    assert browser.post(f"/api/connected-apps/{grant['id']}/remove", headers=APP).status_code == 200
    assert app.get("/api/v1/me", headers=_auth(fresh["access_token"])).status_code == 401


def _registered(app, back=BACK) -> str:
    return app.post("/oauth/register", json={"client_name": "Test Assistant", "redirect_uris": [back]}).json()["client_id"]


def test_a_used_refresh_token_sent_again_ends_the_grant(cfg, con):
    """Whoever sends a refresh token that was used up a while ago has a copy, or the one who used it did: the grant
    ends for both, and the Status page says so. Sent again at once (an answer that got lost), it is only refused."""
    sam = _accounts_on(con, cfg)
    app = TestClient(webapp.create_app(cfg), client=LAN, follow_redirects=False)
    client_id, _, tokens = _connect(_browser(cfg, con, sam), app)
    refresh = lambda token: app.post("/oauth/token", data={  # noqa: E731
        "grant_type": "refresh_token", "refresh_token": token, "client_id": client_id})
    stolen, newer = tokens["refresh_token"], refresh(tokens["refresh_token"]).json()
    assert refresh(stolen).status_code == 400  # at once: the newer ones go on
    newest = refresh(newer["refresh_token"])
    assert newest.status_code == 200 and refresh(f"{stolen}x").status_code == 400
    con.execute("UPDATE api_grant SET access_expires = '2000-01-01T00:00:00'")  # hours later
    con.commit()
    assert refresh("lbr_nobody.x").status_code == 400 and len(apps.listing(con, sam["id"])) == 1
    assert refresh(stolen).status_code == 400  # two refreshes behind, and still known as this grant's
    assert apps.listing(con, sam["id"]) == [] and refresh(newest.json()["refresh_token"]).status_code == 400
    assert "was disconnected" in con.execute("SELECT message FROM activity ORDER BY id DESC").fetchone()[0]
    # one given before refresh tokens had a part of their grant's goes on, and has one from then
    _, _, tokens = _connect(_browser(cfg, con, sam), app)
    con.execute("UPDATE api_grant SET refresh_hash = ?", (accounts.token_hash("lbr_older"),))
    client_id = con.execute("SELECT client_id FROM api_grant").fetchone()[0]
    con.commit()
    assert "." in refresh("lbr_older").json()["refresh_token"] and refresh("lbr_older").status_code == 400


def test_a_code_or_refresh_token_sent_twice_at_once_works_once(cfg, con):
    """Two requests with the same code, or the same refresh token, that both read it before either has used it: one
    gets tokens, and the other is refused rather than handed a second way in, or tokens that no longer work."""
    from lineagebox import db
    sam = _accounts_on(con, cfg)
    client_id = apps.register(con, "Test Assistant", [BACK])["client_id"]
    code = apps.new_code(con, client_id, sam["id"], BACK, apps.challenge_of(VERIFIER), "read")

    class Behind:
        """The second request's connection: another gets in between its reading and its writing."""
        def __init__(self, other):
            self.c, self.other = db.connect(cfg, migrate_schema=False), other

        def execute(self, sql, args=()):
            found = self.c.execute(sql, args)
            if self.other is None or not sql.startswith("SELECT"):
                return found
            row, other, self.other = found.fetchone(), self.other, None
            self.got = other()
            return type("Found", (), {"fetchone": lambda _: row})()

        def __getattr__(self, name):
            return getattr(self.c, name)

    second = Behind(lambda: apps.take_code(con, code, client_id, BACK, VERIFIER))
    with pytest.raises(apps.Problem, match="used already"):
        apps.take_code(second, code, client_id, BACK, VERIFIER)
    assert len(apps.listing(con, sam["id"])) == 1
    third = Behind(lambda: apps.refresh(con, second.got["refresh_token"], client_id))
    with pytest.raises(apps.Problem):
        apps.refresh(third, second.got["refresh_token"], client_id)
    assert apps.token_account(con, third.got["access_token"], True)["account"]["id"] == sam["id"]
    second.close(), third.close()


def test_a_refused_app_is_told_who_answers(cfg, con):
    """The metadata says every answer has iss (RFC 9207), so that an app can tell whose it is: a No and a request that
    doesn't fit have it too."""
    sam = _accounts_on(con, cfg)
    browser = _browser(cfg, con, sam)
    client_id = _registered(browser)
    asked = {"client_id": client_id, "redirect_uri": BACK, "code_challenge": "x" * 43, "state": "a"}
    no = browser.post("/api/oauth/approve", headers=APP, json={**asked, "allow": False}).json()["go"]
    kind = browser.get("/oauth/authorize?" + urlencode({**asked, "response_type": "token"})).headers["location"]
    pkce = browser.get("/oauth/authorize?" + urlencode({**asked, "response_type": "code"})).headers["location"]
    for go, error in ((no, "access_denied"), (kind, "unsupported_response_type"), (pkce, "invalid_request")):
        said = parse_qs(urlsplit(go).query)
        assert (said["error"], said["state"], said["iss"]) == ([error], ["a"], ["http://testserver"])


def test_signing_in_on_the_way_to_letting_an_app_in(cfg, con):
    """However long the state and the address an app sends along are (up to what authorize takes), signing in first, in
    any way, comes back to the page that lets it in."""
    _accounts_on(con, cfg)
    here = "https://photos.example.com"  # over HTTPS, by its name: where passkeys work
    settings.save(con, cfg, {"google_client_id": "1-a.apps.googleusercontent.com", "google_client_secret": "x",
                             "public_url": here, "allowed_hosts": ["photos.example.com"],
                             "trusted_proxies": "172.18.0.0/16"})
    app = TestClient(webapp.create_app(cfg), client=LAN, base_url=here, follow_redirects=False)
    back = "https://assistant.example.com/" + "a" * 470
    away = app.get("/oauth/authorize?" + urlencode({
        "response_type": "code", "client_id": _registered(app, back), "redirect_uri": back, "code_challenge": "c" * 43,
        "code_challenge_method": "S256", "state": "s" * 1000, "scope": "read write"}))
    where = parse_qs(urlsplit(away.headers["location"]).query)["next"][0]
    assert len(where) > 1600 and where.startswith("/oauth/authorize?")
    page = app.get(away.headers["location"]).text
    assert "s" * 1000 in page
    by_passkey = app.post("/auth/passkey/start", headers=APP, json={"next": where})
    assert by_passkey.status_code == 200, by_passkey.text
    assert "don't go together" in app.post("/auth/local", headers=APP, json={
        "email": "sam@example.com", "code": "000000", "next": where}).json()["detail"]
    at_google = app.get("/auth/google?" + urlencode({"next": where}))
    longest = app.get("/auth/google?" + urlencode({"next": "/" + "x" * (common.NEXT_MOST - 1)}))
    for r in (by_passkey, at_google, longest):  # kept in a cookie meanwhile, which has to fit
        cookie = r.headers["set-cookie"].split(";")[0]
        assert cookie.startswith("__Host-") and 2000 < len(cookie) < 4096
    # longer than any: they sign in all the same, and go Home
    too_long = app.get("/signin?" + urlencode({"next": "/" + "x" * common.NEXT_MOST}))
    assert too_long.status_code == 200 and "xxx" not in too_long.text


def test_letting_an_app_in_needs_a_recent_sign_in(cfg, con):
    """A token is a lasting way in: as for a passkey, only soon after signing in (common.recently_signed_in)."""
    sam = _accounts_on(con, cfg)
    browser = _browser(cfg, con, sam)
    con.execute("UPDATE session SET created_at = '2020-01-01T00:00:00', first_sign_in = 0")
    con.commit()
    app = TestClient(webapp.create_app(cfg), client=LAN)
    client_id = app.post("/oauth/register", json={"client_name": "Late", "redirect_uris": [BACK]}).json()["client_id"]
    browser = _browser(cfg, con, sam)  # a new app, so the session isn't kept from before
    con.execute("UPDATE session SET created_at = '2020-01-01T00:00:00', first_sign_in = 0")
    con.commit()
    page = browser.get("/oauth/authorize?" + urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": BACK,
        "code_challenge": apps.challenge_of(VERIFIER), "code_challenge_method": "S256"}))
    assert "sign out and in again first" in page.text and "Let it in" not in page.text
    r = browser.post("/api/oauth/approve", headers=APP, json={"client_id": client_id, "redirect_uri": BACK,
                                                              "code_challenge": apps.challenge_of(VERIFIER)})
    assert r.status_code == 400 and "sign out and in again" in r.json()["detail"]
    assert browser.post("/api/connected-apps/token", headers=APP, json={"name": "x"}).status_code == 400


@pytest.mark.parametrize("whose, back, minutes, refused", [
    ("ours", BACK, 0, None), ("ours", BACK, apps.CODE_MINUTES + 1, "ran out"),
    ("another", BACK, 0, "another app"), ("ours", BACK + "/x", 0, "another address")])
def test_a_code_is_good_for_its_app_its_address_and_a_few_minutes(cfg, con, whose, back, minutes, refused):
    sam = _accounts_on(con, cfg)
    ids = {name: apps.register(con, name, [BACK])["client_id"] for name in ("ours", "another")}
    code = apps.new_code(con, ids["ours"], sam["id"], BACK, apps.challenge_of(VERIFIER), "write")
    con.execute("UPDATE api_code SET expires_at = ?", (apps._later(minutes=apps.CODE_MINUTES - minutes),))
    con.commit()
    if refused is None:
        assert apps.take_code(con, code, ids[whose], back, VERIFIER)["access_token"]
        return
    with pytest.raises(apps.Problem, match=refused):
        apps.take_code(con, code, ids[whose], back, VERIFIER)
    assert apps.listing(con, sam["id"]) == []


def test_an_apps_tokens_end(cfg, con):
    """An access token after its hours, a refresh token after its days or from another app, both once the account is
    switched off, and a token made for the house once there are accounts."""
    for_the_house = apps.make_token(con, None, "Before accounts", "write")
    assert apps.token_account(con, for_the_house, False)["account"] is None
    sam = _accounts_on(con, cfg)
    assert apps.token_account(con, for_the_house, True) is None
    app = TestClient(webapp.create_app(cfg), client=LAN, follow_redirects=False)
    client_id, _, tokens = _connect(_browser(cfg, con, sam), app)
    another = apps.register(con, "Another app", [BACK])["client_id"]
    answers = lambda: app.get("/api/v1/me", headers=_auth(tokens["access_token"])).status_code  # noqa: E731
    refresh = lambda client: app.post("/oauth/token", data={  # noqa: E731
        "grant_type": "refresh_token", "refresh_token": tokens["refresh_token"], "client_id": client}).status_code

    def change(sql):
        con.execute(sql)
        con.commit()
    assert answers() == 200 and refresh(another) == 400
    change("UPDATE api_grant SET refresh_expires = '2020-01-01T00:00:00' WHERE client_id IS NOT NULL")
    assert answers() == 200 and refresh(client_id) == 400
    change("UPDATE api_grant SET refresh_expires = '9999-01-01T00:00:00' WHERE client_id IS NOT NULL")
    change("UPDATE account SET disabled_at = '2026-01-01T00:00:00'")
    assert answers() == 401
    change("UPDATE account SET disabled_at = NULL")
    change("UPDATE api_grant SET access_expires = '2020-01-01T00:00:00' WHERE client_id IS NOT NULL")
    assert answers() == 401 and refresh(client_id) == 200  # the app goes on with new ones


def test_only_apps_nobody_let_in_are_forgotten(cfg, con):
    """A day after an app registered itself, unless someone let it in."""
    sam = _accounts_on(con, cfg)
    app = TestClient(webapp.create_app(cfg), client=LAN, follow_redirects=False)
    let_in, _, _ = _connect(_browser(cfg, con, sam), app)
    never = apps.register(con, "Never let in", [BACK])["client_id"]
    con.execute("UPDATE api_client SET created_at = '2020-01-01T00:00:00'")
    con.commit()
    new = apps.register(con, "New", [BACK])["client_id"]
    assert [bool(apps.client(con, x)) for x in (let_in, never, new)] == [True, False, True]


def test_a_token_that_may_only_look(cfg, con):
    """Without family accounts the house lets an app in, from home; a token that may only look changes nothing, by
    the API or by MCP, and a house token stops when accounts are turned on."""
    home = TestClient(webapp.create_app(cfg), client=LAN)
    client_id = home.post("/oauth/register", json={"client_name": "Home helper",
                                                   "redirect_uris": [BACK]}).json()["client_id"]
    asked = home.get("/oauth/authorize?" + urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": BACK,
        "code_challenge": apps.challenge_of(VERIFIER), "code_challenge_method": "S256"})).text
    assert "this home's LineageBox" in asked and 'value="read" checked' in asked  # look only, unless asked
    assert "family tree file, which can't be undone" in asked  # what an admin's may do that has no Undo
    go = home.post("/api/oauth/approve", headers=APP, json={"client_id": client_id, "redirect_uri": BACK,
                                                            "code_challenge": apps.challenge_of(VERIFIER)}).json()
    assert "code=" in go["go"] and apps.listing(con, None) == []  # its tokens come when it trades the code
    made = home.post("/api/connected-apps/token", headers=APP, json={"name": "My script", "scope": "read"}).json()
    token = re.search(r"<code>(lbt_[\w-]+)</code>", made["html"])[1]
    assert "My script" in home.get("/connected-apps").text
    me = home.get("/api/v1/me", headers=_auth(token)).json()
    assert me["scope"] == "read" and me["you"]["email"] is None and me["admin_tools"]
    r = home.post("/api/v1/people", headers=_auth(token), json={"name": "Ann Baker"})
    assert r.status_code == 403 and "look only" in r.json()["detail"]
    listed = home.post("/mcp", headers=_auth(token), json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = {t["name"] for t in listed.json()["result"]["tools"]}
    assert "find_people" in names and "add_person" not in names and "merge_people" not in names
    called = home.post("/mcp", headers=_auth(token), json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                                           "params": {"name": "add_person",
                                                                      "arguments": {"name": "Ann Baker"}}}).json()
    assert called["result"]["isError"] and con.execute("SELECT count(*) FROM person").fetchone()[0] == 0
    # away from home, nothing is answered without accounts, as for the site
    away = TestClient(webapp.create_app(cfg), client=("203.0.113.9", 5000))
    assert away.get("/api/v1/me", headers=_auth(token)).status_code == 403
    _accounts_on(con, cfg)
    assert TestClient(webapp.create_app(cfg), client=LAN).get("/api/v1/me", headers=_auth(token)).status_code == 401


def test_the_mcp_endpoint(cfg, con):
    """MCP's Streamable HTTP: initialize, notifications, ping, tools/list and tools/call answered as JSON-RPC, a
    batch too; a page on another site is refused, and there is no stream to GET."""
    token = apps.make_token(con, None, "mcp", "write")
    c = TestClient(webapp.create_app(cfg), client=LAN)
    h = _auth(token)
    rpc = lambda method, params=None, id_=1: c.post("/mcp", headers=h, json={  # noqa: E731
        "jsonrpc": "2.0", "id": id_, "method": method, **({"params": params} if params is not None else {})})
    init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "test", "version": "1"}}).json()["result"]
    assert init["protocolVersion"] == "2025-06-18" and init["serverInfo"]["name"] == "lineagebox"
    assert "make_paper" in init["instructions"] and init["capabilities"] == {"tools": {"listChanged": False}}
    assert rpc("initialize", {"protocolVersion": "1999-01-01"}).json()["result"]["protocolVersion"] == "2025-11-25"
    assert c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    assert rpc("ping").json() == {"jsonrpc": "2.0", "id": 1, "result": {}}
    tools = {t["name"]: t for t in rpc("tools/list").json()["result"]["tools"]}
    assert len(tools) == len(api_tools.TOOLS) and tools["find_people"]["annotations"]["readOnlyHint"]
    assert tools["merge_people"]["annotations"]["destructiveHint"]
    assert tools["make_paper"]["inputSchema"]["required"] == ["image_ids", "kind", "title"]
    added = rpc("tools/call", {"name": "add_person", "arguments": {"name": "Ann Baker", "sex": "female"}}).json()
    pid = added["result"]["structuredContent"]["person_id"]
    found = rpc("tools/call", {"name": "find_people", "arguments": {"q": "ann"}}).json()["result"]
    assert [p["id"] for p in found["structuredContent"]["people"]] == [pid]
    assert json.loads(found["content"][0]["text"]) == found["structuredContent"]
    wrong = rpc("tools/call", {"name": "find_people", "arguments": {"q": "x", "nonsense": 1}}).json()["result"]
    assert wrong["isError"] and "Unknown: nonsense" in wrong["content"][0]["text"]
    assert rpc("tools/call", {"name": "get_person", "arguments": {"person_id": 999}}).json()["result"]["isError"]
    assert rpc("nothing/here").json()["error"]["code"] == -32601
    assert rpc("tools/call", {"name": "no_such_tool"}).json()["error"]["code"] == -32602
    batch = c.post("/mcp", headers=h, json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                                            {"jsonrpc": "2.0", "method": "notifications/initialized"},
                                            {"jsonrpc": "2.0", "id": 2, "method": "ping"}]).json()
    assert [a["id"] for a in batch] == [1, 2]
    assert c.post("/mcp", headers={**h, "Origin": "https://evil.example"}, json={
        "jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 403
    assert c.get("/mcp", headers=h).status_code == 405
    # the API answers the same, at its own address
    assert c.get(f"/api/v1/people/{pid}", headers=h).json()["name"] == "Ann Baker"
    assert c.get("/api/v1/people?limit=nope&q=ann", headers=h).status_code == 400


def test_what_an_app_changes_of_a_person_can_be_undone(cfg, con):
    """People, their other names and life events, and how they are related, changed by API; each change undone leaves
    the catalog as it was."""
    c = TestClient(webapp.create_app(cfg), client=LAN)
    c.headers.update(_auth(apps.make_token(con, _accounts_on(con, cfg)["id"], "a script", "write")))

    def post(url, **body):
        r = c.post(f"/api/v1{url}", json=body)
        assert r.status_code == 200, (url, r.status_code, r.text)
        return r.json()

    def family():
        return {t: [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY 1, 2")]
                for t in ("person", "person_name", "event", "parent", "partner", "sibling", "relation")}

    def undone(before, change):
        assert family() != before  # it did change something
        post(f"/changes/{change['undo']}/undo")
        assert family() == before

    ann = post("/people", name="Ann Baker", sex="female")["person_id"]
    bob = post("/people", name="Bob Baker", sex="male")["person_id"]
    kim = post("/people", name="Kim Baker")["person_id"]
    post(f"/people/{kim}/family", word="father", other_id=bob)

    before = family()
    change = post(f"/people/{ann}", name="Anna Maria Baker", given_name="Anna Maria", surname="Baker",
                  name_type="married", sex="", biography="Born by the lake.\r\nTaught school.", notes="Ask Bob.")
    row = con.execute("SELECT name, given_name, name_type, sex, biography, notes FROM person WHERE id = ?", (ann,))
    assert tuple(row.fetchone()) == ("Anna Maria Baker", "Anna Maria", "married", None,
                                     "Born by the lake.\nTaught school.", "Ask Bob.")
    undone(before, change)

    name = post(f"/people/{ann}/names", name="Ann Miller", type="birth")["name_id"]
    event = post(f"/people/{ann}/events", tag="BIRT", date="12 MAR 1951", place="Millbrook")["event_id"]
    before = family()
    undone(before, post(f"/names/{name}/remove"))
    undone(before, post(f"/events/{event}/remove"))
    undone(before, post("/family/kind", child=kim, parent=bob, kind="adopted"))
    undone(before, post("/family/unlink", kind="parent", a=kim, b=bob))
    undone(before, post(f"/people/{ann}/remove"))


def test_a_family_history_through_the_api(cfg, con, library):
    """What putting a family history book in took, by API: its scans into a folder of the library, a paper made of
    them with each page's words, its people from a family tree file, who is on which page, an event cited to the
    paper, and two people who came in twice made one, their papers and UID kept, with an Undo."""
    token = apps.make_token(con, None, "book", "write")
    c = TestClient(webapp.create_app(cfg), client=LAN)
    h = _auth(token)
    for n, color in ((1, "white"), (2, "gray")):
        r = c.post("/api/v1/files?" + urlencode({"path": f"page-{n}.jpg", "into": "lib/Family history/Book"}),
                   headers=h, content=_jpeg(color))
        assert r.status_code == 200 and r.json()["saved"] == f"lib/Family history/Book/page-{n}.jpg", r.text
    again = c.post("/api/v1/files?" + urlencode({"path": "page-1.jpg", "into": "lib/Family history/Book"}), headers=h,
                   content=_jpeg("white"))
    assert again.json()["already"]
    outside = c.post("/api/v1/files?" + urlencode({"path": "x.jpg", "into": "elsewhere"}), headers=h,
                     content=_jpeg("red"))
    assert outside.status_code == 400 and "isn't in a folder the catalog reads" in outside.text
    for into in ("lib/../elsewhere", "lib/Thumbs", "lib/Cleanup-Removed"):  # above it, or where the worker never looks
        r = c.post("/api/v1/files?" + urlencode({"path": "x.jpg", "into": into}), headers=h, content=_jpeg("red"))
        assert r.status_code == 400, into
    assert not (cfg.share_root / "elsewhere").exists() and not (cfg.share_root / "lib" / "Thumbs").exists()
    now = api_tools.dataclasses.replace(cfg, folders=("lib", "lib/Thumbs"))  # unless it is watched by itself
    assert api_tools._picked_folder(cfg, now, "/lib/Thumbs/2012/") == ("lib/Thumbs/2012", "lib/Thumbs")
    # through MCP, in base64
    sent = c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "upload_file", "arguments": {"path": "page-3.jpg", "into": "lib/Family history/Book",
                                             "content_base64": base64.b64encode(_jpeg("black")).decode()}}}).json()
    assert sent["result"]["structuredContent"]["saved"].endswith("page-3.jpg")
    waiting = c.get("/api/v1/files?folder=lib/Family history/Book", headers=h).json()
    assert waiting["found"] == 0  # not read by the worker yet
    scan.scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    files = c.get("/api/v1/files?folder=lib/Family history/Book", headers=h).json()["files"]
    assert [f["path"].rsplit("/", 1)[1] for f in files] == ["page-1.jpg", "page-2.jpg", "page-3.jpg"]
    assert all(f["ready"] for f in files)
    ids = [f["image_id"] for f in files]

    made = c.post("/api/v1/papers", headers=h, json={
        "image_ids": ids, "kind": "Book or booklet", "title": "The Millers", "written": "1954",
        "summary": "Three generations of the Miller family.",
        "pages": [{"words": "John Miller came over in 1851."}, {"blank": True}, {"words": "Ann Miller, his wife."}]})
    assert made.status_code == 200, made.text
    paper = made.json()["paper_id"]
    assert paper == ids[0]
    got = c.get(f"/api/v1/papers/{paper}", headers=h).json()
    assert [(p["n"], p["blank"], p["words_by"]) for p in got["pages"]] == [(1, False, "user"), (2, True, "user"),
                                                                            (3, False, "user")]
    assert got["pages"][0]["words"] == "John Miller came over in 1851." and got["written"] == "1954"
    assert con.execute("SELECT card_model FROM document WHERE image_id = ?", (paper,)).fetchone()[0] == "family"
    assert c.post("/api/v1/papers", headers=h, json={"image_ids": [ids[1]], "kind": "Letter",
                                                     "title": "x"}).status_code == 409  # a page already
    paper_search.index_paper(con, paper)  # the worker's search stage
    con.commit()
    hits = c.get("/api/v1/papers?q=came+over", headers=h).json()["papers"]
    assert [(x["id"], x["hits"][0]["page"]) for x in hits] == [(paper, 1)] and "<mark>" not in hits[0]["hits"][0]["words"]
    assert c.post("/api/v1/worker/check", headers=h).status_code == 200
    assert "waiting" in c.get("/api/v1/status", headers=h).json()
    backed = c.post("/api/v1/backups", headers=h).json()
    assert backed["done"] and backed["file"].endswith(".db"), backed

    ged = ("0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"
           "0 @I1@ INDI\n1 NAME John /Miller/\n1 SEX M\n1 _UID 11111111-1111-1111-1111-111111111111\n"
           "1 BIRT\n2 DATE 1820\n1 FAMS @F1@\n"
           "0 @I2@ INDI\n1 NAME Ann /Baker/\n1 SEX F\n1 _UID 22222222-2222-2222-2222-222222222222\n1 FAMS @F1@\n"
           "0 @F1@ FAM\n1 HUSB @I1@\n1 WIFE @I2@\n1 MARR\n2 DATE 1845\n0 TRLR\n")
    started = c.post("/api/v1/imports", headers=h, json={"gedcom": ged, "file_name": "millers.ged"}).json()
    assert started["people"] == 2 and started["stops"] == 0
    looked = c.get(f"/api/v1/imports/{started['import_id']}?rows=all", headers=h).json()
    assert {r["name"] for r in looked["rows"]} == {"John Miller", "Ann Baker"}
    tracked = con.execute("SELECT count(*) FROM change_log").fetchone()[0]
    applied = c.post(f"/api/v1/imports/{started['import_id']}/apply", headers=h)
    assert applied.status_code == 200, applied.text
    # an import has no Undo, and the assistant is told so before it brings one in
    assert con.execute("SELECT count(*) FROM change_log").fetchone()[0] == tracked and "undo" not in applied.json()
    assert "can't be undone" in api_tools.TOOLS["apply_import"].description and "no undo" in api_tools.INSTRUCTIONS
    assert api_tools.TOOLS["apply_import"].destructive
    john = c.get("/api/v1/people?uid=11111111-1111-1111-1111-111111111111", headers=h).json()["people"][0]
    ann = c.get("/api/v1/people?q=ann+baker", headers=h).json()["people"][0]
    assert john["name"] == "John Miller" and john["born"] == "1820"

    linked = c.post(f"/api/v1/papers/{paper}/people", headers=h, json={"people": [
        {"person_id": john["id"], "pages": [1]}, {"person_id": ann["id"], "pages": [3], "as_written": "Ann Miller"}]})
    assert linked.json()["linked"] == 2
    assert c.post(f"/api/v1/papers/{paper}/people", headers=h, json={"people": [
        {"person_id": john["id"], "pages": [9]}]}).status_code == 400  # it has three pages
    assert historical.people_on_pages(con, paper) == {john["id"]: [1], ann["id"]: [3]}
    event = c.post(f"/api/v1/people/{john['id']}/events", headers=h, json={
        "tag": "IMMI", "date": "1851", "place": "New York", "note": "came over from Bremen", "paper_id": paper}).json()
    person = c.get(f"/api/v1/people/{john['id']}", headers=h).json()
    immi = next(e for e in person["events"] if e["id"] == event["event_id"])
    assert immi["papers"] == [paper] and person["papers"][0]["pages"] == [1]
    assert [p["name"] for p in person["partners"]] == ["Ann Baker"]
    moments = c.get("/api/v1/moments?theme=immigration", headers=h).json()["moments"]
    assert moments[0]["what"] == "came over from Bremen" and moments[0]["paper"]["id"] == paper
    # Ann was in the tree twice: the one that goes takes her paper link and UID along, and it can be undone
    twin = c.post("/api/v1/people", headers=h, json={"name": "Ann Miller", "sex": "female"}).json()["person_id"]
    c.post(f"/api/v1/papers/{paper}/people", headers=h, json={"people": [{"person_id": twin, "pages": [1]}]})
    c.post(f"/api/v1/people/{twin}/names", headers=h, json={"name": "Ann Baker", "type": "birth"})
    merged = c.post(f"/api/v1/people/{ann['id']}/merge", headers=h, json={"into": twin}).json()
    assert historical.people_on_pages(con, paper) == {john["id"]: [1], twin: [1, 3]}
    assert con.execute("SELECT person_id FROM external_id WHERE uid = '22222222-2222-2222-2222-222222222222'"
                       ).fetchone()[0] == twin
    assert c.post(f"/api/v1/changes/{merged['undo']}/undo", headers=h).status_code == 200
    assert historical.people_on_pages(con, paper) == {john["id"]: [1], ann["id"]: [3], twin: [1]}
    kept = [r[0] for r in con.execute("SELECT summary FROM change_log ORDER BY id")]
    assert "Merged Ann Baker into Ann Miller" in kept and "Made a document of 3 pages (Book or booklet)" in kept


@pytest.mark.skipif(sys.platform == "win32", reason="making a link needs rights of its own on Windows")
def test_an_upload_through_a_link_says_where_the_file_is(cfg, con, library):
    """The scan doesn't follow links: a file sent into one is where the worker finds it, and the answer says so. One
    that leads out of the watched folder is refused."""
    (library / "Scans").mkdir()
    (library / "To scan").symlink_to(library / "Scans")
    (library / "Away").symlink_to(cfg.share_root)
    tool = _tools(cfg, con)
    sent = {"path": "a.jpg", "content_base64": base64.b64encode(_jpeg("red")).decode()}
    saved = tool("upload_file", **sent, into="lib/To scan/2012")["saved"]
    assert saved == "lib/Scans/2012/a.jpg"
    scan.scan(con, cfg)
    assert con.execute("SELECT 1 FROM file WHERE path = ?", (saved,)).fetchone()
    assert "isn't a folder the catalog reads" in tool("upload_file", **sent, into="lib/Away", refused=True)


def test_files_are_found_in_any_letters(cfg, con, library):
    """A file just put in is found by its name as it is written, whatever its letters: É, Ö and ß too."""
    for n, name in enumerate(("Österreich", "Hauptstraße", "100% wool_blanket")):
        write_jpeg(library / "Trips" / f"{name}.jpg", size=(50 + n, 30))
    scan.scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    tool = _tools(cfg, con)
    for name in ("Österreich", "österreich", "Hauptstraße", "HAUPTSTRASSE", "100% wool", "wool_blanket"):
        assert tool("find_files", name=name)["found"] == 1, name
    assert tool("find_files", name="100_ wool")["found"] == 0


def test_an_app_can_ask_the_worker_again_at_once(cfg, con):
    """Look for new files now says the worker does: an ask within a minute of the last counts too."""
    tool = _tools(cfg, con)
    for _ in range(2):
        con.execute("DELETE FROM settings WHERE key = 'run_requested'")
        con.commit()
        tool("check_for_new_files")
        assert settings.get(con, "run_requested")


def test_a_book_of_many_scans_is_one_paper(cfg, con, library):
    """More scans than the site's page puts together at once (historical.PAGES_AT_ONCE) are all in the paper, with each
    page's words, and so are more put after them: the answer says how many pages it really has."""
    scan.scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    tool = _tools(cfg, con)
    ids = _scans(con, 450)
    made = tool("make_paper", image_ids=ids[:210], kind="Book or booklet", title="The Millers",
                pages=[{"words": f"This is page {n}."} for n in range(1, 211)])
    rows = con.execute("SELECT image_id, text FROM paper_page WHERE paper_id = ? ORDER BY n", (ids[0],)).fetchall()
    assert made["pages"] == 210 and [r[0] for r in rows] == ids[:210] and rows[209][1] == "This is page 210."
    more = tool("add_paper_pages", paper_id=ids[0], image_ids=ids[210:])
    assert more["added"] == 240
    assert [r[0] for r in con.execute("SELECT image_id FROM paper_page WHERE paper_id = ? ORDER BY n",
                                      (ids[0],))] == ids
    assert "at most 500" in tool("make_paper", image_ids=list(range(501)), kind="Book", title="x", refused=True)
    for change in (more, made):
        tool("undo_change", change_id=change["undo"])
    assert not con.execute("SELECT 1 FROM image WHERE page_of IS NOT NULL").fetchone()


def test_long_answers_come_in_parts(cfg, con, library):
    """A book's pages, a long list, a big tree's problems and a big import can be asked for in parts, and an answer that
    doesn't hold everything says how much there is and where to go on. Asked for nothing less, they are whole."""
    scan.scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    tool = _tools(cfg, con)
    paper = tool("make_paper", image_ids=_scans(con, 12), kind="Book or booklet", title="The Millers",
                 pages=[{"words": f"Page {n}"} for n in range(1, 13)])["paper_id"]
    people = [tool("add_person", name=f"{first} Miller")["person_id"] for first in ("Anna", "Ben", "Cora", "Dora")]
    tool("link_people_to_paper", paper_id=paper, people=[{"person_id": people[0], "pages": [5]},
                                                         {"person_id": people[1], "pages": [9]},
                                                         {"person_id": people[2]}])
    whole = tool("get_paper", paper_id=paper)
    assert len(whole["pages"]) == whole["page_count"] == 12 and whole["next_page"] is None and len(whole["people"]) == 3
    some = tool("get_paper", paper_id=paper, from_page=5, to_page=6)
    assert [p["words"] for p in some["pages"]] == ["Page 5", "Page 6"] and some["next_page"] == 7
    assert {p["person_id"] for p in some["people"]} == {people[0], people[2]}  # on them, or in the whole paper
    last = tool("get_paper", paper_id=paper, from_page=12, to_page=40)
    assert [p["n"] for p in last["pages"]] == [12] and last["next_page"] is None and last["page_count"] == 12

    def in_parts(name, key, **asked):
        got, offset = [], 0
        while offset is not None:
            part = tool(name, **asked, limit=3, offset=offset)
            got, offset = got + part[key], part["next_offset"]
            assert len(part[key]) <= 3
        return got, part
    got, part = in_parts("find_people", "people", q="miller")
    assert {p["id"] for p in got} == set(people) and part["found"] == 4
    for year in range(1851, 1859):
        tool("save_event", person_id=people[0], tag="IMMI", date=str(year), place="New York")
        tool("save_event", person_id=people[1], tag="NATU", date=str(year), place="Ohio")
    got, part = in_parts("find_moments", "moments", q="new york")
    assert len(got) == len({m["event"] for m in got}) == part["found"] == 8
    assert tool("find_moments", q="new york", limit=5)["found"] == 8
    assert tool("find_moments", q="new york", theme="weddings")["found"] == 0  # both are kept to
    for parent in people[:3]:  # three with one parent each, and nobody's sex said
        child = tool("add_person", name=f"Child {parent}")["person_id"]
        tool("link_family", person_id=child, word="parent", other_id=parent)
    every = tool("family_checks")
    got, part = in_parts("family_checks", "problems")
    assert got == every["problems"] and part["found"] == len(got) > 3 and every["next_offset"] is None
    assert sum(k["how_many"] for k in every["kinds"].values()) == len(got)
    got, part = in_parts("family_checks", "problems", kind="one_parent")
    assert len(got) == part["found"] == part["kinds"]["one_parent"]["how_many"] == 3
    ged = "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n" + "".join(
        f"0 @I{n}@ INDI\n1 NAME Person{n} /Baker/\n" for n in range(7)) + "0 TRLR\n"
    started = tool("start_import", gedcom=ged, limit=3)["import_id"]
    got, part = in_parts("get_import", "rows", import_id=started, rows="all")
    assert [r["xref"] for r in got] == [r["xref"] for r in tool("get_import", import_id=started, rows="all")["rows"]]
    assert len(got) == part["rows_found"] == 7


def test_what_a_paper_is_changes_only_as_said(cfg, con, library):
    """update_paper and set_page change what they are given: a date the AI read that is no date stays through a new
    title, a summary too long to keep is refused rather than cut, words given empty are cleared, and papers found by
    words come with their summary."""
    scan.scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    tool = _tools(cfg, con)
    paper = tool("make_paper", image_ids=_scans(con, 1), kind="Letter", title="A letter", summary="She is well.",
                 written="June 1931", pages=[{"words": "Dear sister, the harvest is in"}])["paper_id"]
    paper_search.index_paper(con, paper)
    con.commit()
    assert [p["summary"] for p in tool("find_papers", q="harvest")["papers"]] == ["She is well."]
    con.execute("UPDATE document SET written = 'Tuesday evening', written_from = NULL, written_to = NULL, source = 'auto'")
    con.commit()
    tool("update_paper", paper_id=paper, title="Letter from Anna")
    row = lambda: tuple(con.execute("SELECT title, written, written_from, summary FROM document").fetchone())  # noqa: E731
    assert row() == ("Letter from Anna", "Tuesday evening", None, "She is well.")
    tool("update_paper", paper_id=paper, written="June 1931")
    assert row() == ("Letter from Anna", "June 1931", "1931-06-01", "She is well.")
    tool("update_paper", paper_id=paper, written="")
    assert row()[1:3] == (None, None)
    for name, of in (("update_paper", {"paper_id": paper}),
                     ("make_paper", {"image_ids": [1], "kind": "Letter", "title": "x"})):
        assert "at most 1,000 characters" in tool(name, **of, summary="word " * 300, refused=True)
    page = lambda: tuple(con.execute("SELECT text, text_source, blank FROM paper_page").fetchone())  # noqa: E731
    tool("set_page", paper_id=paper, n=1, words="")
    assert page() == ("", "user", 0)
    assert "blank" in tool("set_page", paper_id=paper, n=1, refused=True)  # neither words nor blank: nothing to do
    tool("set_page", paper_id=paper, n=1, blank=True)
    assert page() == (None, "user", 1)
    tool("set_page", paper_id=paper, n=1, blank=False)  # there is something on it: for the AI to read
    assert page() == (None, None, 0)
    con.execute("UPDATE paper_page SET text = '', text_source = 'ai', blank = 1")  # the AI found nothing on it
    con.commit()
    assert not paper_reading.pages_waiting(con)
    tool("set_page", paper_id=paper, n=1, blank=False)
    assert page() == (None, None, 0) and len(paper_reading.pages_waiting(con)) == 1


def test_people_linked_to_a_paper_again_stay_on_their_pages(cfg, con, library):
    """Linking someone who is linked already changes what is said this time: their pages, their role and their name as
    written stay through the rest, and pages given empty are the whole paper again."""
    scan.scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    tool = _tools(cfg, con)
    paper = tool("make_paper", image_ids=_scans(con, 3), kind="Letter", title="A letter")["paper_id"]
    anna = tool("add_person", name="Anna Miller")["person_id"]

    def linked(**said):
        tool("link_people_to_paper", paper_id=paper, people=[{"person_id": anna, **said}])
        x = tool("get_paper", paper_id=paper)["people"][0]
        return x["role"], x["pages"], x["as_written"]
    assert linked() == ("about", None, None)
    assert linked(pages=[2, 3], as_written="Annie") == ("about", [2, 3], "Annie")
    assert linked(role="wrote") == ("wrote", [2, 3], "Annie")
    assert linked(pages=[1]) == ("wrote", [1], "Annie")
    assert linked(pages=[], as_written="") == ("wrote", None, None)


def test_changing_a_life_event_keeps_what_isnt_said_again(cfg, con, library):
    """What an app leaves out of save_event stays as it was, by the event's id or by a second birth: a paper cited for a
    birth doesn't take its date away, an import's date and long note stay to the letter, a couple's event stays the
    couple's; and an empty text clears."""
    scan.scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    tool = _tools(cfg, con)
    anna = tool("add_person", name="Anna Miller")["person_id"]
    john = tool("add_person", name="John Baker")["person_id"]
    tool("link_family", person_id=anna, word="husband", other_id=john)
    paper = tool("make_paper", image_ids=_scans(con, 1), kind="Church record", title="Baptism")["paper_id"]
    event = lambda tag: next(e for e in tool("get_person", person_id=anna)["events"] if e["tag"] == tag)  # noqa: E731
    says = lambda tag: [event(tag)[k] for k in ("type", "date", "place", "note")]  # noqa: E731
    birth_date = lambda: con.execute("SELECT birth_date FROM person WHERE id = ?", (anna,)).fetchone()[0]  # noqa: E731
    born = tool("save_event", person_id=anna, tag="BIRT", date="12 MAR 1851", place="Bremen", note="The church book")
    cited = tool("save_event", person_id=anna, tag="BIRT", paper_id=paper)  # only cited, as a second birth
    assert cited["event_id"] == born["event_id"] and event("BIRT")["papers"] == [paper]
    assert says("BIRT") == ["", "12 MAR 1851", "Bremen", "The church book"] and birth_date() == "1851-03-12"
    tool("save_event", person_id=anna, tag="BIRT", id=born["event_id"], note="Her baptism")
    assert says("BIRT") == ["", "12 MAR 1851", "Bremen", "Her baptism"] and birth_date() == "1851-03-12"
    tool("save_event", person_id=anna, tag="BIRT", date="1852", place="")
    assert says("BIRT") == ["", "1852", "", "Her baptism"] and birth_date() is None
    # an import keeps dates and notes as the file has them: more than can be typed here
    con.execute("UPDATE event SET date = 'FROM 1950 (about)', sort_date = '1950', note = ? WHERE id = ?",
                ("long " * 1000, born["event_id"]))
    con.commit()
    tool("save_event", person_id=anna, tag="BIRT", date="FROM 1950 (about)", place="Bremen")
    kept = con.execute("SELECT date, sort_date, place, note FROM event WHERE id = ?", (born["event_id"],)).fetchone()
    assert tuple(kept) == ("FROM 1950 (about)", "1950", "Bremen", "long " * 1000)
    # an event that was something else, by its id: her death goes by it, and by its date as before
    farm = tool("save_event", person_id=anna, tag="EVEN", type="Left the farm", partner_id=john, date="3 MAY 1902")
    tool("save_event", person_id=anna, tag="BURI", id=farm["event_id"], type="")
    assert says("BURI") == ["", "3 MAY 1902", "", ""] and tool("get_person", person_id=anna)["deceased"]
    # a couple's event changed without saying who with again is still theirs
    house = tool("save_event", person_id=anna, tag="EVEN", type="Bought the farm", partner_id=john)["event_id"]
    tool("save_event", person_id=anna, tag="EVEN", id=house, date="1880")
    assert tuple(con.execute("SELECT person_id, couple_a, couple_b, type, date FROM event WHERE id = ?",
                             (house,)).fetchone()) == (None, anna, john, "Bought the farm", "1880")


def test_an_event_can_not_become_a_second_birth(cfg, con):
    """A person has one birth: another event of theirs isn't turned into a second by its id, as move_event refuses."""
    tool = _tools(cfg, con)
    anna = tool("add_person", name="Anna Miller")["person_id"]
    tool("save_event", person_id=anna, tag="BIRT", date="1851")
    lived = tool("save_event", person_id=anna, tag="RESI", type="Farm", date="1880")["event_id"]
    refused = tool("save_event", person_id=anna, tag="BIRT", id=lived, refused=True)
    assert "born event already" in refused
    assert con.execute("SELECT count(*) FROM event WHERE tag = 'BIRT'").fetchone()[0] == 1


def test_long_notes_are_read_in_parts_and_added_to(cfg, con):
    """Notes longer than one answer holds (an imported tree's) say so and how to go on, are added to without being read,
    and aren't cut short by sending back the part that was read."""
    tool = _tools(cfg, con)
    anna = tool("add_person", name="Anna Miller")["person_id"]
    whole = "From the family Bible. " * 2000 + "THE END"
    con.execute("UPDATE person SET notes = ? WHERE id = ?", (whole, anna))
    con.commit()
    notes = lambda: con.execute("SELECT notes FROM person WHERE id = ?", (anna,)).fetchone()[0]  # noqa: E731
    read = tool("get_person", person_id=anna)
    assert read["notes"] == whole[:20000] and read["notes_length"] == len(whole) and read["notes_next"] == 20000
    parts = [read]
    while parts[-1]["notes_next"]:
        parts.append(tool("get_person", person_id=anna, notes_from=parts[-1]["notes_next"]))
    assert "".join(p["notes"] for p in parts) == whole
    refused = tool("update_person", person_id=anna, notes=read["notes"] + "\nThe 1880 census", refused=True)
    assert "add_to_notes" in refused and notes() == whole
    # nor is that part sent back put right here and there, its line breaks another kind
    for some in (read["notes"].replace("Bible", "bible", 1), " \r\n".join(read["notes"].split(" "))):
        assert "add_to_notes" in tool("update_person", person_id=anna, notes=some, refused=True)
    tool("update_person", person_id=anna, add_to_notes="The 1880 census")
    assert notes() == whole + "\nThe 1880 census"
    tool("update_person", person_id=anna, notes=whole + "\nThe 1900 census")  # all of them sent back
    assert notes() == whole + "\nThe 1900 census"
    tool("update_person", person_id=anna, notes="Short now")
    tool("update_person", person_id=anna, name="Anna Baker")
    assert notes() == "Short now" and tool("get_person", person_id=anna)["notes_next"] is None
    tool("update_person", person_id=anna, notes="")
    assert notes() is None
    tool("update_person", person_id=anna, add_to_notes="A note")
    assert notes() == "A note"


def test_a_name_sent_back_as_it_is_keeps_its_split(cfg, con):
    """How someone's name splits, put right by hand, stays when the same name comes with another change; a new name is
    split again."""
    tool = _tools(cfg, con)
    anna = tool("add_person", name="Anna Maria Lopez Baker", given_name="Anna Maria", surname="Lopez Baker")["person_id"]
    split = lambda: tuple(tool("get_person", person_id=anna)[k] for k in ("given_name", "surname"))  # noqa: E731
    tool("update_person", person_id=anna, name="Anna Maria  Lopez Baker", notes="From the church book")
    assert split() == ("Anna Maria", "Lopez Baker")
    tool("update_person", person_id=anna, name="Anna Baker")
    assert split() == ("Anna", "Baker")
    assert "name" in tool("update_person", person_id=anna, name=" ", refused=True)


def test_two_changes_at_once_keep_each_other(cfg, con, library, monkeypatch):
    """An assistant sends several changes at the same moment: one saved between another's reading and its writing stays,
    as what that one leaves out."""
    from contextlib import contextmanager

    from lineagebox import db
    scan.scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    tool = _tools(cfg, con)
    anna = tool("add_person", name="Anna Miller")["person_id"]
    born = tool("save_event", person_id=anna, tag="BIRT", date="1851")["event_id"]
    paper = tool("make_paper", image_ids=_scans(con, 1), kind="Letter", title="A letter")["paper_id"]
    real, first = api_tools.changes.tracking, []

    @contextmanager
    def late(*args):
        with real(*args) as kept:
            if first:
                other = db.connect(cfg, migrate_schema=False)
                other.execute(first.pop())
                other.commit(), other.close()
            yield kept
    monkeypatch.setattr(api_tools.changes, "tracking", late)
    first.append(f"UPDATE event SET place = 'Bremen' WHERE id = {born}")
    tool("save_event", person_id=anna, tag="BIRT", note="The church book")
    assert tuple(con.execute("SELECT date, place, note FROM event").fetchone()) == ("1851", "Bremen", "The church book")
    first.append("UPDATE document SET sender = 'Anna'")
    tool("update_paper", paper_id=paper, title="Letter from Anna")
    assert tuple(con.execute("SELECT title, sender FROM document").fetchone()) == ("Letter from Anna", "Anna")
    first.append(f"UPDATE person SET notes = 'One source' WHERE id = {anna}")
    tool("update_person", person_id=anna, add_to_notes="Another")
    assert con.execute("SELECT notes FROM person WHERE id = ?", (anna,)).fetchone()[0] == "One source\nAnother"


def test_a_members_upload_goes_in_her_own_folder(cfg, con):
    """A member's file goes in her own uploads folder, as on the Upload page; only an admin picks the folder."""
    _accounts_on(con, cfg)
    pid = con.execute("INSERT INTO person(name) VALUES ('Cora Baker')").lastrowid
    con.commit()
    cora = fx.account(con, pid, "cora@example.com")
    token = apps.make_token(con, cora["id"], "phone", "write")
    c = TestClient(webapp.create_app(cfg), client=LAN)
    asked = _browser(cfg, con, cora).get("/oauth/authorize?" + urlencode({
        "response_type": "code", "client_id": _registered(c), "redirect_uri": BACK,
        "code_challenge": apps.challenge_of(VERIFIER), "code_challenge_method": "S256"})).text
    assert "Let it in" in asked and "family tree file" not in asked  # an admin's to bring in
    assert "An admin can undo these changes" in asked and "Recent changes" not in asked  # a page she doesn't have
    picked = c.post("/api/v1/files?" + urlencode({"path": "x.jpg", "into": "lib"}), headers=_auth(token),
                    content=_jpeg("red"))
    assert picked.status_code == 403
    mine = c.post("/api/v1/files?path=picnic.jpg", headers=_auth(token), content=_jpeg("red")).json()
    assert mine["saved"].endswith("/picnic.jpg") and f"/{pid}/" in mine["saved"]
    assert c.get("/api/v1/status", headers=_auth(token)).status_code == 404  # an admin's
    assert c.post("/api/v1/backups", headers=_auth(token)).status_code == 404


def test_the_demo_has_no_api(cfg, con, monkeypatch):
    """A demo's visitors connect nothing: a token would be a way in kept past its reset (demo.CLOSED_UNDER)."""
    import dataclasses
    demo_cfg = dataclasses.replace(cfg, demo_enabled=True)
    c = TestClient(webapp.create_app(demo_cfg), client=LAN)
    assert c.post("/oauth/register", json={"client_name": "x", "redirect_uris": [BACK]}).status_code == 403
    assert c.get("/.well-known/oauth-authorization-server").status_code == 403


def test_a_refused_change_leaves_nothing_behind(cfg, con, library):
    """In a batch, what a refused tool had half done isn't kept by the change after it."""
    scan.scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    tool, ids = _tools(cfg, con), _scans(con, 3)
    con.execute("UPDATE image SET media = 'video' WHERE id = ?", (ids[2],))
    con.commit()
    first, second = tool.http.post("/mcp", json=[_call("make_paper", image_ids=ids, kind="Letter", title="Refused"),
                                                 _call("add_person", name="Anna Baker")]).json()
    assert first["result"]["isError"] and second["result"]["structuredContent"]["person_id"]
    assert con.execute("SELECT count(*) FROM document").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM image WHERE page_of IS NOT NULL").fetchone()[0] == 0


def test_what_fails_is_said_to_the_assistant(cfg, con, library, monkeypatch):
    """Whatever keeps a tool from its work is answered in words the assistant can read, not with a server error: a
    number or a character the catalog can't hold, a UID of someone outside a member's part of the family, a busy
    catalog, and what nobody thought of."""
    import sqlite3

    from lineagebox import db
    ids = fx.build(con, cfg, library)
    _accounts_on(con, cfg)
    cora = fx.account(con, ids["people"]["Cora"], "cora@example.com")
    con.execute("UPDATE person SET uid = '0000-theirs' WHERE id = ?", (ids["people"]["Zed"],))
    con.commit()
    tool = _tools(cfg, con, cora["id"])
    assert "outside your part" in tool("add_person", name="Someone New", uid="0000-theirs", refused=True)
    assert "too large" in tool("get_person", person_id=10**20, refused=True)
    broken = tool.http.post("/mcp", content=json.dumps(_call("add_person", name="Ann \ud83d")))
    assert "broken character" in broken.json()["result"]["content"][0]["text"]
    real = sqlite3.connect
    monkeypatch.setattr(db.sqlite3, "connect", lambda *a, **k: real(*a, **{**k, "timeout": 0.2}))
    con.execute("BEGIN IMMEDIATE")
    assert "busy" in tool("add_person", name="Someone New", refused=True)
    con.rollback()
    monkeypatch.setattr(api_tools.family, "links", lambda *a: 1 / 0)
    assert "went wrong" in tool("get_person", person_id=ids["people"]["Cora"], refused=True)
    assert not con.execute("SELECT 1 FROM person WHERE name LIKE 'Someone New%' OR name LIKE 'Ann%'").fetchone()
    # and a member still sees only their part of the family in the rest of a batch
    refused, zed = tool.http.post("/mcp", json=[_call("add_name", person_id=ids["people"]["Cora"], name=" ", type="aka"),
                                                _call("find_people", uid="0000-theirs")]).json()
    assert refused["result"]["isError"] and zed["result"]["structuredContent"]["found"] == 0


def test_every_tool_is_in_the_docs():
    """docs/api.md's table lists each tool at its address: a new tool is documented, or this fails."""
    from pathlib import Path

    from lineagebox.web.api_tools import TOOLS
    text = (Path(__file__).parent.parent / "docs" / "api.md").read_text(encoding="utf-8")
    for t in TOOLS.values():
        assert f"| `{t.name}` | `{t.method} {t.path}` | {'changes' if t.write else 'looks'}" \
               f"{', admins' if t.admin else ''} |" in text, t.name


def test_two_people_taken_for_one_are_split_by_api(cfg, con):
    """An import that took two people for one (two Sarahs, one born in 1858 and one married in 1819) is put right by
    API: the tree's problems listed, a new person given the file's UID back, the events that are theirs moved over;
    and a problem that is right after all marked fine."""
    from lineagebox import events, family
    token = apps.make_token(con, None, "fix", "write")
    c = TestClient(webapp.create_app(cfg), client=LAN)
    h = _auth(token)
    simon = c.post("/api/v1/people", headers=h, json={"name": "Simon Wittmeyer", "sex": "male"}).json()["person_id"]
    sarah = c.post("/api/v1/people", headers=h, json={"name": "Sarah Wittmeyer", "sex": "female"}).json()["person_id"]
    con.execute("INSERT INTO external_id(uid, person_id) VALUES ('0000-sarah-1858', ?)", (sarah,))
    con.commit()
    c.post(f"/api/v1/people/{sarah}/family", headers=h, json={"word": "father", "other_id": simon})
    c.post(f"/api/v1/people/{simon}/events", headers=h, json={"tag": "BIRT", "date": "1760"})
    c.post(f"/api/v1/people/{simon}/events", headers=h, json={"tag": "DEAT", "date": "1834"})
    born = c.post(f"/api/v1/people/{sarah}/events", headers=h, json={"tag": "BIRT", "date": "1858"}).json()["event_id"]
    problems = c.get("/api/v1/family/checks?kind=dates", headers=h).json()["problems"]
    assert any("born in 1858, after Simon Wittmeyer died in 1834" in p["text"] for p in problems)
    split = {"name": "Sarah Whitmyer", "sex": "female", "uid": "0000-sarah-1858"}
    undo = c.post("/api/v1/people", headers=h, json=split).json()["undo"]
    assert c.post(f"/api/v1/changes/{undo}/undo", headers=h).status_code == 200  # the UID goes back to who had it
    assert con.execute("SELECT person_id FROM external_id WHERE uid = '0000-sarah-1858'").fetchone()[0] == sarah
    other = c.post("/api/v1/people", headers=h, json=split).json()["person_id"]
    assert con.execute("SELECT uid FROM person WHERE id = ?", (other,)).fetchone()[0] == "0000-sarah-1858"
    assert con.execute("SELECT count(*) FROM external_id WHERE uid = '0000-sarah-1858'").fetchone()[0] == 0
    assert c.post("/api/v1/people", headers=h, json={"name": "x", "uid": "0000-sarah-1858"}).status_code == 409
    split = c.post("/api/v1/people", headers=h, json={"name": "Sarah Baker", "uid": "0000-other"}).json()
    con.execute("UPDATE person SET uid = '0000-new' WHERE id = ?", (split["person_id"],))
    con.execute("INSERT INTO external_id(uid, person_id) VALUES ('0000-other', ?)", (split["person_id"],))
    con.commit()
    taken = c.post("/api/v1/people", headers=h, json={"name": "Sarah Miller", "uid": "0000-other"}).json()
    assert c.post(f"/api/v1/changes/{taken['undo']}/undo", headers=h).status_code == 200
    theirs = c.get("/api/v1/people?uid=0000-other", headers=h).json()["people"]
    assert [p["id"] for p in theirs] == [split["person_id"]]  # Undo gives the UID back too
    moved = c.post(f"/api/v1/events/{born}/move", headers=h, json={"to": other})
    assert moved.status_code == 200, moved.text
    assert con.execute("SELECT person_id FROM event WHERE id = ?", (born,)).fetchone()[0] == other
    assert not [p for p in c.get("/api/v1/family/checks?kind=dates", headers=h).json()["problems"]]
    # a second birth is refused: one of the two goes first
    c.post(f"/api/v1/people/{sarah}/events", headers=h, json={"tag": "BIRT", "date": "1790"})
    assert c.post(f"/api/v1/events/{born}/move", headers=h, json={"to": sarah}).status_code == 409
    # Undo puts the event back
    assert c.post(f"/api/v1/changes/{moved.json()['undo']}/undo", headers=h).status_code in (200, 409)
    one = c.get("/api/v1/family/checks?kind=one_parent", headers=h).json()["problems"][0]
    assert c.post("/api/v1/family/checks/ok", headers=h, json={"key": one["key"]}).status_code == 200
    assert one["key"] not in {p["key"] for p in c.get("/api/v1/family/checks", headers=h).json()["problems"]}


def test_an_app_may_keep_a_word_that_looks_misspelled(cfg, con):
    """An app can't be asked "Did you mean daughter?": it is refused, and says as_typed when the word is meant."""
    c, h = TestClient(webapp.create_app(cfg), client=LAN), _auth(apps.make_token(con, None, "words", "write"))
    nora, tess = (c.post("/api/v1/people", headers=h, json={"name": name}).json()["person_id"]
                  for name in ("Nora Miller", "Tess Miller"))
    link = lambda **more: c.post(f"/api/v1/people/{nora}/family", headers=h,  # noqa: E731
                                 json={"word": "daugther", "other_id": tess, **more})
    assert link().status_code == 400 and "Did you mean daughter" in link().text
    assert not con.execute("SELECT 1 FROM relation").fetchone()
    assert link(as_typed=True).status_code == 200
    assert con.execute("SELECT kind FROM relation WHERE person_id = ? AND of_id = ?", (tess, nora)).fetchone()[0] \
        == "daugther"
