"""Places without going online (D8): GPS photos named after the nearest town from the list that comes with LineageBox,
photos and folders put on the map by hand (tracked, undoable, members for the photos they see), and which place wins."""
import subprocess
import sys

import httpx
import pytest
from fastapi.testclient import TestClient

from lineagebox import accounts, albums, catalog, demo, places, settings, sidecars, towns
from lineagebox.ingest import ingest
from lineagebox.scan import scan
from lineagebox.web import app as webapp
from tests import family_fixture as fx
from tests.conftest import LAN, rel, write_jpeg

APP = {"X-Requested-With": "lineagebox"}
SPRINGFIELD = {1: "N", 2: (39.0, 48.0, 7.0), 3: "W", 4: (89.0, 38.0, 38.0)}  # Springfield, Illinois


def test_town_names_without_going_online():
    assert towns.label(39.80, -89.64) == "Springfield, Illinois, United States"
    assert towns.label(39.80, -89.40).startswith("near Springfield, Illinois")  # about 20 km away
    assert towns.label(0, 0) is None and towns.label(None, 5) is None  # no fix, or no position
    assert towns.label(-33.87, 151.21).endswith("New South Wales, Australia")  # across the date line's side too
    found = towns.search("springfield")
    assert found and all(t["name"].startswith("Springfield") for t in found)
    assert towns.search("") == []


@pytest.fixture
def placed(con, cfg, library):
    write_jpeg(library / "Trip" / "gps.jpg", gps=SPRINGFIELD, taken="2015:06:01 10:00:00")
    write_jpeg(library / "Trip" / "Day 2" / "none.jpg", color="blue", taken="2015:06:02 10:00:00")
    write_jpeg(library / "Trip" / "own.jpg", color="green", taken="2015:06:03 10:00:00")
    scan(con, cfg)
    ingest(con, cfg)
    ids = {n: con.execute("SELECT image_id FROM file WHERE path LIKE ?", (f"%/{n}",)).fetchone()[0]
           for n in ("gps.jpg", "none.jpg", "own.jpg")}
    ids["trip"] = con.execute("SELECT id FROM folder WHERE path = ?", (rel("Trip"),)).fetchone()[0]
    return ids


def test_a_photo_put_on_the_map_by_hand_and_undone(con, cfg, placed):
    home = TestClient(webapp.create_app(cfg), client=LAN)
    photo = placed["own.jpg"]
    assert "Put it on the map" in home.get(f"/image/{photo}").text
    r = home.post(f"/api/images/{photo}/place", json={"lat": 48.8566, "lon": 2.3522}, headers=APP)
    assert r.status_code == 200, r.text
    assert r.json()["label"].startswith("Paris") and r.json()["undo"]
    assert tuple(con.execute("SELECT lat, lon FROM image_place WHERE image_id = ?", (photo,)).fetchone()) == (
        48.8566, 2.3522)
    page = home.get(f"/image/{photo}").text
    assert "placed by hand" in page and "Move it on the map" in page
    shown = {p["kind"]: p for p in home.get("/api/map").json()["places"]}
    assert shown["placed"]["photos"][0]["id"] == photo and shown["placed"]["name"].startswith("Paris")
    assert home.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert con.execute("SELECT 1 FROM image_place WHERE image_id = ?", (photo,)).fetchone() is None
    assert home.post(f"/api/images/{photo}/place", json={"lat": 91, "lon": 0}, headers=APP).status_code == 400
    # a pin dropped on a copy of the world beside it, past 180 degrees, is sent as the place in the world itself
    assert home.post(f"/api/images/{photo}/place", json={"lat": -33.87, "lon": -208.8}, headers=APP).status_code == 400
    script = home.get("/static/map.js").text
    assert "const ll = pin.getLatLng().wrap();" in script
    # and it goes with the map, which jumps back to the world itself when it is dragged past its edge
    assert 'map.on("move", () => {' in script and "pin.setLatLng([at.lat, at.lng + 360 * worlds])" in script


COOPERSTOWN = (42.7006, -74.9243)  # a village of 1,800: not in the town list, and 30 km from Oneonta, which is


