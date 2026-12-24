"""The scripts of the pages (app.js, map.js, journey.js, setup.js...): each can be read, and in a real browser the pages
run them without an error and what is pressed changes the catalog. Every other test reads only the HTML, which stays the
same when a script is broken. The browser ones need Playwright and its Chromium (docs/development.md#tests), and the first
needs node; CI has both, and on a machine without them they are left out."""
import base64
import shutil
import subprocess
from contextlib import contextmanager
from pathlib import Path

import pytest

from lineagebox import albums, tagging
from lineagebox.setup import server
from lineagebox.web import app as webapp
from tests import family_fixture as fx
from tests.browser import CI, answering, chromium  # noqa: F401  (chromium is a fixture)

PACKAGE = Path(__file__).parent.parent / "lineagebox"
SCRIPTS = sorted(p.relative_to(PACKAGE).as_posix() for folder in ("web/static", "setup/static")
                 for p in (PACKAGE / folder).glob("*.js"))
HERE = "http://127.0.0.1:"
DOT = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


@pytest.mark.skipif(not shutil.which("node") and not CI, reason="node isn't installed")  # in CI, a failure
@pytest.mark.parametrize("script", SCRIPTS)
def test_every_script_can_be_read(script):
    read = subprocess.run([shutil.which("node"), "--check", str(PACKAGE / script)], capture_output=True, text=True,
                          timeout=60)
    assert read.returncode == 0, read.stderr


@pytest.fixture
def page(chromium):  # noqa: F811
    """A browser window. The test fails when a script of a page did, or a page asked for something that isn't there."""
    context, wrong = chromium.new_context(), []
    # nothing is asked of another computer: the map's tiles are a dot
    context.route(lambda url: not url.startswith(HERE), lambda route: route.fulfill(content_type="image/png", body=DOT))
    page = context.new_page()
    page.set_default_timeout(20_000)
    page.on("pageerror", lambda e: wrong.append(f"{page.url}: {e}"))
    page.on("console", lambda m: m.type == "error" and wrong.append(f"{page.url}: {m.text}"))
    yield page
    context.close()
    assert wrong == []


@contextmanager
def shown(app, page):
    """The app at an address of this machine until the page has left it: a picture it is still fetching when nobody
    answers any more would count as an error of the page's."""
    with answering(app) as here:
        try:
            yield here
        finally:
            page.goto("about:blank")


def test_the_pages_run_their_scripts(page, con, cfg, library):
    """The pages the menu leads to, and one of each kind behind them, on a catalog with a family in it."""
    fam = fx.build(con, cfg, library)
    photo, cora = fam["photos"]["cora_bart.jpg"], fam["people"]["Cora"]
    album = albums.create(con, "The picnic", None)
    for n, i in enumerate((photo, fam["photos"]["rex.jpg"])):  # two stops of a trip, for the journey and the map
        albums.add(con, album, [i])
        con.execute("UPDATE image SET gps_lat = ?, gps_lon = -123.0 WHERE id = ?", (44 + n, i))
    con.commit()
    with shown(webapp.create_app(cfg), page) as site:
        page.goto(site + "/home")
        menu = page.eval_on_selector_all("header a[href], nav a[href]", "links => links.map(a => a.getAttribute('href'))")
        paths = {href.partition("#")[0] for href in menu if href.startswith("/")} | {
            f"/image/{photo}", f"/person/{cora}", f"/family?center={cora}", f"/family/tree?person={cora}", "/map",
            f"/album/{album}", f"/album/{album}?select=1", f"/album/{album}/journey", "/photo-frame", "/cleanup/faces",
            "/cleanup/dates", "/settings", "/status"}
        assert {"/people", "/albums", "/cleanup"} <= paths, sorted(paths)
        for path in sorted(paths):
            answer = page.goto(site + path, wait_until="load")
            assert answer.status == 200, path


def test_what_is_pressed_changes_the_catalog(page, con, cfg, library):
    """A tag typed on a photo's page and taken off again: app.js sends both, with the header the server asks for
    (from_app), and shows the page as it then is."""
    photo = fx.build(con, cfg, library)["photos"]["cora_bart.jpg"]
    tags = lambda: [t["name"] for t in tagging.for_image(con, photo)]  # noqa: E731
    with shown(webapp.create_app(cfg), page) as site:
        page.goto(f"{site}/image/{photo}")
        page.fill('.tag-form input[name="tag"]', "picnic")
        page.press('.tag-form input[name="tag"]', "Enter")
        chip = page.locator(".photo-tags .tag-chip", has_text="picnic")
        chip.wait_for()
        assert "picnic" in tags()
        chip.locator("button[data-api]").click()
        chip.wait_for(state="detached")
        assert "picnic" not in tags()


def test_the_setup_wizard_goes_through_to_its_file(page):
    with shown(server.create_app(hosted=True), page) as wizard:
        page.goto(wizard + "/")
        for _ in range(20):
            page.locator("#step h1").first.wait_for()
            if not (button := page.locator('#step [data-act="next"]')).count():
                break
            before = page.locator("#step h1").first.inner_text()
            button.click()
            page.wait_for_function("before => document.querySelector('#step h1')?.innerText !== before", arg=before)
        assert page.locator('[data-act="download"]').first.is_visible()
        assert "services:" in page.locator("#step").inner_text() + page.locator("#preview").inner_text()
