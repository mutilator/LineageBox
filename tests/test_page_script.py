"""What the pages and their script (static/app.js) agree on: the data- attributes the script acts on. The script itself
runs in no test here; these hold what it counts on being there."""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lineagebox.web import app as webapp
from tests.conftest import LAN

APP = {"X-Requested-With": "lineagebox"}
TEMPLATES = Path(webapp.__file__).parent / "templates"
SCRIPT = (TEMPLATES.parent / "static" / "app.js").read_text(encoding="utf-8")


@pytest.fixture
def client(cfg):
    return TestClient(webapp.create_app(cfg), client=LAN)


def test_what_the_script_puts_into_a_page_is_a_part_of_a_page(cfg):
    """data-live, data-later and data-on-open are fetched and put in place as HTML, data-live every few seconds: each
    names a page's part, never a picture, a clip or whatever a template has at hand."""
    parts = [r.path_regex for r in webapp.all_routes(webapp.create_app(cfg))
             if "GET" in (getattr(r, "methods", None) or ())
             and not r.path.startswith(("/play/", "/original/", "/t/", "/t2/", "/p/", "/face/", "/frame/", "/api/"))]
    seen = 0
    for template in TEMPLATES.glob("*.html"):
        for attr, url in re.findall(r'\sdata-(live|later|on-open)="([^"]*)"', template.read_text(encoding="utf-8")):
            path = re.sub(r"\{\{.*?\}\}", "1", url.split("?")[0])
            assert url.startswith("/") and any(p.match(path) for p in parts), (template.name, attr, url)
            seen += 1
    assert seen > 10


def test_parts_of_pages_are_asked_for_as_the_script():
    """Through request(), which says it is the site's script: signed out meanwhile, a part of a page answers 401
    (test_access_web.py), not with the sign-in page, which would be put into the page the part is for."""
    asking = re.search(r"async function request\(.*?\n}\n", SCRIPT, re.S)[0]
    assert '"X-Requested-With": "lineagebox"' in asking
    for part in ("el.dataset.live", "el.dataset.later", "part.dataset.onOpen", "button.dataset.append", "link.href",
                 "pieceAddress("):
        assert f"request({part}" in SCRIPT and f"fetch({part}" not in SCRIPT, part


# ---- typed, and not sent yet --------------------------------------------------------------------------------------

def _forms():
    """Every form with an API in the templates: its template, its address and its HTML."""
    for template in TEMPLATES.glob("*.html"):
        text = template.read_text(encoding="utf-8")
        for m in re.finditer(r'<form\b(?:"[^"]*"|\'[^\']*\'|\{%.*?%\}|[^>"\'])*?\sdata-(?:api|story-form)="([^"]*)".*?</form>',
                             text, re.S):
            yield template.name, m[1], m[0]


def _kept_forms():
    made = re.search(r'const DRAFT_FORMS = new RegExp\((.*?)\);', SCRIPT, re.S)[1]
    return re.compile("".join(json.loads(part) for part in re.findall(r'"(?:[^"\\]|\\.)*"', made)))


def test_what_is_typed_is_kept_only_in_forms_about_the_family():
    """Text typed and not sent yet outlives the page being loaded again (DRAFT_FORMS): the long ones are all kept, and
    no form with a password, a code, a token or a key, nor any on the Settings pages, ever is."""
    kept, forms = _kept_forms(), list(_forms())
    secret = [f for f in forms if re.search(r'type="password"|one-time-code|name="[^"]*(?:pass|code|token|secret|key)', f[2])]
    assert len(secret) >= 4 and not [f[:2] for f in secret if kept.match(f[1])]
    for url in ("/api/settings", "/api/https", "/api/address", "/api/accounts", "/api/devices", "/api/passkeys",
                "/api/connected-apps/token", "/api/oauth/approve", "/auth/local", "/api/folders/watch"):
        assert not kept.match(url), url
    long = [f for f in forms if "<textarea" in f[2] and not f[1].startswith(("/api/settings", "/api/https", "{{"))]
    assert len(long) >= 10 and not [f[:2] for f in long if not kept.match(f[1])]
    assert not re.search(r"\bDRAFT\w*\b[^\n]*localStorage", SCRIPT)  # in the tab, not left on the computer


def test_signing_out_forgets_what_was_typed(cfg):
    """The script forgets it when a sign-out it sent went through: these are the addresses it knows one by."""
    assert 'if (url.startsWith("/auth/signout")) forgetDrafts();' in SCRIPT
    # in the browser's other tabs too: each hears of it, or finds it out as its page is left or the next one comes
    forget = re.search(r"function forgetDrafts\(.*?\n}\n", SCRIPT, re.S)[0]
    assert "sessionStorage.removeItem(DRAFTS)" in forget and "localStorage.setItem(SIGNED_OUT" in forget
    assert 'addEventListener("storage", (e) => e.key === SIGNED_OUT' in SCRIPT
    for reads in ("function draftsKept", "function keepDrafts"):
        assert "signedOutSince(" in re.search(reads + r"\(.*?\n}\n", SCRIPT, re.S)[0], reads
    ways = {r.path for r in webapp.all_routes(webapp.create_app(cfg)) if "signout" in getattr(r, "path", "")}
    assert ways == {"/auth/signout", "/auth/signout-everywhere", "/api/accounts/{account_id}/signout"}  # the last: others