def test_a_place_found_by_name_keeps_its_name(con, cfg, placed):
    """A village too small for the town list, found by its name, is what its photos are called, not the nearest
    bigger town; a spot clicked next to it is called by it too, and a spot clicked elsewhere by its town."""
    home = TestClient(webapp.create_app(cfg), client=LAN)
    own, none, gps = placed["own.jpg"], placed["none.jpg"], placed["gps.jpg"]
    assert towns.label(*COOPERSTOWN).startswith("near Oneonta")  # what it was called before
    r = home.post(f"/api/images/{own}/place", headers=APP,
                  json={"lat": COOPERSTOWN[0], "lon": COOPERSTOWN[1], "name": "  Cooperstown,\t New York "})
    assert r.status_code == 200, r.text
    assert r.json()["label"] == "Cooperstown, New York"
    name_of = lambda i: con.execute("SELECT name FROM image_place WHERE image_id = ?", (i,)).fetchone()[0]  # noqa: E731
    assert name_of(own) == "Cooperstown, New York"
    assert "Cooperstown, New York" in home.get(f"/image/{own}").text
    target = home.get("/api/places/target", params={"kind": "image", "id": own}).json()
    assert target["called"] == "Cooperstown, New York" and target["label"] == "Cooperstown, New York"
    # clicked 400 m away: called by the place someone named, which is nearer than any town of the list
    r = home.post(f"/api/images/{none}/place", json={"lat": 42.7040, "lon": -74.9220}, headers=APP)
    assert r.json()["label"] == "Cooperstown, New York"
    assert name_of(none) == ""
    shown = {p["name"] for p in home.get("/api/map").json()["places"]}
    assert "Cooperstown, New York" in shown and any(n.startswith("Springfield") for n in shown)  # its GPS: as before
    # several photos at once, by name, and the message says it
    r = home.post("/api/selection/place", headers=APP,
                  json={"image_ids": [own, gps], "lat": 42.5906, "lon": -74.9449, "name": "Milford, New York"})
    assert r.json()["message"] == "Saved 2 photos at Milford, New York."
    assert home.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert name_of(own) == "Cooperstown, New York"
    assert con.execute("SELECT 1 FROM image_place WHERE image_id = ?", (gps,)).fetchone() is None
    # moved by a click, it is a spot of its own: its town names it
    home.post(f"/api/images/{own}/place", json={"lat": 39.80, "lon": -89.64}, headers=APP)
    assert places.photo_place(con, own, catalog.image(con, own))["label"].startswith("Springfield, Illinois")
    too_long = "x" * (places.NAME_MOST * 2 + 1)
    assert home.post(f"/api/images/{own}/place", json={"lat": 1, "lon": 1, "name": too_long},
                     headers=APP).status_code == 400


def test_a_town_nearer_than_a_named_place_names_the_spot(con, placed):
    oneonta = (42.453, -75.064)
    places.place_photo(con, placed["own.jpg"], oneonta[0] + 0.012, oneonta[1], name="Neahwa Park")  # 1.3 km north
    hand = places.HandPlaces(con)
    assert hand.label(oneonta[0] + 0.015, oneonta[1]) == "Neahwa Park"  # nearer the park than the town's center
    assert hand.label(*oneonta).startswith("Oneonta, New York")  # at the town's center: the town
    assert hand.label(oneonta[0] + 0.012, oneonta[1] + 0.05).startswith("Oneonta")  # 4 km off: too far to be in it


def test_a_copy_of_a_photo_put_on_the_map_shows_there(con, cfg, library):
    """The copy a phone sent on, put on the map from its own page: its group of near-duplicates counts once, there,
    though another of them stands for it."""
    write_jpeg(library / "Trip" / "best.jpg", taken="2015:06:01 10:00:00")
    write_jpeg(library / "Phone" / "sent.jpg", color="blue", taken="2015:06:01 10:00:00")
    write_jpeg(library / "Phone" / "gps.jpg", color="green", gps=SPRINGFIELD, taken="2015:06:01 10:00:00")
    scan(con, cfg)
    ingest(con, cfg)
    best, sent, gps = (con.execute("SELECT image_id FROM file WHERE path LIKE ?", (f"%/{n}.jpg",)).fetchone()[0]
                       for n in ("best", "sent", "gps"))
    con.execute("UPDATE image SET dup_group_id = ? WHERE id IN (?, ?, ?)", (best, best, sent, gps))
    con.commit()
    home = TestClient(webapp.create_app(cfg), client=LAN)

    def shown():
        d = home.get("/api/map?year=2015").json()
        return [(p["kind"], p["count"], p["photos"][0]["id"]) for p in d["places"]], d["unplaced"]
    assert shown() == ([("gps", 1, gps)], 0)  # only one of them has GPS
    assert home.post(f"/api/images/{sent}/place", json={"lat": 48.8566, "lon": 2.3522}, headers=APP).status_code == 200
    assert shown() == ([("placed", 1, sent)], 0)  # a person's word wins
    assert home.post(f"/api/images/{best}/place", json={"lat": 34.05, "lon": -118.24}, headers=APP).status_code == 200
    assert shown() == ([("placed", 1, best)], 0)


