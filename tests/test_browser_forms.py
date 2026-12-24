"""What becomes of what someone types, picks and drags, in a real browser: typed text that isn't sent yet, forms sent
twice, a recording not kept yet, uploads that wait their turn, an album's order, and a finger on a face. All of it is in
static/app.js, which no other kind of test runs. It needs Playwright and its Chromium (CI has them; on a machine without
them these are left out)."""
import asyncio
from urllib.parse import parse_qs, urlsplit

import pytest

from lineagebox import accounts, albums
from tests.browser import answering, chromium  # noqa: F401  (chromium is a fixture)
from tests.test_sharing import site  # noqa: F401  (a fixture: a family with accounts)

COMMENT = ".comment-add textarea"
KEPT = "sessionStorage.getItem('lineagebox-drafts')"


@pytest.fixture
def signed_in(chromium, site, con):  # noqa: F811
    """signed_in("Cora"): a browser of hers (a Playwright context), signed in; signed_in("Cora", phone=True), a
    phone's. What is asked for at an address in signed_in.held waits until it is taken out. The test fails when a script
    of a page did."""
    made, wrong, held = [], [], []

    async def app(scope, receive, send):
        while scope["type"] == "http" and scope["path"] in held:
            await asyncio.sleep(0.02)
        await site["app"](scope, receive, send)
    with answering(app) as here:
        def browser_of(who, phone=False):
            shape = ({"viewport": {"width": 390, "height": 800}, "has_touch": True, "is_mobile": True} if phone
                     else {"viewport": {"width": 1300, "height": 900}})
            context = chromium.new_context(base_url=here, **shape)
            context.set_default_timeout(20_000)
            context.on("weberror", lambda e: wrong.append(str(e.error)))
            sign_in(context, who)
            made.append(context)
            return context

        def sign_in(context, who):
            token = accounts.new_session(con, site["who"][who]["id"], 30)
            con.commit()
            context.add_cookies([{"name": accounts.COOKIE, "value": token, "url": here}])
        browser_of.again, browser_of.held = sign_in, held
        yield browser_of
        for context in made:
            context.close()
    assert wrong == []


def opened(page, address):
    page.goto(address)
    page.evaluate("document.querySelectorAll('main details').forEach((d) => d.open = true)")


def typed(page, where, text):
    page.locator(where).focus()
    page.keyboard.type(text)


def comments(con):
    return [r[0] for r in con.execute("SELECT text FROM comment ORDER BY id")]


@pytest.mark.parametrize("who", ["Sam", "Cora"])  # an admin, and a member
def test_a_comment_being_written_outlives_other_changes(signed_in, site, con, who):  # noqa: F811
    photo, other = site["photos"]["cora_bart.jpg"], site["photos"]["rex.jpg"]
    page = signed_in(who).new_page()
    opened(page, f"/image/{photo}")
    typed(page, COMMENT, "The summer we painted the barn")
    with page.expect_navigation():  # a tag added: the page is loaded again
        page.fill("form.tag-form input", "picnic")
        page.press("form.tag-form input", "Enter")
    assert page.input_value(COMMENT) == "The summer we painted the barn"
    assert page.locator(".draft-note").inner_text() == "Not saved yet."
    opened(page, f"/image/{other}")
    assert page.input_value(COMMENT) == "" and not page.locator(".draft-note").count()  # in its own box only
    opened(page, f"/image/{photo}")
    assert page.input_value(COMMENT) == "The summer we painted the barn"
    with page.expect_navigation():
        page.locator(".comment-add button[type=submit]").click()
    page.wait_for_load_state()
    assert comments(con) == ["The summer we painted the barn"]
    assert page.input_value(COMMENT) == "" and page.evaluate(KEPT) is None  # sent: kept no more


def test_a_comment_sent_as_the_page_is_left_is_not_kept_as_unsent(signed_in, site, con):  # noqa: F811
    photo, other = site["photos"]["cora_bart.jpg"], site["photos"]["rex.jpg"]
    page = signed_in("Cora").new_page()
    for arrives in (True, False):  # left before the answer: it was saved, or it never got there
        opened(page, f"/image/{photo}")
        sent = f"The barn, {arrives}"
        typed(page, COMMENT, sent)
        page.route("**/comments", lambda route: arrives and route.fetch())  # the page never hears of either
        page.locator(".comment-add button[type=submit]").click()
        for _ in range(200):
            if not arrives or sent in comments(con):
                break
            page.wait_for_timeout(20)
        page.goto(f"/image/{other}")
        page.unroute("**/comments")
        opened(page, f"/image/{photo}")
        assert page.input_value(COMMENT) == ("" if arrives else sent)
    assert comments(con) == ["The barn, True"]


