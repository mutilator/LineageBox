"""Home: its memories, the newest photos by the day they were taken, the storage meter; the Status page's storage;
and what pointing at a face shows (the whole photo, with the face's place on it)."""
import json
import re
import shutil
from collections import namedtuple
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from lineagebox import (access, accounts, albums, catalog, cleanup, db, events, family, memories, people, settings,
                        storage, tagging, tour_suggestions, tours)
from lineagebox.ingest import ingest
from lineagebox.scan import scan
from lineagebox.web import app as webapp
from lineagebox.web.routes import home
from lineagebox.web.routes.home import by_day
from tests.conftest import LAN, rel, stop_the_clock, write_jpeg
from tests.test_access_web import signed_in, site  # noqa: F401 - site is a fixture

APP = {"X-Requested-With": "lineagebox"}
NOW = datetime(2026, 10, 15, 12)  # what Home shows depends on the day: here it is always this one
TODAY = NOW.date()
FIVE_AGO = memories.same_day(TODAY, TODAY.year - 5)


@pytest.fixture(autouse=True)
def that_day(monkeypatch):
    stop_the_clock(monkeypatch, NOW)


@pytest.fixture
def dated(con, cfg, library, that_day):
    """Five photos from this week five years ago (over two days), two from three years ago (too few for a memory),
    one from yesterday and one from 40 days ago. Returns file name -> image id."""
    shots = {f"ago5_{i}.jpg": FIVE_AGO - timedelta(days=i % 2) for i in range(5)}
    shots |= {f"ago3_{i}.jpg": memories.same_day(TODAY, TODAY.year - 3) for i in range(2)}
    shots |= {"yesterday.jpg": TODAY - timedelta(days=1), "earlier.jpg": TODAY - timedelta(days=40)}
    for i, (name, day) in enumerate(shots.items()):
        write_jpeg(library / "Dated" / name, size=(150, 100), color=(25 * i, 90, 140),
                   taken=f"{day:%Y:%m:%d} 10:00:00")
    scan(con, cfg)
    ingest(con, cfg)
    con.execute("UPDATE image SET sharpness = 100")  # flat test colors look blurry
    con.commit()
    return {name: con.execute("SELECT image_id FROM file WHERE path = ?", (rel("Dated", name),)).fetchone()[0]
            for name in shots}


def sha(con, image_id):
    return catalog.image(con, image_id)["sha256"]


def test_photos_by_day():
    today = date(2026, 11, 5)  # a Thursday
    row = lambda day, w=150, h=100: {"taken_at": f"{day}T10:00:00", "width": w, "height": h, "id": 0}
    rows = [row("2026-11-05"), row("2026-11-04"), row("2026-10-31"), row("2026-10-28"), row("2026-10-27"),
            *[row("2026-10-12", 300, 200)] * 4, row("2025-11-05", 10000, 100), row("2025-11-05", 100, 0)]
    days = by_day(rows, today)
    assert [(d["label"], d["month"]) for d in days] == [
        ("Today", None), ("Yesterday", None), ("Saturday", None), ("Wed, Oct 28", "October"), ("Tue, Oct 27", None),
        ("Mon, Oct 12", None), ("Wed, Nov 5, 2025", "November 2025")]
    assert [p["ratio"] for p in days[-1]["photos"]] == [2.5, 1.0]  # a panorama in bounds; a size unknown: square


def test_home_shows_the_newest_photos_by_day(dated, cfg, con):
    # a face low in yesterday's photo: its square, as Photo tiles makes them unless Whole photos is chosen, aims at it
    con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding)
                   VALUES (?, 0.4, 0.8, 0.5, 0.95, 0.9, 20, zeroblob(2048))""", (dated["yesterday.jpg"],))
    con.commit()
    page = TestClient(webapp.create_app(cfg), client=LAN).get("/home").text
    latest = page.split('id="latest"')[1]
    assert "<h3>Yesterday</h3>" in latest
    assert latest.index(sha(con, dated["yesterday.jpg"])) < latest.index(sha(con, dated["earlier.jpg"]))
    assert f'<h2 class="month">{TODAY - timedelta(days=40):%B}' in latest
    assert "--r: 1.5" in latest  # each photo as wide as its shape, for Whole photos
    tile = latest.split(sha(con, dated["yesterday.jpg"]))[1].split(">")[0]
    assert 'style="object-position:' in tile
    # photos with no day known (only their file's time) aren't in the days: they are under Recently added
    undated = con.execute("SELECT image_id FROM file WHERE path = ?", (rel("transparent.png"),))
    small = sha(con, undated.fetchone()[0])
    assert small in latest.split("Recently added")[1] and small not in latest.split("Recently added")[0]
    assert 'data-later="/home/memories"' in page


def test_a_members_home_shows_her_own_family_first(site, cfg, con):
    """Cora's parents, partner, brother and sister first; then the rest she sees, without those again. The catalog is
    mostly the admin's family, whose photos would fill her Home otherwise."""
    ph, p = site["photos"], site["people"]
    con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-01-01')",
                (ph["scenery.jpg"], p["Bella"]))  # her niece: family she sees, but not her own
    con.commit()
    page = signed_in(cfg, con, site["who"]["Cora"]).get("/home").text
    ours, rest = page.split('id="family-latest"')[1].split('id="latest"')
    assert "Recent photos of your family" in ours and "<h2>Most recent photos</h2>" in rest
    assert "your closest family: Nell, Rex, Milo, Bart, Sam." in ours  # parents, partner, then brother and sister
    for name in ("cora_bart.jpg", "rex.jpg", "hank_sam.jpg"):  # her, her father (recognized), her brother
        assert sha(con, ph[name]) in ours and sha(con, ph[name]) not in rest, name
    assert sha(con, ph["scenery.jpg"]) not in ours and sha(con, ph["scenery.jpg"]) in rest
    assert sha(con, ph["hidden.jpg"]) not in page
    # an admin's Home is as before, and so is a member's who isn't anyone in the tree
    assert 'id="family-latest"' not in signed_in(cfg, con, site["who"]["Sam"]).get("/home").text
    con.execute("UPDATE account SET person_id = NULL WHERE id = ?", (site["who"]["Tina"]["id"],))
    con.commit()
    assert 'id="family-latest"' not in signed_in(cfg, con, site["who"]["Tina"]).get("/home").text
    assert [p[n] for n in ("Cora", "Nell", "Rex", "Milo", "Bart", "Sam")] == family.immediate(family.load(con),
                                                                                              p["Cora"])