def test_what_a_place_openstreetmap_found_is_called():
    def called(name, kind, **parts):
        return places._called({"name": name, "addresstype": kind, "address": parts})
    us = {"state": "Tennessee", "country": "United States"}
    assert called("Cooperstown", "village", village="Cooperstown", state="New York") == "Cooperstown, New York"
    assert called("", "place", house_number="12", road="Elm Street", city="Springfield", **us) == (
        "Springfield, Tennessee")
    assert called("Elm Street", "road", road="Elm Street", town="Maryville", **us) == "Maryville, Tennessee"
    assert called("Riverside Park", "leisure", town="Maryville", **us) == "Riverside Park, Maryville"
    assert called("Smoky Lake", "natural", **us) == "Smoky Lake, Tennessee"
    assert called("Tennessee", "state", **us) == "Tennessee, United States"
    assert places._called({"name": "Somewhere"}) == "Somewhere"  # no address in parts: its name alone
    assert places._called({"display_name": "1, Road"}) == ""  # nothing to call it by: its town will


def test_which_place_wins(con, cfg, placed):
    gps, none, own = (placed[n] for n in ("gps.jpg", "none.jpg", "own.jpg"))
    where = lambda i: places.photo_place(con, i, catalog.image(con, i))  # noqa: E731
    assert where(gps)["how"] == "gps" and where(gps)["label"] == "Springfield, Illinois, United States"
    assert where(none) is None
    places.place_folder(con, placed["trip"], 41.88, -87.63)  # Chicago: for its photos and its folders' photos
    places.place_photo(con, own, 40.71, -74.0)
    places.place_photo(con, gps, 34.05, -118.24)  # a phone's GPS can be wrong: a person's word wins
    con.commit()
    assert where(none)["how"] == "folder" and where(none)["label"].startswith("Chicago")
    assert where(own)["how"] == "photo" and where(gps)["how"] == "photo"
    assert sidecars.metadata(con, none).gps == (41.88, -87.63)  # confirmed GPS goes into the sidecar
    data = places.map_data(con)
    folder = next(p for p in data["places"] if p["kind"] == "placed" and p["folder"] == placed["trip"])
    assert [ph["id"] for ph in folder["photos"]] == [none]  # the others have places of their own


def test_an_admin_places_a_folder_from_the_map(con, cfg, placed):
    home = TestClient(webapp.create_app(cfg), client=LAN)
    assert "/map?place=folder:" in home.get(f"/folder/{placed['trip']}").text
    target = home.get("/api/places/target", params={"kind": "folder", "id": placed["trip"]}).json()
    assert target["by_hand"] is False and target["back"] == f"/folder/{placed['trip']}"
    r = home.post(f"/api/folders/{placed['trip']}/place", json={"lat": 41.88, "lon": -87.63}, headers=APP)
    assert r.status_code == 200 and r.json()["undo"]
    assert home.get("/api/places/target", params={"kind": "folder", "id": placed["trip"]}).json()["by_hand"]
    assert home.post(f"/api/folders/{placed['trip']}/place", json={"clear": True}, headers=APP).status_code == 200
    assert con.execute("SELECT 1 FROM folder_place").fetchone() is None
    assert home.get("/api/towns", params={"q": "chicago"}).json()["towns"][0]["name"].startswith("Chicago")


