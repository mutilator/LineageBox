"""Albums picked by hand: made from the photos one sees, put in order, captioned, a cover picked, shared like a tour
(passing on only the maker's own part of the family), undone; and the family book."""
import io
import json
import re
import zipfile

from fastapi.testclient import TestClient

from lineagebox import access, accounts, albums, catalog, comments, export, sharing
from lineagebox.web import app as webapp
from tests import family_fixture as fx
from tests.conftest import LAN
from tests.test_sharing import APP, SHARE_FORM, client, later, share, site, uploaded  # noqa: F401 (site: a fixture)


def slides_of(page: str) -> list[dict]:
    return json.loads(re.search(r'<script type="application/json" id="slides">(.*?)</script>', page, re.S)[1])


def add(c, name, *image_ids):
    return c.post("/api/albums/add", json={"album": name, "image_ids": list(image_ids)}, headers=APP)


def test_a_member_makes_an_album(site, con, cfg):
    cora = client(site, con, "Cora")
    ph = site["photos"]
    cb, rex, hank_sam = ph["cora_bart.jpg"], ph["rex.jpg"], ph["hank_sam.jpg"]
    # from photos she sees only: one she doesn't makes nothing at all
    assert add(cora, "The picnic", cb, ph["zed.jpg"]).status_code == 404
    assert not con.execute("SELECT 1 FROM album").fetchone()
    r = add(cora, "The picnic", cb, rex)
    assert r.status_code == 200 and "Added 2" in r.json()["message"] and r.json()["undo"]
    album_id = r.json()["album_id"]
    a = albums.get(con, album_id)
    assert a["account_id"] == site["who"]["Cora"]["id"] and a["name"] == "The picnic"
    # by its name again (any case), from a photo's page: at the end; one already in it stays where it is
    assert cora.post("/api/albums/add", json={"album": "the PICNIC", "image_id": hank_sam}, headers=APP).json()[
        "album_id"] == album_id
    assert "already" in add(cora, "The picnic", cb).json()["message"]
    assert albums.photo_ids(con, album_id) == [cb, rex, hank_sam]
    assert cora.get("/api/albums/names").json() == ["The picnic"]
    # in order, with a cover and captions: the album's own, else the photo's family caption
    assert cora.post(f"/api/albums/{album_id}/order", json={"image_ids": [hank_sam, cb]}, headers=APP).json() == {}
    assert albums.photo_ids(con, album_id) == [hank_sam, cb, rex]
    cora.post(f"/api/albums/{album_id}/cover", json={"image_id": rex}, headers=APP)
    cora.post(f"/api/albums/{album_id}/caption", json={"image_id": cb, "text": "  Cora and Bart, at the lake "},
              headers=APP)
    comments.set_caption(con, rex, "Grandpa Rex", None)
    con.commit()
    page = cora.get(f"/album/{album_id}").text
    assert 'data-album="' in page and 'value="Cora and Bart, at the lake"' in page and SHARE_FORM in page
    title, *shown = slides_of(page)
    assert title["title"] == "The picnic" and title["count"] == "3 photos"
    assert [s["id"] for s in shown] == [hank_sam, cb, rex]
    assert [s["caption"] for s in shown] == ["", "Cora and Bart, at the lake", "Grandpa Rex"]
    assert catalog.image(con, rex)["sha256"] in albums.listing(con)[0]["cover"]
    # on a photo's page: the albums it is in; ← → go through the album, Back returns to it
    photo = cora.get(f"/image/{cb}?ctx=album:{album_id}").text
    assert f'href="/album/{album_id}"' in photo and f"/image/{rex}?ctx=album%3A{album_id}" in photo
    assert "The picnic" in cora.get(f"/image/{rex}").text
    assert cora.get("/albums").text.count(f'href="/album/{album_id}"') == 1
    assert 'id="bulk-album"' in cora.get(f"/search?q=&select=1&people={site['people']['Cora']}").text
    # renamed; a photo taken out, then put back with Undo
    cora.post(f"/api/albums/{album_id}", json={"name": "Picnic 2012", "about": "At the lake"}, headers=APP)
    assert albums.get(con, album_id)["about"] == "At the lake"
    undo = cora.post(f"/api/albums/{album_id}/remove", json={"image_ids": [rex]}, headers=APP).json()["undo"]
    assert albums.photo_ids(con, album_id) == [hank_sam, cb] and albums.get(con, album_id)["cover_id"] is None
    assert cora.post(f"/api/changes/{undo}/undo-own", headers=APP).status_code == 200
    assert albums.photo_ids(con, album_id) == [hank_sam, cb, rex] and albums.get(con, album_id)["cover_id"] == rex
    # the zip has the photos she sees
    names = zipfile.ZipFile(io.BytesIO(cora.get(f"/download/album/{album_id}").content)).namelist()
    assert sorted(n for n in names if not n.endswith(".xmp")) == ["cora_bart.jpg", "hank_sam.jpg", "rex.jpg"]