def test_former_partners_are_among_home_tiles_unless_hidden(site, cfg, con):
    """A former husband or wife is family on Home like anyone else, last of the tiles, and one tile hides them all;
    what this browser chose is remembered."""
    p = site["people"]
    tina = signed_in(cfg, con, site["who"]["Tina"])
    tiles = lambda page: re.findall(r'href="/home/person/(\d+)"', page.split('class="kin-buttons home-kin"')[1]
                                    .split("</nav>")[0])
    page = tina.get("/home").text
    assert tiles(page)[-1] == str(p["Ed"]) and tiles(page)[0] == str(p["Tina"])  # hers first, the one she had last
    assert "<b>Ed</b>" in page and "Hide former partners" in page
    hidden = tina.get("/home?formers=0").text
    assert str(p["Ed"]) not in tiles(hidden) and "Show former partners" in hidden
    assert tina.cookies.get("formers") == "0"
    assert str(p["Ed"]) not in tiles(tina.get("/home").text)        # remembered, without the choice in the address
    assert str(p["Ed"]) in tiles(tina.get("/home?formers=1").text)  # and shown again
    # nobody else's tiles change, and the choice is only offered to those who have one
    cora = signed_in(cfg, con, site["who"]["Cora"])
    assert "former partners" not in cora.get("/home").text
    assert family.immediate(family.load(con), p["Tina"], formers=False)[-1] != p["Ed"]


def test_a_button_for_each_of_her_family_opens_their_own_home(site, cfg, con):
    ph, p = site["photos"], site["people"]
    cora = signed_in(cfg, con, site["who"]["Cora"])
    page = cora.get("/home").text
    buttons = page.split('class="kin-buttons home-kin"')[1].split("</nav>")[0]
    # right under the memories, on the first screen, above her family's photos
    assert page.index('id="memories"') < page.index('class="kin-buttons home-kin"') < page.index('id="family-latest"')
    assert re.findall(r'href="/home/person/(\d+)"', buttons) == [str(p[n]) for n in ("Cora", "Nell", "Rex", "Milo",
                                                                                    "Bart", "Sam")]
    assert "<b>Cora</b><small>you</small>" in buttons  # her own first: only photos of her
    assert "<b>Bart</b><small>your sibling</small>" in buttons  # no sex entered: sibling, not brother
    assert f'<img src="/face/{site["faces"]["cora_bart.jpg"][1]}"' in buttons  # his face; none for those with none
    bart = cora.get(f"/home/person/{p['Bart']}").text
    assert "<h1>Bart</h1>" in bart and "your sibling" in bart and "Recent photos of Bart" in bart
    assert sha(con, ph["cora_bart.jpg"]) in bart and sha(con, ph["rex.jpg"]) not in bart
    assert f'data-later="/home/person/{p["Bart"]}/memories"' in bart and f'href="/person/{p["Bart"]}"' in bart
    assert cora.get(f"/home/person/{p['Bart']}/memories").status_code == 200
    part = cora.get(f"/home/family?before=2011-01-01&person={p['Bart']}").text
    assert "That's all of them." in part
    for hidden in (p["Zed"], p["Hank"]):  # not hers to see
        assert cora.get(f"/home/person/{hidden}").status_code == 404
        assert cora.get(f"/home/family?before=2030-01-01&person={hidden}").status_code == 404
    assert "Recent photos of you" in cora.get(f"/home/person/{p['Cora']}").text


def test_photos_with_no_certain_date_are_still_on_a_persons_home(site, cfg, con):
    """The days keep to photos dated to the day, since a date from a file's name or from when it was copied would put
    an old photo under a recent day. Those photos, and photos with no date at all, are now under the days as More
    photos: before this they were nowhere on that page, so someone whose photos are all like that had an empty one."""
    ph, p = site["photos"], site["people"]
    copied, undated = ph["cora_bart.jpg"], ph["hidden.jpg"]
    con.execute("UPDATE image SET taken_at_source = 'mtime' WHERE id = ?", (copied,))
    con.execute("UPDATE image SET taken_at = NULL, taken_at_source = NULL, hidden = 0 WHERE id = ?", (undated,))
    con.commit()
    cora = signed_in(cfg, con, site["who"]["Cora"])
    page = cora.get(f"/home/person/{p['Cora']}").text  # her own: "of you"
    days, more = page.split('id="person-more"')
    assert "More photos of you" in more and "aren't certain" in more
    assert sha(con, copied) in more and sha(con, copied) not in days
    assert sha(con, ph["rex.jpg"]) not in more   # her father's photo, dated to the day, stays among the days
    # her brother's page says his name, and a photo with no date at all is there too
    bart = cora.get(f"/home/person/{p['Bart']}").text
    assert "More photos of Bart" in bart and sha(con, copied) in bart.split('id="person-more"')[1]
    assert sha(con, undated) in more     # no date at all: it would have been nowhere before
    assert cora.get(f"/home/person/{p['Zed']}").status_code == 404  # not hers to see


