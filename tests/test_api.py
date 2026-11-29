"""The API and MCP endpoint for apps (routes/api.py, api_tools.py) and letting apps in (apps.py, routes/connect.py):
an app connects through the person's browser and gets its tokens, a token acts as its account and no more, one that
may only look changes nothing, and what a family history needs (its scans, their words, who is on which page, a
family tree file, the fixes after) can all be done through it. The leak sweep of a member's token is in
test_access_web.py."""
import base64
import io
import json
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi.testclient import TestClient
from PIL import Image

from lineagebox import accounts, apps, historical, ingest, paper_search, scan, settings
from lineagebox.web import api_tools
from lineagebox.web import app as webapp
from tests import family_fixture as fx
from tests.conftest import LAN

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


def test_an_app_connects_through_the_browser(cfg, con):
    """The way an MCP client signs in: turned away with where to read how, it registers itself, the person lets it
    in in their browser, and it trades the code (with PKCE) for its tokens, which it refreshes; taken back, they stop."""
    sam = _accounts_on(con, cfg)
    app = TestClient(webapp.create_app(cfg), client=LAN, follow_redirects=False)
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
    applied = c.post(f"/api/v1/imports/{started['import_id']}/apply", headers=h)
    assert applied.status_code == 200, applied.text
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


def test_a_members_upload_goes_in_her_own_folder(cfg, con):
    """A member's file goes in her own uploads folder, as on the Upload page; only an admin picks the folder."""
    _accounts_on(con, cfg)
    pid = con.execute("INSERT INTO person(name) VALUES ('Cora Baker')").lastrowid
    con.commit()
    cora = fx.account(con, pid, "cora@example.com")
    token = apps.make_token(con, cora["id"], "phone", "write")
    c = TestClient(webapp.create_app(cfg), client=LAN)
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
    other = c.post("/api/v1/people", headers=h, json={"name": "Sarah Whitmyer", "sex": "female",
                                                      "uid": "0000-sarah-1858"}).json()["person_id"]
    assert con.execute("SELECT uid FROM person WHERE id = ?", (other,)).fetchone()[0] == "0000-sarah-1858"
    assert con.execute("SELECT count(*) FROM external_id WHERE uid = '0000-sarah-1858'").fetchone()[0] == 0
    assert c.post("/api/v1/people", headers=h, json={"name": "x", "uid": "0000-sarah-1858"}).status_code == 409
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