def test_others_may_look_but_not_change(site, con, cfg):
    cora, tina, bart, sam = (client(site, con, w) for w in ("Cora", "Tina", "Bart", "Sam"))
    ph = site["photos"]
    album_id = add(cora, "Ours", ph["cora_bart.jpg"]).json()["album_id"]
    assert tina.get(f"/album/{album_id}").status_code == 404  # not shared: not there for her
    for url, body in ((f"/api/albums/{album_id}", {"name": "x"}), (f"/api/albums/{album_id}/order",
                      {"image_ids": [ph["cora_bart.jpg"]]}), (f"/api/albums/{album_id}/cover",
                      {"image_id": ph["cora_bart.jpg"]}), (f"/api/albums/{album_id}/caption",
                      {"image_id": ph["cora_bart.jpg"], "text": "x"}), (f"/api/albums/{album_id}/remove",
                      {"image_ids": [ph["cora_bart.jpg"]]}), (f"/api/albums/{album_id}/delete", None),
                      ("/api/albums/add", {"album_id": album_id, "image_ids": [ph["rex.jpg"]]}),
                      (f"/api/albums/{album_id}/journey", {"side": "start", "lat": 42.96, "lon": -85.67}),
                      ("/api/shares", {"album_id": album_id, "to": "everyone"})):
        assert tina.post(url, json=body, headers=APP).status_code == 404, url
    assert share(cora, album_id=album_id, to=str(site["who"]["Tina"]["id"])).status_code == 200
    page = tina.get(f"/album/{album_id}").text
    assert "Cora shared this album with you" in page and 'data-album="' not in page and SHARE_FORM not in page
    # where its journey started is Cora's to say; Tina sees it on the journey, with no way to change it
    for side, lat, lon, name in (("start", 42.96, -85.67, "Home"), ("end", 39.74, -104.99, "The new house")):
        assert cora.post(f"/api/albums/{album_id}/journey", json={"side": side, "lat": lat, "lon": lon, "name": name},
                         headers=APP).status_code == 200
    assert tina.post(f"/api/albums/{album_id}/journey", json={"side": "end", "clear": True},
                     headers=APP).status_code == 404
    assert tina.get(f"/api/places/target?kind=start&id={album_id}").status_code == 404
    journey = tina.get(f"/album/{album_id}/journey").text
    assert "Where it started" in journey and "The new house" in journey and "/map?place=start:" not in journey
    assert cora.get(f"/api/places/target?kind=end&id={album_id}").json()["name"] == "The new house"
    assert tina.post(f"/api/albums/{album_id}/delete", headers=APP).status_code == 404  # to look at, not to change
    assert "Ours" in tina.get("/albums").text and "album, from Cora" in tina.get("/folders").text
    # Tina's own album of the same name is another one
    mine = add(tina, "Ours", ph["rex.jpg"]).json()["album_id"]
    assert mine != album_id and albums.photo_ids(con, album_id) == [ph["cora_bart.jpg"]]
    assert bart.get(f"/album/{album_id}").status_code == 404  # shared with Tina only
    # an admin sees and changes any album
    assert sam.get(f"/album/{album_id}").status_code == 200
    assert sam.post(f"/api/albums/{album_id}/caption", json={"image_id": ph["cora_bart.jpg"], "text": "Ok"},
                    headers=APP).status_code == 200