def test_everyone_in_the_tree_has_a_button_for_their_own_photos(site, cfg, con):
    """An admin's Home doesn't put their family's photos first, but has the buttons: their own, then their immediate
    family's. An account that isn't anyone has none (the "me" setting is whoever keeps the catalog), and with
    accounts off the person marked with This is me has them."""
    p = site["people"]
    con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('me', ?)", (str(p["Rex"]),))
    con.commit()
    buttons = lambda page: re.findall(r'class="kin-button" href="/home/person/(\d+)"', page)
    closest = lambda who: [str(x) for x in family.immediate(family.load(con), p[who])]
    sam = signed_in(cfg, con, site["who"]["Sam"])
    page = sam.get("/home").text
    assert buttons(page) == closest("Sam") and closest("Sam")[0] == str(p["Sam"]) and len(closest("Sam")) > 3
    assert "<b>Sam</b><small>you</small>" in page and "<b>Cora</b><small>your sibling</small>" in page
    assert 'id="family-latest"' not in page
    assert "Recent photos of you" in sam.get(f"/home/person/{p['Sam']}").text
    assert "Recent photos of Rex" in sam.get(f"/home/person/{p['Rex']}").text  # the "me" setting isn't Sam
    con.execute("UPDATE account SET person_id = NULL WHERE id = ?", (site["who"]["Sam"]["id"],))
    con.commit()
    assert buttons(signed_in(cfg, con, site["who"]["Sam"]).get("/home").text) == []
    con.execute("DELETE FROM settings WHERE key = 'accounts_enabled'")
    con.commit()
    home_alone = TestClient(webapp.create_app(cfg), client=LAN)
    page = home_alone.get("/home").text
    assert buttons(page) == closest("Rex") and "<b>Rex</b><small>you</small>" in page
    assert "Recent photos of you" in home_alone.get(f"/home/person/{p['Rex']}").text


def test_older_photos_of_her_family_however_long_ago(site, cfg, con, monkeypatch):
    """Show older photos of your family goes back a few days at a time, to the first."""
    monkeypatch.setattr(home, "FAMILY", 1)
    monkeypatch.setattr(home, "FAMILY_MOST", 1)
    monkeypatch.setattr(home, "FAMILY_MORE", 1)
    ph = site["photos"]
    cora = signed_in(cfg, con, site["who"]["Cora"])
    ours = cora.get("/home").text.split('id="family-latest"')[1].split('id="latest"')[0]
    assert sha(con, ph["hank_sam.jpg"]) in ours and sha(con, ph["rex.jpg"]) not in ours
    url = re.search(r'data-append="([^"]+)"', ours).group(1).replace("&amp;", "&")
    assert url == "/home/family?before=2013-05-04&month=2013-05"
    part = cora.get(url).text
    assert sha(con, ph["rex.jpg"]) in part and "<html" not in part and '<h3 class="month">May 2011</h3>' in part
    part = cora.get(re.search(r'data-append="([^"]+)"', part).group(1).replace("&amp;", "&")).text
    assert sha(con, ph["cora_bart.jpg"]) in part and "That's all of them." in part
    # the photos above were from another May: its name isn't said twice
    assert "May 2010" in cora.get("/home/family?before=2011-05-02&month=2011-06").text
    assert "May 2010" not in cora.get("/home/family?before=2011-05-02&month=2010-05").text
    assert cora.get("/home/memories").status_code == 200


def test_a_day_with_more_photos_than_are_shown_at_once_goes_on(con, cfg, library, monkeypatch):
    """The rest of a wedding day comes with Show older photos, under the same day, before the days before it."""
    monkeypatch.setattr(home, "FAMILY", 2)
    monkeypatch.setattr(home, "FAMILY_MOST", 3)
    monkeypatch.setattr(home, "FAMILY_MORE", 2)
    ada = people.person_id(con, "Ada Baker")
    for k in range(8):  # two were taken at once, the one shown last among them
        day = date(2020, 6, 20) if k < 7 else date(2020, 6, 1)
        write_jpeg(library / "Wedding" / f"{k}.jpg", size=(150, 100), color=(30 * k, 90, 140),
                   taken=f"{day:%Y:%m:%d} 10:0{min(k, 3)}:00")
    scan(con, cfg)
    ingest(con, cfg)
    con.execute("""INSERT INTO image_person(image_id, person_id, added_at)
                   SELECT image_id, ?, '2026-01-01' FROM file WHERE path LIKE '%Wedding%'""", (ada,))
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    parts, shown = [client.get(f"/home/person/{ada}").text.split('class="days"', 1)[1]], []
    while more := re.search(r'data-append="([^"]+)"', parts[-1]):
        parts.append(client.get(more[1].replace("&amp;", "&")).text)
    for part in parts:
        shown.append([int(i) for i in re.findall(r'class="tile" href="/image/(\d+)', part)])
    assert [len(ids) for ids in shown] == [3, 3, 2] and len({i for ids in shown for i in ids}) == 8
    assert ["Sat, Jun 20" in part for part in parts] == [True, False, False]  # its heading is above them
    assert "Mon, Jun 1" in parts[2] and "That's all of them." in parts[2]
    # the last one shown was taken away meanwhile: on from the day before, rather than nothing
    gone = client.get(f"/home/family?before=2020-06-20&after=99999&month=2020-06&person={ada}").text
    assert "Mon, Jun 1" in gone