def test_members_place_the_photos_they_see_only(con, cfg, library):
    fam = fx.build(con, cfg, library)
    fx.account(con, fam["people"]["Sam"], "sam@example.com", "admin")
    cora = fx.account(con, fam["people"]["Cora"], "cora@example.com")
    settings.save(con, cfg, {"accounts_enabled": True})
    member = TestClient(webapp.create_app(cfg), client=LAN, follow_redirects=False)
    member.cookies.set(accounts.COOKIE, accounts.new_session(con, cora["id"], 30))
    mine, secret = fam["photos"]["cora_bart.jpg"], fam["photos"]["zed.jpg"]
    r = member.post(f"/api/images/{mine}/place", json={"lat": 45.5, "lon": -122.6}, headers=APP)
    assert r.status_code == 200, r.text
    change = con.execute("SELECT account_id, kind FROM change_log ORDER BY id DESC LIMIT 1").fetchone()
    assert tuple(change) == (cora["id"], "places")  # an admin can undo it on Recent changes
    assert member.post(f"/api/images/{secret}/place", json={"lat": 1, "lon": 1}, headers=APP).status_code == 404
    assert member.get("/api/places/target", params={"kind": "image", "id": secret}).status_code == 404
    folder = con.execute("SELECT id FROM folder WHERE path LIKE '%Picnic'").fetchone()[0]
    assert member.get("/api/places/target", params={"kind": "folder", "id": folder}).status_code == 404
    assert member.post(f"/api/folders/{folder}/place", json={"lat": 1, "lon": 1}, headers=APP).status_code in (
        403, 404)
    assert con.execute("SELECT count(*) FROM image_place").fetchone()[0] == 1
    # looking place names up is off: an admin's to turn on, in Settings, which a member can't open
    page = member.get("/map").text
    assert "once an admin turns on finding" in page and "/settings" not in page


def test_a_nearer_folder_named_for_a_place_wins_over_one_placed_by_hand_above_it(con, cfg, library):
    """Trip is put on the map by hand, and Trip/Paris is a place its name gives: Paris's photos are in Paris on every
    page, and so their sidecars (and files, when written) say no place, as a place from a name stays in the catalog,
    rather than the Trip folder's spot far away."""
    write_jpeg(library / "Trip" / "Paris" / "tower.jpg", taken="2015:06:01 10:00:00")
    write_jpeg(library / "Trip" / "start.jpg", color="blue", taken="2015:06:01 08:00:00")
    scan(con, cfg)
    ingest(con, cfg)
    tower, start = (con.execute("SELECT image_id FROM file WHERE path LIKE ?", (f"%/{n}",)).fetchone()[0]
                    for n in ("tower.jpg", "start.jpg"))
    trip, paris = (con.execute("SELECT id FROM folder WHERE path = ?", (rel(*p),)).fetchone()[0]
                   for p in (("Trip",), ("Trip", "Paris")))
    con.execute("UPDATE folder SET place = 'Paris, France' WHERE id = ?", (paris,))
    con.execute("""INSERT INTO place(name, lat, lon, found_as, source, looked_up)
                   VALUES ('Paris, France', 48.8566, 2.3522, 'Paris', 'osm', '2026-01-01')""")
    places.place_folder(con, trip, 41.88, -87.63)
    con.commit()
    assert places.photo_place(con, tower, catalog.image(con, tower))["how"] == "name"
    assert sidecars.metadata(con, tower) is None  # nothing given by hand: no sidecar
    assert sidecars.metadata(con, start).gps == (41.88, -87.63)  # Trip's own photo: the folder's spot
    assert places.HandPlaces(con).of(tower) is None


def test_a_town_list_cut_short_names_no_places_and_breaks_no_page(tmp_path, monkeypatch):
    """A copy of LineageBox whose town list is missing or was cut short in copying: photos just aren't named after a
    town (the photo page and the map still show), and the list isn't read again for every photo."""
    cut = tmp_path / "towns.tsv.gz"
    cut.write_bytes(towns.DATA.read_bytes()[:5000])
    monkeypatch.setattr(towns, "DATA", cut)
    monkeypatch.setattr(towns, "_loaded", None)
    monkeypatch.setattr(towns, "_missing", False)
    assert towns.label(39.80, -89.64) is None and towns.search("springfield") == []
    cut.unlink()
    assert towns.label(39.80, -89.64) is None  # not read again