def test_an_admin_adds_by_name_to_their_own_album_first(site, con):
    """The admin's own album of a name, whoever changed theirs last; with none of their own, a relative's of that name,
    and the message says whose it is."""
    ph = site["photos"]
    sam, cora = client(site, con, "Sam"), client(site, con, "Cora")  # Sam is the admin
    his = add(sam, "Christmas", ph["cora_bart.jpg"]).json()["album_id"]
    con.execute("UPDATE album SET changed_at = '2020-01-01T00:00:00'")  # Cora changes hers later
    con.commit()
    hers = add(cora, "Christmas", ph["rex.jpg"]).json()["album_id"]
    assert hers != his
    r = add(sam, "christmas", ph["zed.jpg"]).json()
    assert r["album_id"] == his and r["message"] == "Added 1 to “Christmas”."
    assert albums.photo_ids(con, hers) == [ph["rex.jpg"]]
    picnic = add(cora, "The picnic", ph["rex.jpg"]).json()
    assert picnic["message"] == "Added 1 to “The picnic”."
    r = add(sam, "The picnic", ph["cora_bart.jpg"], ph["rex.jpg"]).json()
    assert r["album_id"] == picnic["album_id"]
    assert r["message"] == "Added 1 to Cora's album “The picnic” (1 already in it)."


def test_ticking_some_of_an_album(site, con, cfg):
    """Select photos shows an album's photos to tick, in its order, with the tick-photos bar: some of them dated,
    placed or tagged together, and, in one's own album, taken out of it. Others it is shared with tick them too, to
    work on what they may, but take nothing out of an album that isn't theirs."""
    ph = site["photos"]
    cb, rex, hank_sam = ph["cora_bart.jpg"], ph["rex.jpg"], ph["hank_sam.jpg"]
    cora, tina, sam = (client(site, con, w) for w in ("Cora", "Tina", "Sam"))
    album_id = add(cora, "The picnic", hank_sam, cb, rex).json()["album_id"]
    con.execute("UPDATE image SET media = 'video', duration = 12 WHERE id = ?", (rex,))  # a clip from the day
    con.commit()
    assert f'href="/album/{album_id}?select=1" data-key="s"' in cora.get(f"/album/{album_id}").text
    page = cora.get(f"/album/{album_id}?select=1").text
    ticks = [int(i) for i in re.findall(r'<input type="checkbox" name="image" value="(\d+)"', page)]
    assert ticks == [hank_sam, cb, rex]  # the album's order, not by date
    assert 'class="select-form"' in page and 'data-album="' not in page  # ticking, not arranging
    assert f'href="/album/{album_id}" data-key="s">Done selecting' in page
    assert 'id="bulk-date"' in page and "data-place-ticked" in page and 'id="bulk-tag"' in page
    assert f'data-api="/api/albums/{album_id}/remove"' in page and "Take 0 out of the album" in page
    assert "Suggest 0 for removal" in page and "Move 0 to Removed" not in page  # a member's, as on a tour
    assert '<span class="badge video"' in page  # the clip is marked as one
    # taking two out, as the bar sends them: with its boxes' words and the list's reason, which this leaves be
    r = cora.post(f"/api/albums/{album_id}/remove", headers=APP, json={
        "image_ids": [cb, rex], "reason": "album: The picnic", "add_tag": "", "person": "", "date": "", "album": ""})
    assert r.status_code == 200 and r.json()["undo"]
    assert albums.photo_ids(con, album_id) == [hank_sam]
    assert cora.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert albums.photo_ids(con, album_id) == [hank_sam, cb, rex]
    # shared with Tina: she ticks its photos, but takes none out of it
    assert share(cora, album_id=album_id, to=str(site["who"]["Tina"]["id"])).status_code == 200
    theirs = tina.get(f"/album/{album_id}?select=1").text
    assert 'class="select-form"' in theirs and 'id="bulk-date"' in theirs
    assert "Take 0 out of the album" not in theirs and f"/api/albums/{album_id}/remove" not in theirs
    # an admin may take photos out of anyone's album, and moves photos to Removed rather than suggesting it
    admin = sam.get(f"/album/{album_id}?select=1").text
    assert "Take 0 out of the album" in admin and "Move 0 to Removed" in admin
    # an album with nothing in it has nothing to select
    empty = add(cora, "Next summer", hank_sam).json()["album_id"]
    cora.post(f"/api/albums/{empty}/remove", json={"image_ids": [hank_sam]}, headers=APP)
    assert f"/album/{empty}?select=1" not in cora.get(f"/album/{empty}").text
    assert 'class="select-form"' not in cora.get(f"/album/{empty}?select=1").text