@pytest.mark.parametrize("tab", ["the same tab", "another tab"])
def test_signing_out_forgets_what_was_being_written(signed_in, site, tab):  # noqa: F811
    photo = site["photos"]["cora_bart.jpg"]
    browser = signed_in("Cora")
    page = browser.new_page()
    opened(page, f"/image/{photo}")
    typed(page, COMMENT, "Something for nobody else")
    leaves = page
    if tab == "another tab":
        leaves = browser.new_page()
        leaves.goto("/people")
    leaves.click(".avatar")
    leaves.click("[data-api='/auth/signout']")
    leaves.wait_for_url("**/signin**")
    page.goto(f"/image/{photo}")
    assert "/signin" in page.url and page.evaluate(KEPT) is None
    signed_in.again(browser, "Cora")
    opened(page, f"/image/{photo}")
    assert page.input_value(COMMENT) == ""


def test_what_was_being_written_is_there_after_signing_in_again(signed_in, site):  # noqa: F811
    """The session ended by itself: said as the comment is sent, with the way back in. Someone else signing in there
    doesn't get it."""
    photo = site["photos"]["cora_bart.jpg"]
    browser = signed_in("Cora")
    page = browser.new_page()
    opened(page, f"/image/{photo}")
    typed(page, COMMENT, "The summer we painted the barn")
    browser.clear_cookies()
    page.locator(".comment-add button[type=submit]").click()
    notice = page.locator("#notice")
    notice.get_by_text("You have been signed out").wait_for()
    notice.get_by_role("button", name="Sign in").click()
    page.wait_for_url(f"**/signin?next=%2Fimage%2F{photo}")
    signed_in.again(browser, "Cora")
    opened(page, f"/image/{photo}")
    assert page.input_value(COMMENT) == "The summer we painted the barn"
    signed_in.again(browser, "Tina")
    opened(page, f"/image/{photo}")
    assert page.input_value(COMMENT) == ""


def test_a_form_is_not_sent_again_while_its_page_loads(signed_in, site, con):  # noqa: F811
    photo = site["photos"]["cora_bart.jpg"]
    page = signed_in("Cora").new_page()
    opened(page, f"/image/{photo}")
    typed(page, COMMENT, "That is the old Buick")
    button = page.locator(".comment-add button[type=submit]").bounding_box()
    signed_in.held.append(f"/image/{photo}")  # the page takes its time to come back
    for _ in range(3):  # (by the mouse alone: Playwright's own click waits for the page)
        page.mouse.click(button["x"] + 5, button["y"] + 5)
        page.wait_for_timeout(300)
    assert comments(con) == ["That is the old Buick"]
    with page.expect_navigation():
        signed_in.held.clear()
    assert page.locator(".comment-add button[type=submit]").is_enabled()


def test_leaving_a_recording_not_kept_yet_asks_first(signed_in, site, con):  # noqa: F811
    page = signed_in("Cora").new_page()
    asked = []
    page.on("dialog", lambda d: (asked.append(d.type), d.dismiss()))  # stay
    page.goto(f"/person/{site['people']['Cora']}")
    page.wait_for_selector("[data-story-form][data-ready]", state="attached")
    page.evaluate("document.querySelectorAll('main details').forEach((d) => d.open = true)")
    page.set_input_files("[data-story-form] input[type=file]",
                         {"name": "farm.webm", "mimeType": "audio/webm", "buffer": b"\x1a\x45\xdf\xa3" + b"sound" * 200})
    page.wait_for_selector("[data-recorded]:not([hidden])")
    # saved meanwhile: said, the recording is still there, and another can follow
    for name in ("Corrie", "Coco"):
        page.fill("form[data-api$='/names'] input[name=name]", name)
        page.press("form[data-api$='/names'] input[name=name]", "Enter")
        page.locator("#notice", has_text="once your recording is kept").wait_for()
        page.locator("#notice .close").click()
    assert {r[0] for r in con.execute("SELECT name FROM person_name")} >= {"Corrie", "Coco"} and not asked
    page.locator("a[href='/people']").first.click(no_wait_after=True)
    page.wait_for_timeout(300)
    assert asked == ["beforeunload"] and f"/person/{site['people']['Cora']}" in page.url
    assert page.locator("[data-recorded]").is_visible()


def test_a_waiting_upload_keeps_the_folder_it_was_picked_for(signed_in):
    page = signed_in("Cora").new_page()
    held, sent = [], {}

    def taken(route):
        asked = parse_qs(urlsplit(route.request.url).query)
        sent[asked["path"][0]] = asked.get("folder", [""])[0]
        held.append(route)
    page.route("**/api/upload?*", taken)
    page.goto("/upload")
    pick = page.locator("input[data-pick]:not([webkitdirectory])")

    def files(name, n):
        return [{"name": f"{name}{k}.jpg", "mimeType": "image/jpeg", "buffer": f"{name}{k}".encode()} for k in range(n)]
    page.fill("input[name=folder]", "Beach 2024")
    pick.set_input_files(files("beach", 5))  # three go up at a time: two wait
    page.fill("input[name=folder]", "Christmas 2023")
    pick.set_input_files(files("tree", 1))
    for _ in range(200):
        while held:
            held.pop().fulfill(json={})
        if len(sent) == 6:
            break
        page.wait_for_timeout(20)
    assert sent == {**{f"beach{k}.jpg": "Beach 2024" for k in range(5)}, "tree0.jpg": "Christmas 2023"}