def test_a_photos_place_by_hand_taken_away_and_a_place_that_isnt_one(con, cfg, placed):
    home = TestClient(webapp.create_app(cfg), client=LAN)
    gps = placed["gps.jpg"]
    assert home.post(f"/api/images/{gps}/place", json={"lat": 34.05, "lon": -118.24}, headers=APP).status_code == 200
    r = home.post(f"/api/images/{gps}/place", json={"clear": True}, headers=APP)
    assert r.status_code == 200 and r.json()["label"] == "Springfield, Illinois, United States"  # its GPS again
    assert con.execute("SELECT 1 FROM image_place").fetchone() is None
    for body in ({}, {"lat": None, "lon": 3}, {"lat": "north", "lon": 3}):
        assert home.post(f"/api/images/{gps}/place", json=body, headers=APP).status_code in (400, 422)
    assert home.post("/api/images/999999/place", json={"lat": 1, "lon": 1}, headers=APP).status_code == 404
    assert home.post("/api/images/999999/write-file", headers=APP).status_code == 404


def test_many_photos_put_on_the_map_at_once(con, cfg, placed):
    """The ticked photos of any list, or an album's, are placed together, and one Undo takes the lot back."""
    home = TestClient(webapp.create_app(cfg), client=LAN)
    ids = [placed[n] for n in ("gps.jpg", "none.jpg", "own.jpg")]
    r = home.post("/api/selection/place", json={"image_ids": ids, "lat": 48.8566, "lon": 2.3522}, headers=APP)
    assert r.status_code == 200, r.text
    assert "3 photos" in r.json()["message"] and r.json()["label"].startswith("Paris")
    assert con.execute("SELECT count(*) FROM image_place").fetchone()[0] == 3
    # a place given this way wins over a photo's own GPS, as one given on its page does
    assert places.photo_place(con, placed["gps.jpg"], catalog.image(con, placed["gps.jpg"]))["how"] == "photo"
    assert home.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert con.execute("SELECT count(*) FROM image_place").fetchone()[0] == 0
    # with no place, nothing is saved; clear takes them off again
    assert home.post("/api/selection/place", json={"image_ids": ids}, headers=APP).status_code == 400
    home.post("/api/selection/place", json={"image_ids": ids, "lat": 48.8566, "lon": 2.3522}, headers=APP)
    gone = home.post("/api/selection/place", json={"image_ids": ids, "clear": True}, headers=APP)
    assert gone.status_code == 200 and con.execute("SELECT count(*) FROM image_place").fetchone()[0] == 0


def test_an_album_is_a_target_for_the_map(con, cfg, placed):
    """An album is a target for the map, which saves one place for all of its photos. Its page no longer has a button
    for it (2026-12-12, the user's call): Select photos, Select all, then Put them on the map does the same."""
    album_id = albums.create(con, "A day out", None)
    albums.add(con, album_id, [placed["none.jpg"], placed["own.jpg"]])
    con.commit()
    home = TestClient(webapp.create_app(cfg), client=LAN)
    target = home.get(f"/api/places/target?kind=album&id={album_id}").json()
    assert target["ids"] == [placed["none.jpg"], placed["own.jpg"]] and "2 photos" in target["title"]
    assert target["back"] == f"/album/{album_id}" and target["sha"]
    page = home.get(f"/album/{album_id}").text
    assert "/map?place=album:" not in page and "data-place-ticked" in home.get(f"/album/{album_id}?select=1").text
    assert 'class="link edit-pencil" data-toggle="#album-edit"' in page and ">Rename</button>" not in page
    assert home.get("/api/places/target?kind=album&id=9999").status_code == 404