def test_sharing_an_album_shares_its_photos(site, con, cfg):
    """Shared, an album lets them see its photos as its maker's own part of the family has them; what others shared
    with the maker isn't passed on. Deleting it stops it; Undo brings it back, shared as it was."""
    p, ph = site["people"], site["photos"]
    cora, tina, bart = (client(site, con, w) for w in ("Cora", "Tina", "Bart"))
    # Mia (Cora's husband's sister) is in the scenery photo: Cora sees it, Tina doesn't
    con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding, person_id, assigned_by)
                   VALUES (?, 0.1, 0.1, 0.5, 0.5, 0.9, 25, ?, ?, 'user')""",
                (ph["scenery.jpg"], fx.unit(700).tobytes(), p["Mia"]))
    con.commit()
    later(site)
    theirs = uploaded(bart, con, cfg, {"for_cora.jpg": "teal"})["for_cora.jpg"]  # Bart's, shared with Cora alone
    assert share(bart, image_id=theirs, to=str(site["who"]["Cora"]["id"])).status_code == 200
    album_id = add(cora, "Summer", ph["scenery.jpg"], theirs, ph["rex.jpg"]).json()["album_id"]
    assert tina.get(f"/image/{ph['scenery.jpg']}").status_code == 404
    assert share(cora, album_id=album_id, to=str(site["who"]["Tina"]["id"])).status_code == 200
    page = tina.get(f"/album/{album_id}").text
    assert catalog.image(con, ph["scenery.jpg"])["sha256"] in page and catalog.image(con, theirs)["sha256"] not in page
    assert tina.get(f"/image/{ph['scenery.jpg']}?ctx=album:{album_id}").status_code == 200
    assert tina.get(f"/image/{theirs}").status_code == 404
    assert [s["id"] for s in slides_of(page)[1:]] == [ph["scenery.jpg"], ph["rex.jpg"]]
    v = access.compute(con, accounts.get(con, site["who"]["Tina"]["id"]))
    assert album_id in v.albums and ph["scenery.jpg"] in v.granted
    # a photo an admin hid is never shared
    con.execute("UPDATE image SET hidden = 1 WHERE id = ?", (ph["scenery.jpg"],))
    con.commit()
    later(site)
    assert tina.get(f"/image/{ph['scenery.jpg']}").status_code == 404
    con.execute("UPDATE image SET hidden = 0 WHERE id = ?", (ph["scenery.jpg"],))
    con.commit()
    later(site)
    # deleted, and undone
    undo = cora.post(f"/api/albums/{album_id}/delete", headers=APP).json()["undo"]
    assert tina.get(f"/album/{album_id}").status_code == 404 and tina.get(f"/image/{ph['scenery.jpg']}").status_code \
        == 404
    assert cora.post(f"/api/changes/{undo}/undo-own", headers=APP).status_code == 200
    later(site)
    assert sharing.is_shared(con, "album", album_id)
    assert tina.get(f"/album/{album_id}").status_code == 200  # opening it keeps what it passes on again
    assert tina.get(f"/image/{ph['scenery.jpg']}").status_code == 200


def test_undoing_what_was_put_in_a_shared_album(site, con, cfg):
    """A photo put in a shared album by mistake is closed again to those it is shared with as soon as that is undone,
    whichever Undo it was; one taken out by mistake is open to them again."""
    ph = site["photos"]
    sam, cora = client(site, con, "Sam"), client(site, con, "Cora")
    album_id = add(sam, "The farm", ph["rex.jpg"]).json()["album_id"]
    share(sam, album_id=album_id, to=str(site["who"]["Cora"]["id"]))
    zed = f"/image/{ph['zed.jpg']}"
    assert cora.get(zed).status_code == 404
    undos = {
        "Recent changes": lambda i: sam.post(f"/api/changes/{i}/undo", headers=APP),
        "just after": lambda i: sam.post(f"/api/changes/{i}/undo-own", headers=APP),
        "all since": lambda i: sam.post("/api/changes/undo-since", headers=APP,
                                        json={"account_id": site["who"]["Sam"]["id"], "since": i})}
    for how, undo in undos.items():
        added = add(sam, "The farm", ph["zed.jpg"]).json()["undo"]
        assert cora.get(zed).status_code == 200, how
        assert undo(added).status_code == 200, how
        assert cora.get(zed).status_code == 404 and fx.SECRET not in cora.get("/tags").text, how
    add(sam, "The farm", ph["zed.jpg"])
    gone = sam.post(f"/api/albums/{album_id}/remove", json={"image_ids": [ph["zed.jpg"]]}, headers=APP).json()["undo"]
    assert cora.get(zed).status_code == 404
    assert undos["Recent changes"](gone).status_code == 200 and cora.get(zed).status_code == 200


def test_the_family_book(site, con, cfg):
    """A person's book, and a branch's, made from what the viewer sees: a member's has no one from outside their part
    of the family."""
    p, ph = site["people"], site["photos"]
    sam, cora = client(site, con, "Sam"), client(site, con, "Cora")
    con.execute("INSERT INTO event(person_id, tag, date, sort_date, place) VALUES (?, 'BIRT', '1950', '1950', 'Elm Town')",
                (p["Rex"],))
    con.execute("UPDATE image SET width = 200, height = 160 WHERE width IS NULL OR width = 0")
    comments.set_caption(con, ph["rex.jpg"], "Rex at the lake", None)
    con.commit()
    page = sam.get(f"/book/person/{p['Rex']}").text
    assert "<h1>Rex</h1>" in page and "born 1950" in page and "Elm Town" in page and "Rex at the lake" in page
    assert "data-print" in page and 'class="portrait' in page and "/static/book.css" in page
    assert "Cora" in page and "Children" in page  # his family
    branch = sam.get(f"/book/branch/{p['Rex']}").text
    assert "The family of Rex" in branch and 'id="p%d"' % p["Bella"] in branch and "Contents" in branch
    assert sam.get("/book/person/99999").status_code == 404
    # Cora sees Rex's side, not Zed, and not Tina's parents
    assert cora.get(f"/book/person/{p['Zed']}").status_code == 404
    mine = cora.get(f"/book/branch/{p['Rex']}").text
    assert "Hank" not in mine and fx.SECRET not in mine and "Zed" not in mine
    assert f'href="/book/person/{p["Rex"]}"' in cora.get(f"/person/{p['Rex']}").text


def test_albums_and_favorites_are_in_the_export(site, con, cfg, tmp_path):
    cora = client(site, con, "Cora")
    ph = site["photos"]
    album_id = add(cora, "Picnic", ph["cora_bart.jpg"], ph["rex.jpg"]).json()["album_id"]
    cora.post(f"/api/albums/{album_id}/caption", json={"image_id": ph["rex.jpg"], "text": "Grandpa"}, headers=APP)
    cora.post(f"/api/images/{ph['rex.jpg']}/favorite", json={"on": True}, headers=APP)
    cora.post(f"/api/albums/{album_id}/journey", json={"side": "start", "lat": 42.96, "lon": -85.67, "name": "Home"},
              headers=APP)
    out = tmp_path / "x.zip"
    counts = export.write(con, cfg, out)
    assert counts["albums"] == 1 and counts["favorites"] == 1
    data = json.loads(zipfile.ZipFile(out).read(export.PHOTOS))
    sha = {i: catalog.image(con, i)["sha256"] for i in ph.values()}
    assert data["albums"] == [{"name": "Picnic", "made_by": {"email": "cora@example.com",
                                                              "person": site["people"]["Cora"]},
                               "created_at": data["albums"][0]["created_at"],
                               "photos": [{"sha256": sha[ph["cora_bart.jpg"]]},
                                          {"sha256": sha[ph["rex.jpg"]], "caption": "Grandpa"}],
                               "cover": sha[ph["cora_bart.jpg"]],
                               "journey_start": {"lat": 42.96, "lon": -85.67, "name": "Home"}}]
    rex = next(r for r in data["photos"] if r["sha256"] == sha[ph["rex.jpg"]])
    assert rex["favorite_of"] == [{"email": "cora@example.com", "person": site["people"]["Cora"]}]


def test_albums_at_home(cfg, con, library):
    """Without family accounts anyone at home makes and changes albums; they are everyone's."""
    from lineagebox.ingest import ingest
    from lineagebox.scan import scan
    scan(con, cfg)
    ingest(con, cfg)
    # photos that are there: the library's broken file has an image row too, and which row ingest writes first
    # is a race between its threads
    ids = [r[0] for r in con.execute(f"SELECT i.id FROM image i WHERE {catalog.VISIBLE} ORDER BY i.id LIMIT 2")]
    c = TestClient(webapp.create_app(cfg), client=LAN)
    r = c.post("/api/albums", json={"name": "Zoo day", "image_ids": ids}, headers=APP)
    album_id = int(r.json()["go"].rpartition("/")[2])
    broken = con.execute("SELECT id FROM image WHERE error IS NOT NULL").fetchone()[0]
    assert c.post("/api/albums", json={"name": "No", "image_ids": [broken]}, headers=APP).status_code == 404
    assert albums.get(con, album_id)["account_id"] is None and albums.photo_ids(con, album_id) == ids
    page = c.get(f"/album/{album_id}").text
    assert "Zoo day" in page and "Save as a video" in page and SHARE_FORM not in page  # sharing is for accounts
    assert "Zoo day" in c.get("/tours").text