def test_an_albums_order_kept_is_the_last_one_shown(signed_in, site, con):  # noqa: F811
    photos = [site["photos"][n] for n in ("cora_bart.jpg", "rex.jpg", "hank.jpg", "hank_sam.jpg", "rufus.jpg")]
    album = albums.create(con, "Trip", None)
    albums.add(con, album, photos)
    con.commit()
    page = signed_in("Sam").new_page()
    orders = []
    page.route("**/order", lambda route: orders.append(route) if not orders else (orders.append(route), route.continue_()))
    page.goto(f"/album/{album}")
    down = page.locator(f"li[data-image='{photos[0]}'] [data-move='1']")
    for _ in range(3):
        down.click()
    page.wait_for_timeout(200)
    assert len(orders) == 1  # the first is on its way: the others wait for its answer
    with page.expect_response("**/order"):
        orders[0].continue_()
    for _ in range(200):
        kept = [r[0] for r in con.execute("SELECT image_id FROM album_photo WHERE album_id = ? ORDER BY position",
                                          (album,))]
        if kept == photos[1:4] + photos[:1] + photos[4:]:
            break
        page.wait_for_timeout(20)
    assert kept == photos[1:4] + photos[:1] + photos[4:] and len(orders) == 2
    assert kept == page.evaluate("[...document.querySelectorAll('ol[data-album] li')].map((li) => +li.dataset.image)")


def test_a_swipe_may_begin_on_a_face(signed_in, site, con):  # noqa: F811
    photo, after = site["photos"]["cora_bart.jpg"], site["photos"]["rex.jpg"]
    album = albums.create(con, "Trip", None)
    albums.add(con, album, [photo, after])
    con.commit()
    browser = signed_in("Sam", phone=True)
    page = browser.new_page()
    fingers = browser.new_cdp_session(page)

    def finger(kind, *at):
        fingers.send("Input.dispatchTouchEvent",
                     {"type": kind, "touchPoints": [{"x": x, "y": y, "id": n} for n, (x, y) in enumerate(at)]})

    def face():
        page.goto(f"/image/{photo}?ctx=album:{album}")
        page.wait_for_function("document.querySelector('[data-photo]')?.complete")
        page.wait_for_selector("[data-viewer] a[rel=next]", state="attached")
        box = page.locator(".face-box").first.bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    x, y = face()
    finger("touchStart", (x, y))  # a tap is the face's own
    finger("touchEnd")
    page.wait_for_selector(".sheet-open")
    x, y = face()
    finger("touchStart", (x - 10, y))  # two fingers on it zoom
    finger("touchStart", (x - 10, y), (x + 10, y))
    for k in range(1, 6):
        finger("touchMove", (x - 10 - 5 * k, y), (x + 10 + 5 * k, y))
    finger("touchEnd")
    assert "scale" in page.locator("[data-zoom]").evaluate("(e) => e.style.transform")
    assert not page.locator(".sheet-open").count()
    x, y = face()
    finger("touchStart", (x, y))  # and a swipe steps to the next photo
    for k in range(1, 9):
        finger("touchMove", (x - 18 * k, y))
    finger("touchEnd")
    page.wait_for_url(f"**/image/{after}?*")


def test_a_mouse_let_go_outside_the_photo_holds_nothing(signed_in, site):  # noqa: F811
    page = signed_in("Sam").new_page()
    page.goto(f"/image/{site['photos']['cora_bart.jpg']}")
    page.wait_for_function("document.querySelector('[data-photo]')?.complete")
    face, stage = page.locator(".face-box").first.bounding_box(), page.locator("[data-stage]").bounding_box()
    x, y = face["x"] + face["width"] / 2, face["y"] + face["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(stage["x"] + stage["width"] + 60, y, steps=4)
    page.mouse.up()
    page.mouse.move(x, y, steps=4)
    page.keyboard.down("Control")
    page.mouse.wheel(0, -200)
    page.keyboard.up("Control")
    where = "document.querySelector('[data-zoom]').style.transform"
    page.wait_for_function(f"{where}.includes('scale')")
    zoomed = page.evaluate(where)
    page.mouse.move(x + 90, y + 50, steps=4)
    page.wait_for_timeout(100)
    assert page.evaluate(where) == zoomed