def test_finding_a_place_without_going_online():
    """The box above the map: towns told apart by state or country, the town of an address, coordinates as map apps
    show them and the spot in a map's link."""
    assert [t["name"] for t in towns.search("Springfield, IL")] == ["Springfield, Illinois, United States"]
    assert [t["name"] for t in towns.search("springfield, illinois, usa")] == ["Springfield, Illinois, United States"]
    assert towns.search("Paris, TX")[0]["name"] == "Paris, Texas, United States"
    assert towns.search("Springfield")[0]["in_address"] is False
    of_address = towns.search("12 Elm St, Springfield, IL 62704")
    assert [t["name"] for t in of_address] == ["Springfield, Illinois, United States"] and of_address[0]["in_address"]
    assert towns.search("123 Main St Springfield IL") == [] and towns.search("Springfield, Qqqq") == []
    for typed in ("40.7128, -74.006", "40.7128 -74.006", "40.7128 N, 74.006 W", "74.006 W 40.7128 N",
                  "https://www.google.com/maps/@40.7128,-74.006,15z", "https://maps.apple.com/?ll=40.7128,-74.006",
                  "https://www.openstreetmap.org/?mlat=40.7128&mlon=-74.006#map=17/40.7/-74.0",
                  "https://maps.apple.com/place?center=40.7,-74.0&coordinate=40.7128,-74.006&name=Marked%20Location",
                  "https://maps.apple.com/?ll=40.7128%2C-74.006&q=Pin", "https://www.bing.com/maps?cp=40.7128~-74.006",
                  "https://www.bing.com/maps?cp=40.7128%7E-74.006&lvl=15", "https://maps.google.com/?q=40.7128,%20-74.006",
                  "https://www.google.com/maps/search/40.7128,+-74.006?entry=tts",
                  "https://www.google.com/maps/place/40.7128,-74.006/@40.71,-74.01,15z"):
        assert places.spot_in(typed) == (40.7128, -74.006), typed
    assert places.spot_in("40°42'46\"N 74°0'22\"W") == (40.712778, -74.006111)
    # Google's link of a place: its own pin (!3d!4d), not the middle of the view (@)
    assert places.spot_in("https://www.google.com/maps/place/X/@40.7,-74.0,17z/data=!4m5!3d40.7128!4d-74.006") == (
        40.7128, -74.006)
    assert places.spot_in("https://www.google.com/maps/place/12,+5th+Avenue/@40.7128,-74.006,17z") == (40.7128, -74.006)
    for not_a_spot in ("12 34", "123 Main St", "Springfield", "91.0, 10.0", "40.7 N 74.0 N", "40°75' N 74° W",
                       "https://maps.app.goo.gl/abc"):
        assert places.spot_in(not_a_spot) is None, not_a_spot


def test_a_long_run_of_blanks_in_the_town_box_is_answered_at_once():
    """In a process of its own, so that it can be stopped: working it out would hold up this one too."""
    code = ("from lineagebox import places; blanks = ' ' * 1900; assert places.spot_in('4 Elm' + blanks + 'St') is None; "
            "assert places.spot_in('4' + blanks + 'Elm') is None; "
            "assert places.spot_in('40.5' + blanks + 'N' + blanks + '-74.5') == (40.5, -74.5)")
    subprocess.run([sys.executable, "-c", code], check=True, timeout=30)


