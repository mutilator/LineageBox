"""A journey (journeys.py): an album read as a trip, its stops in the album's own order, the line between them on the
map, and putting an album in the order its photos were taken."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lineagebox import albums, journeys, places
from lineagebox.ingest import ingest
from lineagebox.scan import scan
from lineagebox.web import app as webapp
from tests.conftest import LAN, write_jpeg

APP = {"X-Requested-With": "lineagebox"}
STATIC = Path(webapp.__file__).parent / "static"
NODE = shutil.which("node")

# a trip there and back: Michigan, Colorado, Yellowstone, Mount Rushmore, the Mall of America, Michigan again
TRIP = [("home.jpg", 42.963, -85.668, "2012:07:01 09:00:00"),
        ("denver.jpg", 39.739, -104.990, "2012:07:03 12:00:00"),
        ("yellowstone.jpg", 44.662, -111.104, "2012:07:06 10:00:00"),
        ("rushmore.jpg", 43.879, -103.459, "2012:07:09 15:00:00"),
        ("mall.jpg", 44.854, -93.242, "2012:07:11 13:00:00"),
        ("back.jpg", 42.963, -85.668, "2012:07:12 18:00:00")]


@pytest.fixture
def trip(con, cfg, library):
    """The photos of the trip, in a folder with no place of its own, each put on the map by hand, and an album of
    them in the order they were traveled."""
    for n, (name, _lat, _lon, taken) in enumerate(TRIP):
        write_jpeg(library / "Vacation" / name, color=("red", "blue", "green")[n % 3], taken=taken)
    scan(con, cfg)
    ingest(con, cfg)
    ids = {}
    for name, lat, lon, _taken in TRIP:
        image_id = con.execute("SELECT image_id FROM file WHERE path LIKE ?", (f"%/{name}",)).fetchone()[0]
        places.place_photo(con, image_id, lat, lon)
        ids[name] = image_id
    album_id = albums.create(con, "Vacation 2012", None)
    albums.add(con, album_id, [ids[name] for name, *_ in TRIP])
    con.commit()
    return {"album": album_id, "ids": ids}


def test_the_album_order_is_the_journey(con, trip):
    found = journeys.of_album(con, trip["album"])
    stops = found["stops"]
    assert [s["n"] for s in stops] == [1, 2, 3, 4, 5, 6]
    assert stops[0]["name"].startswith("Grand Rapids") and stops[1]["name"].startswith("Denver")
    assert stops[3]["name"].endswith("United States") and "Rapid City" in stops[3]["name"]
    # coming home is a stop of its own, although it is the place it set out from
    assert stops[5]["name"] == stops[0]["name"] and stops[5]["km"] > 600
    assert found["unplaced"] == 0 and found["placed"] == len(TRIP)
    assert found["km"] > 4000 and found["days"] == 12  # July 1st to the 12th, both counted
    assert stops[0]["from"] == "2012-07-01" and stops[0]["to"] == "2012-07-01"


def test_photos_taken_near_one_another_are_one_stop(con, cfg, library, trip):
    """A second photo 12 km from the first is the same stop at 25 km, and a stop of its own at 5 km."""
    write_jpeg(library / "Vacation" / "nearby.jpg", color="pink", taken="2012:07:03 16:00:00")
    scan(con, cfg)
    ingest(con, cfg)
    near = con.execute("SELECT image_id FROM file WHERE path LIKE '%/nearby.jpg'").fetchone()[0]
    places.place_photo(con, near, 39.845, -104.990)  # about 12 km north of the first Denver photo
    albums.add(con, trip["album"], [near])
    albums.reorder(con, trip["album"], [trip["ids"]["home.jpg"], trip["ids"]["denver.jpg"], near,
                                        *(trip["ids"][name] for name, *_ in TRIP[2:])])
    con.commit()
    one = journeys.of_album(con, trip["album"], 25.0)
    assert len(one["stops"]) == 6 and one["stops"][1]["count"] == 2
    apart = journeys.of_album(con, trip["album"], 5.0)
    assert len(apart["stops"]) == 7 and apart["stops"][1]["count"] == 1
    # the pages only offer the distances they know; anything else is the usual one (None)
    assert journeys.nearness(5) == 5.0 and journeys.nearness(7) is None
    assert journeys.nearness(None) is None and journeys.nearness("100") == 100.0
    assert journeys.of_album(con, trip["album"])["near"] == journeys.NEAR_KM  # a trip far and wide: the usual 25 km


def test_photos_with_no_place_are_counted_not_dropped(con, cfg, library, trip):
    write_jpeg(library / "Vacation" / "somewhere.jpg", color="black", taken="2012:07:05 10:00:00")
    scan(con, cfg)
    ingest(con, cfg)
    lost = con.execute("SELECT image_id FROM file WHERE path LIKE '%/somewhere.jpg'").fetchone()[0]
    albums.add(con, trip["album"], [lost])
    con.commit()
    found = journeys.of_album(con, trip["album"])
    assert found["unplaced"] == 1 and len(found["stops"]) == 6
    assert sum(s["count"] for s in found["stops"]) == len(TRIP)


def test_an_album_in_one_place_draws_no_journey(con, trip):
    only_home = albums.create(con, "At home", None)
    albums.add(con, only_home, [trip["ids"]["home.jpg"], trip["ids"]["back.jpg"]])
    con.commit()
    assert len(journeys.of_album(con, only_home)["stops"]) == 1
    assert journeys.how_many(con, [only_home, trip["album"]]) == {only_home: 1, trip["album"]: 6}


def test_the_journey_page_draws_it(cfg, trip):
    home = TestClient(webapp.create_app(cfg), client=LAN)
    page = home.get(f"/album/{trip['album']}/journey")
    assert page.status_code == 200
    assert "Grand Rapids" in page.text and "Follow the journey" in page.text
    drawn = json.loads(page.text.split('id="journey">')[1].split("</script>")[0])
    assert [s["n"] for s in drawn["stops"]] == [1, 2, 3, 4, 5, 6]
    assert all(s["photos"] and s["photos"][0]["sha"] for s in drawn["stops"])
    # the distance the page offers changes what counts as one stop, and anything else is the usual one
    assert "100 km" in page.text
    assert len(json.loads(home.get(f"/album/{trip['album']}/journey?near=5").text
                          .split('id="journey">')[1].split("</script>")[0])["stops"]) == 6
    assert "Grand Rapids" in home.get(f"/album/{trip['album']}/journey?near=zz").text  # junk: the usual distance
    # the album and the list of albums say it is there
    assert "See the journey" in home.get(f"/album/{trip['album']}").text
    assert "a journey of 6 stops" in home.get("/albums").text


def test_an_album_with_no_places_says_what_it_takes(con, cfg, library):
    write_jpeg(library / "Day out" / "one.jpg", taken="2012:07:01 09:00:00")
    write_jpeg(library / "Day out" / "two.jpg", color="blue", taken="2012:07:01 10:00:00")
    scan(con, cfg)
    ingest(con, cfg)
    album_id = albums.create(con, "A day out", None)
    albums.add(con, album_id, [r[0] for r in con.execute("SELECT id FROM image")])
    con.commit()
    home = TestClient(webapp.create_app(cfg), client=LAN)
    page = home.get(f"/album/{album_id}/journey")
    assert "doesn't draw a journey yet" in page.text and "Put it on the map" in page.text
    album = home.get(f"/album/{album_id}").text  # the button comes only once it draws one
    assert f'<a class="button" href="/album/{album_id}/journey">' not in album
    assert "draw <b>its journey</b>" in album


def test_a_trip_around_one_area_draws_its_journey(con, cfg, trip):
    """A week in two villages 12 km apart, too small for the town list and put on the map by their names: one stop at
    the usual 25 km, so the journey is read at 5 km, its stops called by those names, not the nearest bigger town."""
    stay, day_out = (42.7006, -74.9243, "Cooperstown, New York"), (42.5906, -74.9449, "Milford, New York")
    order = [(n, stay) for n in ("home.jpg", "denver.jpg")] + [("yellowstone.jpg", day_out)] + [
        ("rushmore.jpg", stay), ("mall.jpg", (42.7040, -74.9220, "")), ("back.jpg", day_out)]  # a click near the stay
    for name, (lat, lon, called) in order:
        places.place_photo(con, trip["ids"][name], lat, lon, name=called)
    week = albums.create(con, "A week in the hills", None)
    albums.add(con, week, [trip["ids"][name] for name, _ in order])
    con.commit()
    assert len(journeys.of_album(con, week, 25.0)["stops"]) == 1
    found = journeys.of_album(con, week)
    assert found["near"] == 5.0
    assert [(s["name"], s["count"]) for s in found["stops"]] == [
        ("Cooperstown, New York", 2), ("Milford, New York", 1), ("Cooperstown, New York", 2), ("Milford, New York", 1)]
    assert journeys.how_many(con, [week]) == {week: 4}
    assert {j["album_id"] for j in journeys.on_map(con)} >= {week, trip["album"]}
    home = TestClient(webapp.create_app(cfg), client=LAN)
    assert "See the journey" in home.get(f"/album/{week}").text
    page = home.get(f"/album/{week}/journey").text
    assert f'<a class="chip on" href="/album/{week}/journey?near=5"' in page  # the distance it was read at
    assert "Cooperstown, New York" in page and "Oneonta" not in page
    # the album's places and dates say the names too
    assert "📍 Cooperstown, New York" in home.get(f"/album/{week}?facts=1").text
    # one place alone still draws none, at any distance
    alone = albums.create(con, "At the lake", None)
    albums.add(con, alone, [trip["ids"]["home.jpg"], trip["ids"]["denver.jpg"]])
    con.commit()
    assert journeys.of_album(con, alone)["near"] == journeys.NEAR_KM and journeys.how_many(con, [alone]) == {alone: 1}


def test_put_in_date_order_and_undo_it(con, cfg, trip):
    """An album ticked together comes in any order; this puts it in the order the trip was traveled."""
    backwards = [trip["ids"][name] for name, *_ in reversed(TRIP)]
    albums.reorder(con, trip["album"], backwards)
    con.commit()
    home = TestClient(webapp.create_app(cfg), client=LAN)
    assert len(journeys.of_album(con, trip["album"])["stops"]) == 6  # backwards is a journey too, the other way
    r = home.post(f"/api/albums/{trip['album']}/by-date", headers=APP)
    assert r.status_code == 200, r.text
    assert albums.photo_ids(con, trip["album"]) == [trip["ids"][name] for name, *_ in TRIP]
    assert home.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert albums.photo_ids(con, trip["album"]) == backwards


def test_the_map_draws_the_journeys_too(con, cfg, trip):
    """The Map page has a Journeys tick of its own: /api/map carries them, and a year leaves out the others."""
    home = TestClient(webapp.create_app(cfg), client=LAN)
    every = home.get("/api/map").json()
    assert len(every["journeys"]) == 1
    drawn = every["journeys"][0]
    assert drawn["album_id"] == trip["album"] and drawn["name"] == "Vacation 2012"
    assert [s["n"] for s in drawn["stops"]] == [1, 2, 3, 4, 5, 6] and drawn["years"] == [2012]
    assert drawn["km"] > 4000 and drawn["days"] == 12
    assert all(s["name"] and s["count"] for s in drawn["stops"])
    assert home.get("/api/map?year=2012").json()["journeys"] == [drawn]
    assert home.get("/api/map?year=2013").json()["journeys"] == []
    # a span of years takes in a journey with a photo from any of them
    assert home.get("/api/map?from=2010&to=2012").json()["journeys"] == [drawn]
    assert home.get("/api/map?from=2012").json()["journeys"] == [drawn]
    assert home.get("/api/map?from=2013&to=2020").json()["journeys"] == []
    assert home.get("/api/map?to=2011").json()["journeys"] == []
    # an album whose photos are all in one place draws no journey, so the map has nothing for it
    one = albums.create(con, "At home", None)
    albums.add(con, one, [trip["ids"]["home.jpg"]])
    con.commit()
    assert len(journeys.on_map(con)) == 1


@pytest.mark.skipif(not NODE, reason="node isn't installed")
def test_a_way_over_the_pacific_goes_the_short_way_round():
    """app.js's wayRound, run in node, which both maps draw from: past 180 rather than back over Africa."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    body = re.search(r"function wayRound\(stops\) \{.*?\n\}", js, re.S).group(0)

    def drawn(*lons):
        stops = json.dumps([{"lat": 10, "lon": lon} for lon in lons])
        out = subprocess.run([NODE, "-e", body + "\nprocess.stdout.write(JSON.stringify(wayRound(JSON.parse("
                              "process.argv[1])).map((p) => p[1])))", stops], capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, out.stderr
        return json.loads(out.stdout)
    assert drawn(151, -118, 151) == [151, 242, 151]  # Sydney, Los Angeles and home
    assert drawn(-118, 140, 100, 2, -80) == [-118, -220, -260, -358, -440]  # on around the world, going west
    assert drawn(-85, 2, -105) == [-85, 2, -105]  # nothing to go round
    for script in ("map.js", "journey.js"):
        assert "wayRound(" in (STATIC / script).read_text(encoding="utf-8")


def test_a_journey_shows_for_each_year_of_a_stop(con, cfg, library):
    """The lake house, from home, summer after summer: one stop, shown for every year with a photo there."""
    for name, year, color in (("a.jpg", 2001, "red"), ("b.jpg", 2010, "blue"), ("c.jpg", 2020, "green")):
        write_jpeg(library / "Lake" / name, taken=f"{year}:07:01 09:00:00", color=color)
    scan(con, cfg)
    ingest(con, cfg)
    ids = [con.execute("SELECT image_id FROM file WHERE path LIKE ?", (f"%/Lake/{n}.jpg",)).fetchone()[0] for n in "abc"]
    for image_id in ids:
        places.place_photo(con, image_id, 44.26, -88.41)
    album = albums.create(con, "The lake house", None)
    albums.add(con, album, ids)
    albums.set_end(con, album, "start", *HOME, "Home")
    con.commit()
    home = TestClient(webapp.create_app(cfg), client=LAN)
    shown = {y: len(home.get(f"/api/map?year={y}").json()["journeys"]) for y in (2001, 2005, 2010, 2020)}
    assert shown == {2001: 1, 2005: 0, 2010: 1, 2020: 1}
    assert len(home.get("/api/map?from=2005&to=2015").json()["journeys"]) == 1


HOME = (42.963, -85.668)  # where the trip set out from, and came back to


def test_a_journey_starts_and_ends_where_its_maker_says(con, trip):
    """A trip with no photos of home: the start and the end are stops of their own, at the spot and by the name its
    maker gave them, with no photos and no dates."""
    away = albums.create(con, "Out west", None)
    albums.add(con, away, [trip["ids"]["denver.jpg"], trip["ids"]["yellowstone.jpg"]])
    con.commit()
    assert len(journeys.of_album(con, away)["stops"]) == 2  # Denver, then Yellowstone
    albums.set_end(con, away, "start", *HOME, "  Home ")
    albums.set_end(con, away, "end", *HOME, "Home")
    con.commit()
    found = journeys.of_album(con, away)
    stops = found["stops"]
    assert [s["n"] for s in stops] == [1, 2, 3, 4]
    assert stops[0]["name"] == "Home" and stops[0]["start"] and not stops[0]["end"]
    assert stops[0]["count"] == 0 and stops[0]["photos"] == [] and stops[0]["from"] is None
    assert stops[0]["town"].startswith("Grand Rapids") and (stops[0]["lat"], stops[0]["lon"]) == HOME
    assert stops[1]["name"].startswith("Denver") and stops[1]["km"] > 1500 and not stops[1]["start"]
    assert stops[3]["name"] == "Home" and stops[3]["end"] and stops[3]["km"] > 1500
    # the way there and back counts; the days are the photos' (July 3rd to the 6th)
    assert found["placed"] == 2 and found["km"] > 4000 and found["days"] == 4
    assert journeys.how_many(con, [away]) == {away: 4}
    drawn = next(j for j in journeys.on_map(con) if j["album_id"] == away)
    assert [s["name"] for s in drawn["stops"]][::3] == ["Home", "Home"] and drawn["years"] == [2012]
    # taken away: it starts at its photos again
    albums.set_end(con, away, "start")
    con.commit()
    assert journeys.of_album(con, away)["stops"][0]["name"].startswith("Denver")


def test_photos_near_an_end_join_it(con, trip):
    """The photos taken at home before leaving, and on getting back, belong to Home: the stop is where its maker put
    it, by the name they gave it, with those photos."""
    albums.set_end(con, trip["album"], "start", 42.97, -85.67, "Home")
    albums.set_end(con, trip["album"], "end", 42.97, -85.67, "")
    con.commit()
    stops = journeys.of_album(con, trip["album"])["stops"]
    assert len(stops) == 6
    assert stops[0]["name"] == "Home" and stops[0]["start"] and stops[0]["count"] == 1
    assert stops[0]["photos"][0]["id"] == trip["ids"]["home.jpg"] and stops[0]["lat"] == 42.97
    assert stops[0]["from"] == "2012-07-01"
    # with no name, the end goes by its town
    assert stops[5]["end"] and stops[5]["count"] == 1 and stops[5]["name"].startswith("Grand Rapids")
    assert stops[5]["town"] is None


def test_one_place_and_home_is_a_journey(con, trip):
    """A week in one place draws no journey by itself; from home and back, it does. Ends with no photos at all draw
    one too: a move from one house to the next."""
    lake = albums.create(con, "A week at the lake", None)
    albums.add(con, lake, [trip["ids"]["yellowstone.jpg"]])
    con.commit()
    assert journeys.how_many(con, [lake]) == {lake: 1}
    albums.set_end(con, lake, "start", *HOME, "Home")
    con.commit()
    assert [s["name"] for s in journeys.of_album(con, lake)["stops"]][0] == "Home"
    assert journeys.how_many(con, [lake]) == {lake: 2}
    albums.set_end(con, lake, "end", *HOME, "Home")
    con.commit()
    assert journeys.how_many(con, [lake]) == {lake: 3}
    # no photos: the start and the end in one place are one stop, both
    move = albums.create(con, "The move", None)
    albums.set_end(con, move, "start", *HOME, "Home")
    albums.set_end(con, move, "end", *HOME, "Home")
    con.commit()
    (stop,) = journeys.of_album(con, move)["stops"]
    assert stop["start"] and stop["end"] and stop["name"] == "Home"
    albums.set_end(con, move, "end", 39.739, -104.990, "The new house")
    con.commit()
    assert [s["name"] for s in journeys.of_album(con, move)["stops"]] == ["Home", "The new house"]


def test_saying_where_it_started_on_the_map(con, cfg, trip):
    lake = albums.create(con, "At the lake", None)
    albums.add(con, lake, [trip["ids"]["yellowstone.jpg"]])
    con.commit()
    home = TestClient(webapp.create_app(cfg), client=LAN)
    page = home.get(f"/album/{lake}/journey").text
    assert "Starts at its first photos" in page and f'href="/map?place=start:{lake}"' in page
    assert f'href="/map?place=end:{lake}"' in page and "A trip from home and back?" in page
    assert f'href="/map?place=start:{lake}"' in home.get(f"/album/{lake}").text
    # the map knows what it is placing, and where to go back to
    target = home.get(f"/api/places/target?kind=start&id={lake}").json()
    assert target["title"] == "At the lake" and target["back"] == f"/album/{lake}/journey"
    assert target["lat"] is None and target["other"] is None and target["used"] == []
    assert home.get("/api/places/target?kind=start&id=999").status_code == 404
    r = home.post(f"/api/albums/{lake}/journey", json={"side": "start", "lat": HOME[0], "lon": HOME[1],
                                                       "name": "Home", "both": True}, headers=APP)
    assert r.status_code == 200, r.text
    assert r.json()["go"] == f"/album/{lake}/journey" and r.json()["message"] == (
        "Saved where the journey started and ended.")
    a = albums.get(con, lake)
    assert (a["start_lat"], a["start_lon"], a["start_name"]) == (*HOME, "Home") and a["end_name"] == "Home"
    page = home.get(f"/album/{lake}/journey").text
    assert "Starts at <b>Home</b>" in page and "Ends at <b>Home</b>" in page and "Where it started" in page
    drawn = json.loads(page.split('id="journey">')[1].split("</script>")[0])
    assert [s["name"] for s in drawn["stops"]][::2] == ["Home", "Home"] and len(drawn["stops"]) == 3
    assert "a journey of 3 stops" in home.get("/albums").text
    assert f'<a class="button" href="/album/{lake}/journey">' in home.get(f"/album/{lake}").text
    target = home.get(f"/api/places/target?kind=end&id={lake}").json()
    assert target["name"] == "Home" and target["lat"] == HOME[0] and target["other"]["name"] == "Home"
    # Undo puts it back as it was
    assert home.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200
    a = albums.get(con, lake)
    assert a["start_lat"] is None and a["end_lat"] is None
    # the end alone, then taken away again
    home.post(f"/api/albums/{lake}/journey", json={"side": "start", "lat": HOME[0], "lon": HOME[1], "both": True},
              headers=APP)
    r = home.post(f"/api/albums/{lake}/journey", json={"side": "end", "clear": True}, headers=APP)
    assert r.json()["message"] == "The journey ends at its last photos again."
    a = albums.get(con, lake)
    assert a["end_lat"] is None and a["start_lat"] == HOME[0] and a["start_name"] == ""
    # somewhere, and somewhere on the map, are needed
    for body in ({"side": "start"}, {"side": "start", "lat": 95, "lon": 1}, {"side": "end", "lat": 1},
                 {"side": "middle", "lat": 1, "lon": 1}):
        assert home.post(f"/api/albums/{lake}/journey", json=body, headers=APP).status_code == 400, body


def test_the_homes_of_other_years_are_offered_nearest_first(con, cfg, library, trip):
    """Home moves: the places other journeys started or ended at are offered for a new one, those of the years
    nearest its photos first."""
    for name, taken in (("1998.jpg", "1998:06:01 10:00:00"), ("1999.jpg", "1999:08:01 10:00:00")):
        write_jpeg(library / "Old" / name, color="gray", taken=taken)
    scan(con, cfg)
    ingest(con, cfg)
    old = {n: con.execute("SELECT image_id FROM file WHERE path LIKE ?", (f"%/{n}",)).fetchone()[0]
           for n in ("1998.jpg", "1999.jpg")}
    then = albums.create(con, "Summer 1998", None)
    albums.add(con, then, [old["1998.jpg"]])
    albums.set_end(con, then, "start", 39.739, -104.990, "Home")  # the house before the move
    albums.set_end(con, then, "end", 39.739, -104.990, "Home")
    albums.set_end(con, trip["album"], "start", *HOME, "Home")
    albums.set_end(con, trip["album"], "end", 44.854, -93.242, "Aunt Ruth's")
    later = albums.create(con, "Summer 2013", None)
    albums.add(con, later, [trip["ids"]["rushmore.jpg"]])
    earlier = albums.create(con, "Summer 1999", None)
    albums.add(con, earlier, [old["1999.jpg"]])
    con.commit()
    used = journeys.used(con, albums.get(con, later))
    assert [(u["name"], u["years"]) for u in used] == [("Home", "2012"), ("Aunt Ruth's", "2012"), ("Home", "1998")]
    assert used[0]["lat"] == HOME[0] and used[0]["town"].startswith("Grand Rapids")
    assert [u["years"] for u in journeys.used(con, albums.get(con, earlier))] == ["1998", "2012", "2012"]
    home = TestClient(webapp.create_app(cfg), client=LAN)
    assert home.get(f"/api/places/target?kind=start&id={earlier}").json()["used"][0]["lat"] == 39.739