def test_a_members_memories_are_her_familys_days(con, cfg, library):
    """Runs of days with photos of her family, however long ago, named by a life event on those days, the tags on
    them, or else their days and who is in them; the newest first."""
    today = date(2026, 10, 1)  # none of these are this week in another year
    days = {"wed": date(2012, 6, 16), "xmas": date(2018, 12, 24), "married": date(2020, 7, 4),
            "plain": today - timedelta(days=400)}
    for n, (key, day) in enumerate(days.items()):
        for i in range(5):
            write_jpeg(library / "Family" / f"{key}{i}.jpg", size=(150, 100), color=(40 * n, 30 * i, 120),
                       taken=f"{day:%Y:%m:%d} 1{i}:00:00")
    scan(con, cfg)
    ingest(con, cfg)
    con.execute("UPDATE image SET sharpness = 100")
    ana, tom, ruth, grace = (people.person_id(con, n) for n in ("Ana Miller", "Tom Miller", "Ruth Miller",
                                                                 "Grace Baker"))
    family.link(con, ana, "husband", tom)
    family.link(con, ana, "daughter", ruth)
    family.link(con, ana, "mother", grace)
    events.save(con, None, tag="MARR", couple=(ana, tom), date_text="2020-07-04")
    plain = days["plain"]
    events.save(con, None, tag="DEAT", person_id=grace, date_text=plain.isoformat())  # her photos that day: a beach
    events.save(con, None, tag="GRAD", person_id=tom, date_text="2018-12-24")  # he isn't in them: Christmas still
    photo = lambda key, i: con.execute("SELECT image_id FROM file WHERE path = ?",  # noqa: E731
                                       (rel("Family", f"{key}{i}.jpg"),)).fetchone()[0]
    for key in days:
        for i in range(5):
            con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-01-01')",
                        (photo(key, i), ruth if key == "wed" else ana))
    for name, key, n in (("wedding", "wed", 3), ("Christmas", "xmas", 2), ("beach", "plain", 5)):
        tag = con.execute("INSERT INTO tag(name) VALUES (?)", (name,)).lastrowid
        for i in range(n):
            con.execute("INSERT INTO image_tag(image_id, tag_id, source) VALUES (?, ?, 'user')", (photo(key, i), tag))
    con.commit()
    kin = family.immediate(family.load(con), ana)
    assert kin == [ana, grace, tom, ruth]
    found = memories.family_occasions(con, kin, today)
    assert [(m["title"], m["sub"]) for m in found] == [
        (f"{plain:%B} {plain.day}, {plain.year}", "With Ana · 5 photos"),
        ("Ana Miller and Tom Miller's wedding", "July 4, 2020 · 5 photos"),
        ("Christmas 2018", "December 24, 2018 · 5 photos"),
        ("Ruth Miller's wedding", "June 16, 2012 · 5 photos")]
    assert all(m["href"].startswith("/tours/try?") and m["count"] == 5 for m in found)
    assert [m["why"] for m in found] == [
        "", "the family tree has Ana Miller and Tom Miller's wedding on these days, and Ana Miller is in 5 of the 5 "
            "photos", "2 of the 5 photos are tagged christmas",
        "3 of the 5 photos are tagged wedding, and Ruth Miller is in 5 of them"]
    # a death names a day only when its photos are of the funeral
    funeral = con.execute("INSERT INTO tag(name) VALUES ('funeral')").lastrowid
    for i in range(2):
        con.execute("INSERT INTO image_tag(image_id, tag_id, source) VALUES (?, ?, 'user')",
                    (photo("plain", i), funeral))
    con.commit()
    assert memories.family_occasions(con, kin, today)[0]["title"] == "Remembering Grace Baker"
    assert memories.years_ago(con, today, people=kin) == []
    assert memories.family_occasions(con, [grace], today) == []  # nothing of her mother alone


def test_in_a_year_of_everyday_photos_only_the_busiest_days_are_events():
    start = date(2025, 1, 1)
    days = {start + timedelta(days=2 * k): [k] * 3 for k in range(40)}  # three photos every other day
    days |= {date(2025, 6, 14): [1] * 8, date(2025, 6, 15): [2] * 7,  # a weekend: one event
             date(2025, 7, 4): [3] * 5,  # a little busier than usual: not one
             date(2025, 12, 25): [4] * 9}
    assert [(r["first"], r["last"], len(r["ids"])) for r in memories.grouped(days)] == [
        (date(2025, 6, 14), date(2025, 6, 15), 15), (date(2025, 12, 25), date(2025, 12, 25), 9)]
    # a few days with photos: any of them, a day without allowed
    few = {date(2012, 6, 16): [1] * 3, date(2012, 6, 18): [2] * 2, date(2012, 9, 1): [3] * 2}
    assert [(r["first"], r["last"]) for r in memories.grouped(few)] == [(date(2012, 6, 16), date(2012, 6, 18))]