def card_ids(page: str) -> list[int]:
    """The albums on the Albums page, in the order shown."""
    return [int(i) for i in re.findall(r'class="folder-card" href="/album/(\d+)"', page)]


def test_albums_by_category_and_by_name(site, con, cfg):
    """An album's maker gives it a category under Rename, in their own words, spelled as one they see already; the
    Albums page has a button for each, and for those with none, and lists them by name or the latest changed first,
    as this browser chose last. Those it is shared with see its category; only its maker changes it."""
    ph = site["photos"]
    cora, tina = client(site, con, "Cora"), client(site, con, "Tina")
    made = {name: add(cora, name, ph["cora_bart.jpg"]).json()["album_id"]
            for name in ("Trip 10", "trip 2", "Christmas", "Odds and ends")}

    def rename(c, name, **body):
        return c.post(f"/api/albums/{made[name]}", json={"name": name, **body}, headers=APP)

    assert rename(cora, "Trip 10", category="  Vacations ").status_code == 200
    assert rename(cora, "trip 2", category="VACATIONS").status_code == 200  # joins the other
    assert rename(cora, "Christmas", category="Holidays").status_code == 200
    assert albums.get(con, made["trip 2"])["category"] == "Vacations"
    assert rename(cora, "Christmas", about="Every year").status_code == 200  # without one: kept as it was
    assert albums.get(con, made["Christmas"])["category"] == "Holidays"
    page = cora.get("/albums").text
    assert 'href="/albums?category=Vacations">Vacations <small>2</small>' in page
    assert 'href="/albums?category=Holidays">Holidays <small>1</small>' in page
    assert 'href="/albums?uncategorized=1"' in page and "No category <small>1</small>" in page
    assert set(card_ids(cora.get("/albums?category=vacations").text)) == {made["Trip 10"], made["trip 2"]}
    assert card_ids(cora.get("/albums?uncategorized=1").text) == [made["Odds and ends"]]
    assert "None in this category" in cora.get("/albums?category=Gardening").text
    # its page says it, and offers those she has when she types one
    album = cora.get(f"/album/{made['Trip 10']}").text
    assert 'href="/albums?category=Vacations"' in album and '<option value="Holidays">' in album
    # by name, as people read names (2 before 10), kept by this browser until it picks another
    by_name = [made[n] for n in ("Christmas", "Odds and ends", "trip 2", "Trip 10")]
    assert card_ids(cora.get("/albums?sort=name").text) == by_name
    assert card_ids(cora.get("/albums").text) == by_name
    assert card_ids(cora.get("/albums?category=Vacations").text) == [made["trip 2"], made["Trip 10"]]
    assert 'href="/albums?sort=changed&amp;category=Vacations"' in cora.get("/albums?category=Vacations").text
    con.execute("UPDATE album SET changed_at = '9999-01-01 00:00:00' WHERE id = ?", (made["Odds and ends"],))
    con.commit()
    assert card_ids(cora.get("/albums?sort=changed").text)[0] == made["Odds and ends"]
    assert card_ids(cora.get("/albums?sort=sideways").text)[0] == made["Odds and ends"]  # not an order: kept as was
    # a new album made while one category shows is in it
    r = cora.post("/api/albums", json={"name": "Beach", "category": "Vacations"}, headers=APP)
    assert albums.get(con, int(r.json()["go"].rpartition("/")[2]))["category"] == "Vacations"
    assert 'name="category" value="Vacations"' in cora.get("/albums?category=Vacations").text
    # shared with Tina: she sees its category, and may not change it
    assert share(cora, album_id=made["Christmas"], to=str(site["who"]["Tina"]["id"])).status_code == 200
    assert 'href="/albums?category=Holidays">Holidays <small>1</small>' in tina.get("/albums").text
    assert rename(tina, "Christmas", category="Mine now").status_code == 404
    # taken off
    assert rename(cora, "Christmas", category="").status_code == 200
    assert albums.get(con, made["Christmas"])["category"] == ""
    assert "category=Holidays" not in cora.get("/albums").text