@pytest.fixture
def nominatim(monkeypatch):
    """OpenStreetMap's Nominatim, faked: answers[q] for each search, and every request kept in asked."""
    answers, asked = {}, []
    real = httpx.Client

    def answer(r):
        asked.append(r)
        got = answers.get(r.url.params["q"], [])
        return got if isinstance(got, httpx.Response) else httpx.Response(200, json=got)
    monkeypatch.setattr(places.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(places.time, "sleep", lambda s: None)
    monkeypatch.setattr(places, "_addresses", {})
    return answers, asked


def test_an_address_is_looked_up_only_when_asked(con, cfg, nominatim):
    answers, asked = nominatim
    home = TestClient(webapp.create_app(cfg), client=LAN)
    assert "data-address" in home.get("/map?place=image:1").text
    # as one types: the town list, coordinates and links, and nothing asked online
    near = home.get("/api/towns", params={"q": "40.7128, -74.006"}).json()["towns"]
    assert near[0]["exact"] and (near[0]["lat"], near[0]["lon"]) == (40.7128, -74.006) and "New York" in near[0]["name"]
    assert home.get("/api/towns", params={"q": "https://maps.app.goo.gl/abc"}).json() == {"towns": [], "link": True}
    assert home.get("/api/towns", params={"q": "12 Elm St, Springfield, IL"}).json()["towns"][0]["in_address"]
    assert asked == []
    # pressed: what was typed goes, and only from the app's own script
    assert home.get("/api/places/address", params={"q": "12 Elm St, Springfield, IL"}).status_code == 403
    answers["Elm St, Springfield, IL"] = [{"lat": "39.79", "lon": "-89.65", "display_name": "Elm Street, Springfield",
                                           "boundingbox": ["39.78", "39.80", "-89.66", "-89.64"], "name": "Elm Street",
                                           "addresstype": "road",
                                           "address": {"road": "Elm Street", "city": "Springfield",
                                                       "state": "Illinois", "country": "United States"}}]
    r = home.get("/api/places/address", params={"q": " 12 Elm St,  Springfield, IL "}, headers=APP)
    assert r.status_code == 200, r.text
    # it hadn't the house number: the street, and the pin there to drag to the house; photos put there are called by
    # the street's town, not the street
    assert r.json() == {"street": True, "places": [{
        "name": "Elm Street, Springfield", "called": "Springfield, Illinois", "lat": 39.79, "lon": -89.65,
        "box": [39.78, -89.66, 39.80, -89.64]}]}
    assert [q.url.params["q"] for q in asked] == ["12 Elm St, Springfield, IL", "Elm St, Springfield, IL"]
    assert set(asked[0].url.params) == {"q", "format", "limit", "addressdetails"}
    assert "LineageBox" in asked[0].headers["user-agent"]
    home.get("/api/places/address", params={"q": "12 elm st, springfield, il"}, headers=APP)
    assert len(asked) == 2  # each answer kept: the same address isn't asked again
    nothing = home.get("/api/places/address", params={"q": "Nowhere Lane"}, headers=APP).json()
    assert nothing == {"places": [], "street": False}
    # a refusal pauses every lookup, the worker's too, for as long as it says
    answers["Atlantis"] = httpx.Response(429, headers={"Retry-After": "600"})
    refused = home.get("/api/places/address", params={"q": "Atlantis"}, headers=APP)
    assert refused.status_code == 400 and "refused the lookups (429)" in refused.json()["detail"]
    assert settings.get(con, places.WAIT_KEY) > 0
    before = len(asked)
    paused = home.get("/api/places/address", params={"q": "Lemuria"}, headers=APP)
    assert paused.status_code == 400 and "pause" in paused.json()["detail"] and len(asked) == before


def test_a_wrong_place_looked_up_again_keeps_to_the_same_rules(con, cfg, nominatim):
    """"Look it up as…" on the map: the pause OpenStreetMap asked for, the switches in Settings, and words for an
    answer that can't be read."""
    answers, asked = nominatim
    con.execute("""INSERT INTO place(name, lat, lon, found_as, source, looked_up)
                   VALUES ('The lake', 1, 1, 'x', 'osm', '2020-01-01')""")
    con.commit()
    home = TestClient(webapp.create_app(cfg), client=LAN)

    def fix(query="Lake Winnebago"):
        return home.post("/api/places/fix", json={"name": "The lake", "query": query}, headers=APP)
    answers["Lake Winnebago"] = httpx.Response(200, text="<html>busy</html>")
    unread = fix()
    assert unread.status_code == 400 and "could not be read" in unread.json()["detail"]
    answers["Lake Winnebago"] = httpx.Response(429, headers={"Retry-After": "600"})
    assert fix().status_code == 400 and settings.get(con, places.WAIT_KEY) > 0
    answers["Lake Winnebago"] = [{"lat": "44.0", "lon": "-88.4", "display_name": "Lake Winnebago, Wisconsin"}]
    paused = fix()
    assert paused.status_code == 400 and "pause" in paused.json()["detail"] and len(asked) == 2
    settings.put(con, places.WAIT_KEY, 0)
    assert fix().json() == {"on_map": True} and len(asked) == 3
    assert "data-lookup" in home.get("/map").text
    # with both kinds of lookup off nothing is sent; taking it off the map needs none
    settings.save(con, cfg, {"places_search": False, "places_lookup": False})
    home = TestClient(webapp.create_app(cfg), client=LAN)
    assert "data-lookup" not in home.get("/map").text
    off = fix()
    assert off.status_code == 400 and "turned off" in off.json()["detail"] and len(asked) == 3
    assert fix("").json() == {"on_map": False}


def test_looking_up_addresses_can_be_turned_off(con, cfg, nominatim):
    answers, asked = nominatim
    settings.save(con, cfg, {"places_search": False})
    home = TestClient(webapp.create_app(cfg), client=LAN)
    assert "data-address" not in home.get("/map?place=image:1").text
    off = home.get("/api/places/address", params={"q": "12 Elm St, Springfield, IL"}, headers=APP)
    assert off.status_code == 400 and "turned off" in off.json()["detail"] and asked == []
    assert home.get("/api/towns", params={"q": "Springfield, IL"}).json()["towns"]  # the town list still answers
    assert demo.FORCED["places_search"] is False  # a public demo never asks for its visitors