def test_each_year_on_the_timeline_has_its_events(dated, cfg, con):
    """Every year loads its events when pointed at or opened, the years grouped by decade with a button to jump to
    each. An event is a run of days with photos, named by the tags on them, or by its days."""
    tag = con.execute("INSERT INTO tag(name) VALUES ('wedding')").lastrowid
    for i in range(3):
        con.execute("INSERT INTO image_tag(image_id, tag_id, source) VALUES (?, ?, 'user')",
                    (dated[f"ago5_{i}.jpg"], tag))
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/timeline").text
    # each a link to the year, and beside it, not around it, a fold for its events
    years = re.findall(r'<a class="year" href="/timeline/(\d+)">(?:(?!</a>).)*</a>\s*'
                       r'<details class="year-glance" data-glance>\s*<summary[^>]*>Events</summary>', page, re.S)
    assert years == sorted(years, reverse=True) and len(years) > 3 and page.count('class="year"') == len(years)
    assert all(f'data-on-open="/timeline/{y}/events"' in page for y in years) and "/static/timeline.js" in page
    decades = {int(y) // 10 * 10 for y in years}
    assert all(f'href="#d{d}"' in page and f'<section class="decade-group" id="d{d}"' in page for d in decades)
    assert page.index(f'id="d{max(decades)}"') < page.index(f'id="d{min(decades)}"') or len(decades) == 1
    events = client.get(f"/timeline/{FIVE_AGO.year}/events").text
    assert "<html" not in events and f"<b>A wedding, {FIVE_AGO.year}</b>" in events and "5 photos" in events
    href = re.search(r'class="event-card" href="([^"]+)"', events).group(1).replace("&amp;", "&")
    assert client.get(href).status_code == 200 and sha(con, dated["ago5_0.jpg"]) in client.get(href).text
    three_ago = memories.same_day(TODAY, TODAY.year - 3).year
    assert "No events in" in client.get(f"/timeline/{three_ago}/events").text  # two photos: not an event
    assert 'data-later="/timeline/' in client.get(f"/timeline/{FIVE_AGO.year}").text  # the year's own page too


def test_memories_from_this_week_in_earlier_years(dated, cfg, con):
    found = memories.years_ago(con, TODAY)
    assert [(m["title"], m["count"]) for m in found] == [("5 years ago", 5)]  # three years ago had only two
    assert found[0]["sub"].endswith(str(FIVE_AGO.year)) and found[0]["cover"] in {
        sha(con, dated[f"ago5_{i}.jpg"]) for i in range(5)}
    client = TestClient(webapp.create_app(cfg), client=LAN)
    row = client.get("/home/memories").text
    assert "<b>5 years ago</b>" in row and found[0]["href"].replace("&", "&amp;") in row
    page = client.get(found[0]["href"]).text  # it plays like a tour, and isn't one yet
    assert all(sha(con, dated[f"ago5_{i}.jpg"]) in page for i in range(5))
    assert sha(con, dated["yesterday.jpg"]) not in page
    assert "Keep as a tour" in page and "Download all" not in page and found[0]["sub"] in page
    body = parse_qs(urlsplit(found[0]["href"]).query)["body"][0]
    r = client.post("/api/tours", content=body, headers={**APP, "Content-Type": "application/json"})
    saved = tours.tour(con, int(r.json()["go"].rsplit("/", 1)[1]))
    assert saved["name"] == found[0]["sub"] and len(tours.photos(con, saved["spec"])) == 5


def test_memories_leave_out_photos_known_only_by_their_year(con, cfg, library):
    """A folder named for a year puts its undated photos on January 1, and a date given by hand as a year in the
    middle of it: a memory of days near those is still only of the photos taken then."""
    for i in range(5):
        write_jpeg(library / "New Year" / f"{i}.jpg", size=(150, 100), color=(40 * i, 90, 140),
                   taken="2012:01:02 10:00:00")
        write_jpeg(library / "Scans 2012" / f"{i}.jpg", size=(150, 100), color=(90, 40 * i, 20))
        write_jpeg(library / "Lake" / f"{i}.jpg", size=(150, 100), color=(20, 90, 40 * i),
                   taken="2012:07:02 10:00:00")
    by_hand = library / "By hand" / "0.jpg"
    write_jpeg(by_hand, size=(150, 100), color=(200, 200, 40))
    scan(con, cfg)
    ingest(con, cfg)
    con.execute("UPDATE image SET sharpness = 100")
    photo = con.execute("SELECT image_id FROM file WHERE path = ?", (rel("By hand", "0.jpg"),)).fetchone()[0]
    tagging.set_date(con, [photo], "2012")
    con.commit()
    jan = memories.years_ago(con, date(2026, 1, 1))
    assert [(m["title"], m["count"]) for m in jan] == [("14 years ago", 5)]
    july = memories.years_ago(con, date(2026, 7, 2))
    assert [(m["title"], m["count"]) for m in july] == [("14 years ago", 5)]
    assert {(m["when"], m["count"]) for m in memories.year_events(con, 2012, date(2026, 1, 1))} == {
        ("January 2, 2012", 5), ("July 2, 2012", 5)}
    # and when it is opened or kept as a tour
    spec = json.loads(parse_qs(urlsplit(jan[0]["href"]).query)["body"][0])["spec"]
    assert len(tours.photos(con, tours.clean(spec))) == 5


def test_a_tour_not_saved_yet_has_its_photos_ticked_and_put_in_an_album(dated, cfg, con):
    """Select photos on a memory's tour, as on a saved one: no saving a tour first to make an album of it."""
    client = TestClient(webapp.create_app(cfg), client=LAN)
    href = memories.years_ago(con, TODAY)[0]["href"]
    page = client.get(href).text
    assert href.replace("&", "&amp;") + "&amp;select=1" in page and "Select photos" in page
    ticking = client.get(href + "&select=1").text
    assert 'class="select-form"' in ticking and "Done selecting" in ticking and "data-everything" in ticking
    everything = json.loads(re.search(r"<script type=\"application/json\" data-everything>(.*?)</script>",
                                      ticking).group(1))
    assert sorted(everything) == sorted(dated[f"ago5_{i}.jpg"] for i in range(5))
    # its photos' next pieces keep their tick boxes too (pieces.py)
    assert 'type="checkbox"' in client.get(href + "&select=1&skip=0&upto=9&piece=1").text
    r = client.post("/api/albums/add", json={"album": "Five years ago", "image_ids": everything}, headers=APP)
    assert r.status_code == 200, r.text
    album = con.execute("SELECT id FROM album WHERE name = 'Five years ago'").fetchone()[0]
    assert sorted(albums.photo_ids(con, album)) == sorted(everything)
    assert tours.tours(con) == []  # and no tour was saved on the way


def test_a_tour_not_saved_yet_must_make_sense(dated, cfg, con):
    client = TestClient(webapp.create_app(cfg), client=LAN)
    for body in ("", "not json", "[1]", '{"type": 99999}', '{"spec": {"who": "x"}}',
                 '{"spec": {"who": {"mode": "person", "person_ids": [99999]}}}'):
        assert client.get("/tours/try", params={"body": body}).status_code == 404, body


def test_own_tours_and_suggestions_join_the_memories(dated, cfg, con):
    tid = tours.save_tour(con, None, None, tours.clean({"title": "All of them"}), "All of them")
    own = memories.own_tours(con, tours.tours(con), TODAY)
    assert [(m["title"], m["href"]) for m in own] == [("All of them", f"/tour/{tid}")]
    suggested = memories.suggested([{"name": "Owen through the years", "why": "the person in the most photos",
                                     "count": 20, "covers": ["a", "b"], "body": {"type": 3, "person": 1}}], TODAY)
    assert suggested[0]["href"] == memories.try_href({"type": 3, "person": 1}) and suggested[0]["cover"] in "ab"
    years = memories.years_ago(con, TODAY)
    assert memories.row(years, suggested * 3, own) == years + suggested * 2 + own + suggested
    assert f'href="/tour/{tid}"' in TestClient(webapp.create_app(cfg), client=LAN).get("/home/memories").text


def kept_a_while(con, account_id=None, title=None, **ago):
    """Make the memories kept for an account look made some time ago (ago: timedelta's words), each retitled so that
    a page showing them can be told from one showing new ones."""
    row = con.execute("SELECT cards FROM memories_kept WHERE account_id IS ?", (account_id,)).fetchone()
    cards = [{**x, "title": title or x["title"]} for x in json.loads(row[0])]
    made = (NOW - timedelta(**ago)).isoformat(timespec="seconds")
    con.execute("UPDATE memories_kept SET made_at = ?, cards = ? WHERE account_id IS ?",
                (made, json.dumps(cards), account_id))
    con.commit()


def test_memories_are_kept_until_new_ones_are_due(dated, cfg, con):
    """Made the first time Home asks, and kept in the catalog: a change made anywhere on the site, or a restart, no
    longer throws them away. Once they are due (Settings → Browsing: 1 day), the kept ones are shown while new ones
    are made on the side, and the next Home has those."""
    app = webapp.create_app(cfg)
    client = TestClient(app, client=LAN)
    assert "<b>5 years ago</b>" in client.get("/home/memories").text
    assert [x["title"] for x in memories.kept(con, None, True)["cards"]] == ["5 years ago"]
    kept_a_while(con, title="As they were kept", hours=0)
    assert client.post("/api/settings", json={"hover_preview_ms": 400}, headers=APP).status_code == 200
    assert "<b>As they were kept</b>" in TestClient(webapp.create_app(cfg), client=LAN).get("/home/memories").text
    kept_a_while(con, days=1)  # made yesterday: due
    assert "<b>As they were kept</b>" in client.get("/home/memories").text  # shown while the new ones are made
    app.state.site.settle()
    assert "<b>5 years ago</b>" in client.get("/home/memories").text
    # a photo that went since they were made: its memory is left out until the next ones
    cover = memories.kept(con, None, True)["cards"][0]["cover"]
    con.execute("UPDATE file SET missing = 1 WHERE image_id = (SELECT id FROM image WHERE sha256 = ?)", (cover,))
    con.commit()
    assert "5 years ago" not in client.get("/home/memories").text


def test_new_photos_bring_new_memories_at_most_hourly(dated, cfg, con, library):
    """New photos to see make new memories, but no more than once an hour: a library being read in would otherwise
    have them made again on every visit."""
    app = webapp.create_app(cfg)
    client = TestClient(app, client=LAN)
    client.get("/home/memories")
    kept_a_while(con, title="Before the new photo", minutes=10)
    write_jpeg(library / "Dated" / "ago5_new.jpg", size=(150, 100), color=(5, 200, 9),
               taken=f"{FIVE_AGO:%Y:%m:%d} 12:00:00")
    scan(con, cfg)
    ingest(con, cfg)
    con.execute("UPDATE image SET sharpness = 100")
    con.commit()
    assert "<b>Before the new photo</b>" in client.get("/home/memories").text
    app.state.site.settle()  # nothing was asked of it
    assert "<b>Before the new photo</b>" in client.get("/home/memories").text
    kept_a_while(con, hours=2)
    assert "<b>Before the new photo</b>" in client.get("/home/memories").text
    app.state.site.settle()
    assert "<b>5 years ago</b>" in client.get("/home/memories").text
    assert memories.kept(con, None, True)["cards"][0]["count"] == 6


def test_how_long_memories_are_kept(cfg, con):
    """Minutes and hours from when they were made; days and weeks by the calendar."""
    made = datetime(2026, 11, 17, 23, 30)
    assert not memories.due(made, made + timedelta(minutes=29), 30, "minutes")
    assert memories.due(made, made + timedelta(minutes=30), 30, "minutes")
    assert not memories.due(made, made + timedelta(hours=1, minutes=59), 2, "hours")
    assert memories.due(made, datetime(2026, 11, 18, 0, 5), 1, "days")  # the next day, however late they were made
    assert not memories.due(made, datetime(2026, 11, 18, 23, 59), 2, "days")
    assert not memories.due(made, datetime(2026, 11, 23, 12), 1, "weeks")
    assert memories.due(made, datetime(2026, 11, 24), 1, "weeks")
    client = TestClient(webapp.create_app(cfg), client=LAN)
    for body in ({"memories_keep": 0}, {"memories_keep": "x"}, {"memories_keep": 1000}, {"memories_unit": "years"}):
        assert client.post("/api/settings", json=body, headers=APP).status_code == 400, body
    r = client.post("/api/settings", json={"memories_keep": "3", "memories_unit": "hours"}, headers=APP)
    assert r.status_code == 200
    assert (settings.current(con, cfg).memories_keep, settings.current(con, cfg).memories_unit) == (3, "hours")
    page = client.get("/settings").text
    assert 'id="memories"' in page and '<option value="hours" selected>' in page


def test_each_person_has_their_own_memories(site, cfg, con):
    """Kept for each account, whatever its role. An admin who is someone in the tree gets their own family's first, as
    a member does, and their own tours (and those from before accounts), not everyone's. A member who sees fewer
    photos than when theirs were made (a share ended, a photo hidden) gets new ones at once. Each sees only their own,
    and theirs go with their account."""
    p, who, saved = site["people"], site["who"], site["tours"]
    sam_id, cora_id = who["Sam"]["id"], who["Cora"]["id"]
    sam, cora = signed_in(cfg, con, who["Sam"]), signed_in(cfg, con, who["Cora"])
    theirs = sam.get("/home/memories").text
    assert f'href="/tour/{saved["admins"]}"' in theirs and f'href="/tour/{saved["Cora"]}"' not in theirs
    assert home.memory_kin(access.admin(dict(who["Sam"])), con) == family.immediate(family.load(con), p["Sam"])
    assert home.kin_of(access.admin(dict(who["Sam"])), con) == []  # his Home's photos are as before
    assert f'href="/tour/{saved["Cora"]}"' in cora.get("/home/memories").text
    assert {r[0] for r in con.execute("SELECT account_id FROM memories_kept")} == {sam_id, cora_id}
    # fewer photos for her than when they were made: new ones straight away, nothing kept shown
    con.execute("UPDATE memories_kept SET photos = json_set(photos, '$[0]', 999999), cards = '[]'"
                " WHERE account_id = ?", (cora_id,))
    con.commit()
    assert f'href="/tour/{saved["Cora"]}"' in cora.get("/home/memories").text
    assert memories.kept(con, cora_id, True)["photos"][0] < 999999
    c = access.scope(db.connect(cfg, migrate_schema=False), access.compute(con, dict(who["Cora"])))
    try:
        assert [r[0] for r in c.execute("SELECT account_id FROM memories_kept")] == [cora_id]
    finally:
        c.close()
    accounts.remove(con, cora_id)
    con.commit()
    assert {r[0] for r in con.execute("SELECT account_id FROM memories_kept")} == {sam_id}


def test_someone_no_longer_shown_leaves_the_memories_at_once(site, cfg, con, monkeypatch):
    """An admin stops showing Bart to Cora: her kept memories and the tours suggested to her don't name him, though
    she sees as many photos as she did (she is in his herself). With a photo hidden, the tours count what is left."""
    p, who = site["people"], site["who"]
    day, shots = FIVE_AGO - timedelta(days=60), list(site["photos"].values())[:6]
    for n, i in enumerate(shots):
        con.execute("UPDATE image SET taken_at = ?, taken_at_source = 'exif', sharpness = 100 WHERE id = ?",
                    (f"{day}T1{n}:00:00", i))
        con.executemany("INSERT OR IGNORE INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-01-01')",
                        [(i, p["Cora"]), (i, p["Bart"])])
    con.commit()

    def suggest(c, *_):  # the real ones need a big library
        n = c.execute("SELECT count(*) FROM image").fetchone()[0]
        return [{"name": f"{who} through the years", "why": "", "count": n, "covers": [], "spec": spec, "body": {}}
                for who in ("Bart", "Al")
                for spec in [tours.clean({"title": who, "who": {"mode": "person", "person_ids": [p[who]]}})]]
    monkeypatch.setattr(tour_suggestions, "suggest", suggest)
    app = webapp.create_app(cfg)  # one site for both: what it keeps for her follows what he changes
    sam, cora = (TestClient(app, client=LAN) for _ in range(2))
    for c, name in ((sam, "Sam"), (cora, "Cora")):
        c.cookies.set(accounts.COOKIE, accounts.new_session(con, who[name]["id"], 30))
    shown = lambda: cora.get("/tours/suggested").text  # noqa: E731
    memory = lambda: cora.get("/home/memories").text  # noqa: E731
    assert "Bart through" in shown() and "Al through" in shown() and "With Cora, Bart" in memory()
    r = sam.post(f"/api/accounts/{who['Cora']['id']}/rules", json={"name": "Bart", "show": False}, headers=APP)
    assert r.status_code == 200
    assert "Al through" in shown() and "Bart" not in shown()
    assert "With Cora" in memory() and "Bart" not in memory()
    count = int(re.search(r"(\d+) photos", shown())[1])
    sam.post(f"/api/images/{shots[0]}/hidden", json={"hidden": True}, headers=APP)
    assert f"{count - 1} photos" in shown()


Usage = namedtuple("Usage", "total used free")


def test_storage(dated, cfg, con, monkeypatch):
    tb = 2**40
    monkeypatch.setattr(shutil, "disk_usage", lambda path: Usage(tb, tb // 2, tb // 2))  # room, wherever this runs
    disks = storage.disks(con, cfg)
    assert len(disks) == 1 and disks[0]["folders"] == ["lib"] and disks[0]["data"]  # one disk holds both
    on_disk = sum(p.stat().st_size for p in cfg.share_root.rglob("*") if p.is_file() and p.suffix != ".txt")
    files = con.execute("SELECT SUM(size) FROM file WHERE NOT missing").fetchone()[0]
    assert disks[0]["photos"] == files and 0 < files <= on_disk
    assert disks[0]["ours"] is None  # the worker hasn't measured the data folder yet
    measured = storage.measure_data(con, cfg)
    assert 0 < measured <= sum(p.stat().st_size for p in cfg.data_dir.rglob("*") if p.is_file())  # and the log grew
    assert storage.disks(con, cfg)[0]["ours"] == measured
    assert [storage.fmt_size(n) for n in (2048, 812 * 2**20, int(74.8 * 2**30), int(3.6 * 2**40), 250 * 2**30)] == [
        "2 KB", "812 MB", "74.8 GB", "3.6 TB", "250 GB"]
    client = TestClient(webapp.create_app(cfg), client=LAN)
    assert 'href="/status#storage"' in client.get("/home").text
    status = client.get("/status").text
    assert 'id="storage"' in status and "Photos and videos" in status and storage.fmt_size(measured) in status
    assert "running low" not in status
    # a photo moved to Removed is counted as removed until the Removed folder is emptied
    gone = con.execute("SELECT id, size FROM file WHERE path = ?", (rel("Dated", "earlier.jpg"),)).fetchone()
    assert cleanup.remove_files(con, cfg, [gone["id"]], "a test", keep_last_copy=False).moved == 1
    disk = storage.disks(con, cfg)[0]
    assert (disk["photos"], disk["removed"]) == (files - gone["size"], gone["size"])
    status = TestClient(webapp.create_app(cfg), client=LAN).get("/status").text
    assert "Removed files" in status and f'<a href="/cleanup/removed"' in status
    assert storage.fmt_size(gone["size"]) in client.get("/cleanup/removed").text
    cleanup.empty_removed(con, cfg)
    assert storage.disks(con, cfg)[0]["removed"] == 0
    files -= gone["size"]
    monkeypatch.setattr(shutil, "disk_usage", lambda path: Usage(tb, tb - 5 * 2**30, 5 * 2**30))
    low = storage.disks(con, cfg)[0]
    assert low["low"] and low["other"] == tb - 5 * 2**30 - files - measured
    client = TestClient(webapp.create_app(cfg), client=LAN)  # a new app: the storage is kept a minute
    assert "running low" in client.get("/status").text and 'class="storage-meter low"' in client.get("/home").text


def test_pointing_at_a_face_shows_its_whole_photo(dated, cfg, con):
    image_id = dated["yesterday.jpg"]
    face = con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding)
                          VALUES (?, 0.25, 0.1, 0.5, 0.6, 0.9, 25, x'00')""", (image_id,)).lastrowid
    frame = con.execute("""INSERT INTO face(image_id, frame, x1, y1, x2, y2, det_score, quality, embedding)
                           VALUES (?, 3, 0.1, 0.1, 0.2, 0.2, 0.9, 25, x'00')""", (image_id,)).lastrowid
    people.name_faces(con, [face], "Ann Miller")
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    s = sha(con, image_id)
    assert client.get(f"/api/faces/{face}/photo").json() == {
        "src": f"/p/{s}", "thumb": f"/t/{s}", "box": [0.25, 0.1, 0.5, 0.6], "width": 150, "height": 100}
    on_video = client.get(f"/api/faces/{frame}/photo").json()  # found on a video's frame: that frame
    assert on_video["src"] == f"/frame/{s}/3" and on_video["thumb"] is None
    assert client.get("/api/faces/99999/photo").status_code == 404