def test_an_album_shows_where_and_when_its_photos_were_taken(site, con, cfg):
    """Show places and dates writes each photo's town and date on it, marking those with no place or date and those
    dated before the photo ahead of them, with buttons that tick each kind while selecting; this browser keeps it on
    until it is hidden again."""
    ph = site["photos"]
    hank_sam, cb, rex = ph["hank_sam.jpg"], ph["cora_bart.jpg"], ph["rex.jpg"]
    cora, tina = client(site, con, "Cora"), client(site, con, "Tina")
    album_id = add(cora, "Up north", hank_sam, cb, rex).json()["album_id"]
    con.execute("UPDATE image SET taken_at = '2021-07-04T10:00:00', taken_at_source = 'exif' WHERE id = ?",
                (hank_sam,))
    con.execute("UPDATE image SET taken_at = '2021-07-03T09:30:00', taken_at_source = 'exif' WHERE id = ?", (cb,))
    con.execute("UPDATE image SET taken_at = NULL, taken_at_source = NULL WHERE id = ?", (rex,))
    con.execute("UPDATE image SET gps_lat = 42.963, gps_lon = -85.668 WHERE id = ?", (hank_sam,))
    con.commit()
    page = cora.get(f"/album/{album_id}").text
    assert "photo-facts" not in page and f'href="/album/{album_id}?facts=1"' in page and "Show places and dates" in page
    r = cora.get(f"/album/{album_id}?facts=1")
    assert r.cookies.get("album_facts") == "1"
    page = r.text
    assert "📍 Grand Rapids, Michigan" in page and 'title="Grand Rapids, Michigan, United States"' in page
    assert "Jul 4, 2021 10:00" in page and "📅 No date" in page and page.count("📍 No place") == 2
    assert "2 photos have no place." in page and "1 photo has no date." in page
    assert "1 photo is dated before the photo ahead of it" in page and "Hide places and dates" in page
    # each photo marked for app.js: the one taken the day before the photo ahead of it, and when each could have been
    marks = dict(re.findall(r'<li class="album-photo([^"]*)" data-image="(\d+)"', page)[i][::-1] for i in range(3))
    assert marks == {str(hank_sam): "", str(cb): " no-place early", str(rex): " no-place no-date"}
    assert 'data-first="2021-07-03T09:30:00" data-last="2021-07-03T09:30:00"' in page
    # kept on for this browser; while selecting, a button ticks each kind
    ticking = cora.get(f"/album/{album_id}?select=1").text
    assert "photo-facts" in ticking and 'class="tile pick no-place early"' in ticking
    for kind in (".no-place", ".no-date", ".early"):
        assert f'data-select="{kind}"' in ticking
    assert f'href="/album/{album_id}?select=1&amp;facts=0"' in ticking
    # put in date order, none is out of order any more
    cora.post(f"/api/albums/{album_id}/by-date", headers=APP)
    ordered = cora.get(f"/album/{album_id}").text
    assert "<span data-early-count hidden>" in ordered
    assert "early" not in "".join(re.findall(r'<li class="album-photo([^"]*)"', ordered))
    # shared with Tina, she sees them too, of the photos she sees
    assert share(cora, album_id=album_id, to=str(site["who"]["Tina"]["id"])).status_code == 200
    assert "📍 Grand Rapids" in tina.get(f"/album/{album_id}?facts=1").text
    # hidden again
    r = cora.get(f"/album/{album_id}?facts=0")
    assert r.cookies.get("album_facts") == "0" and "photo-facts" not in r.text
    assert "photo-facts" not in cora.get(f"/album/{album_id}").text


def test_out_of_order_counts_a_span_whole():
    """A date set by hand as a span is out of order only when all of it comes before the photo ahead of it."""
    def photo(i, taken_at, first=None, last=None):
        return {"id": i, "taken_at": taken_at, "taken_at_source": "user" if first else "exif",
                "date_from": first, "date_to": last}
    summer = ("1987-07-16T12:00:00", "1987-06-01", "1987-08-31")
    assert albums.out_of_order([photo(1, "1987-07-20T09:00:00"), photo(2, *summer)]) == set()
    assert albums.out_of_order([photo(1, "1987-09-02T09:00:00"), photo(2, *summer)]) == {2}
    assert albums.out_of_order([photo(1, *summer), photo(2, "1987-06-02T09:00:00")]) == set()
    assert albums.out_of_order([photo(1, "1990-01-01T00:00:00"), photo(2, None), photo(3, "1989-01-01T00:00:00"),
                                photo(4, "1989-06-01T00:00:00")]) == {3}
    assert albums.name_order("Trip 2") < albums.name_order("trip 10") < albums.name_order("Trips")
