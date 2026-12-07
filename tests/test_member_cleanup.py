"""Cleanup for family members (routes/cleanup.py MEMBER_PARTS): lists of the photos they see, whose photos they suggest
for removal to an admin (routes/removal.py, Cleanup → Suggested for removal) rather than move; turning photos and
hiding private papers of theirs (their uploads and what others shared with them); dates and faces of all they see."""
from lineagebox import faces, removal, scan_dates, settings
from tests.test_sharing import APP, client, later, share, site, uploaded  # noqa: F401 (site: a fixture)


def _num(response) -> str:
    """The number on a Cleanup card (_cleanup_counts.html)."""
    return response.text.split('<span class="num">')[1].split("<")[0]


def test_members_get_the_lists_of_what_they_see(site, con):
    cora = client(site, con, "Cora")
    page = cora.get("/cleanup").text
    for part in ("private", "faces", "nofaces", "family", "dates", "blurry", "similar", "reference"):
        assert f'data-later="/cleanup/counts/{part}"' in page, part
    for part in ("suggested", "copies", "damaged", "changes", "same", "clocks", "kept", "removed"):
        assert f'data-later="/cleanup/counts/{part}"' not in page, part
        assert cora.get(f"/cleanup/counts/{part}").status_code == 404, part
    for path in ("/cleanup/dates", "/cleanup/no-faces", "/cleanup/turned", "/cleanup/reference/papers",
                 "/cleanup/blurry", "/cleanup/similar", "/cleanup/private"):
        assert cora.get(path).status_code == 200, path
    for path in ("/cleanup/suggested", "/cleanup/camera-clock", "/cleanup/copies", "/cleanup/removed"):
        assert cora.get(path).status_code == 404, path


def test_members_suggest_what_they_see_for_removal(site, con, cfg):
    cora, sam = client(site, con, "Cora"), client(site, con, "Sam")
    photos = site["photos"]
    hers_too, zed = photos["cora_bart.jpg"], photos["zed.jpg"]  # one she sees but didn't upload; one she doesn't see
    con.execute("UPDATE image SET sharpness = 80")
    con.execute("UPDATE image SET sharpness = 1 WHERE id IN (?, ?)", (hers_too, zed))
    con.commit()
    assert _num(cora.get("/cleanup/counts/blurry")) == "1"
    blurry = cora.get("/cleanup/blurry").text
    assert f'value="{hers_too}"' in blurry and f'value="{zed}"' not in blurry
    assert "Suggest 0 for removal" in blurry and "/api/images/keep" not in blurry and "Move 0 to Removed" not in blurry

    # suggested: off her lists, one change she can undo; never a photo she doesn't see; an admin removes instead
    r = cora.post("/api/images/suggest-removal", json={"image_ids": [hers_too], "reason": "blank or blurry"},
                  headers=APP)
    assert r.status_code == 200 and r.json()["undo"], r.text
    assert f'value="{hers_too}"' not in cora.get("/cleanup/blurry").text
    assert _num(cora.get("/cleanup/counts/blurry")) == "0"
    assert "You suggested removing it" in cora.get(f"/image/{hers_too}").text
    for ids in ([zed], [hers_too, zed]):
        assert cora.post("/api/images/suggest-removal", json={"image_ids": ids}, headers=APP).status_code == 404
    assert sam.post("/api/images/suggest-removal", json={"image_ids": [hers_too]}, headers=APP).status_code == 400
    assert cora.post("/api/images/remove", json={"image_ids": [hers_too]}, headers=APP).status_code == 404

    # an admin's list: who suggested it and from where; the card counts it
    assert _num(sam.get("/cleanup/counts/suggested")) == "1"
    listed = sam.get("/cleanup/suggested").text
    assert f'value="{hers_too}"' in listed and "Cora: blank or blurry" in listed
    assert 'data-select-api="/api/images/remove"' in listed and "/api/images/keep" in listed

    # her Undo takes it back
    assert cora.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert removal.waiting(con) == [] and f'value="{hers_too}"' in cora.get("/cleanup/blurry").text

    # kept by an admin, or removed: off the list
    for n in (1, 2):
        assert cora.post("/api/images/suggest-removal", json={"image_ids": [hers_too], "reason": "blank or blurry"},
                         headers=APP).status_code == 200
        assert [p["id"] for p in removal.waiting(con)] == [hers_too]
        if n == 1:
            assert sam.post("/api/images/keep", json={"image_ids": [hers_too]}, headers=APP).status_code == 200
            assert removal.waiting(con) == []
            assert sam.post("/api/images/unkeep", json={"image_ids": [hers_too]}, headers=APP).status_code == 200
            con.execute("DELETE FROM removal_suggestion")
            con.commit()
        else:
            r = sam.post("/api/images/remove", json={"image_ids": [hers_too], "reason": "suggested for removal"},
                         headers=APP)
            assert r.status_code == 200 and r.json()["moved"] == 1, r.text
            assert removal.waiting(con) == [] and "nobody has suggested" in sam.get("/cleanup/suggested").text


def test_similar_shots_and_reference_photos_of_what_they_see(site, con, cfg):
    cora = client(site, con, "Cora")
    photos = site["photos"]
    seen = [photos["cora_bart.jpg"], photos["rex.jpg"]]
    con.execute("UPDATE image SET dup_group_id = NULL")
    con.execute("UPDATE image SET dup_group_id = ? WHERE id IN (?, ?, ?)", (seen[0], *seen, photos["zed.jpg"]))
    con.commit()
    similar = cora.get("/cleanup/similar").text
    assert all(f'value="{i}"' in similar for i in seen) and f'value="{photos["zed.jpg"]}"' not in similar
    assert "Keep all" not in similar and "Suggest 0 for removal" in similar
    assert cora.post("/api/similar/remove-all?kind=same", headers=APP).status_code == 404
    # one of the two suggested: no group left for her
    assert cora.post("/api/images/suggest-removal", json={"image_ids": [seen[1]]}, headers=APP).status_code == 200
    assert f'value="{seen[0]}"' not in cora.get("/cleanup/similar").text


def test_turning_and_private_papers_keep_to_their_uploads_and_shares(site, con, cfg):
    cora, sam = client(site, con, "Cora"), client(site, con, "Sam")
    photos = site["photos"]
    mine = uploaded(cora, con, cfg, {"Trip/sea.jpg": "blue"}, folder="Trip")["Trip/sea.jpg"]
    shared, seen = photos["scenery.jpg"], photos["cora_bart.jpg"]  # an admin shares her a photo nobody is named in
    assert share(sam, image_id=shared, to=str(site["who"]["Cora"]["id"])).status_code == 200
    later(site)
    for image_id in (mine, shared):
        r = cora.post("/api/images/turn-ok", json={"image_ids": [image_id]}, headers=APP)
        assert r.status_code == 200 and r.json()["undo"], r.text
    assert cora.post("/api/images/turn-ok", json={"image_ids": [seen]}, headers=APP).status_code == 403
    assert cora.post("/api/images/turn", json={"image_ids": [seen]}, headers=APP).status_code == 403
    assert cora.post(f"/api/images/{seen}/turn", json={"degrees": 90}, headers=APP).status_code == 403
    assert cora.post("/api/images/turn-ok", json={"image_ids": [photos["zed.jpg"]]}, headers=APP).status_code == 404
    # on their pages: turning for hers and the shared one, Suggest removing it for what isn't hers to remove
    page = cora.get(f"/image/{shared}").text
    assert "/api/images/%d/turn" % shared in page and "Suggest removing it" in page
    page = cora.get(f"/image/{seen}").text
    assert "/api/images/%d/turn" % seen not in page and "Suggest removing it" in page
    page = cora.get(f"/image/{mine}").text
    assert "/api/images/%d/turn" % mine in page and "Remove photo…" in page and "Suggest removing it" not in page
    # private papers: hidden by her, of hers and the shared one only
    for image_id in (mine, shared):
        r = cora.post("/api/images/private-ok", json={"image_ids": [image_id]}, headers=APP)
        assert r.status_code == 200, r.text
    assert cora.post("/api/images/hide-private", json={"image_ids": [seen]}, headers=APP).status_code == 403
    # the tick-photos bar: Move to Removed in her uploads' folder, Suggest for removal elsewhere (a person's page)
    folder = con.execute("SELECT folder_id FROM file WHERE image_id = ?", (mine,)).fetchone()[0]
    assert "Move 0 to Removed" in cora.get(f"/folder/{folder}?select=1").text
    bart = cora.get(f"/person/{site['people']['Bart']}?select=1").text
    assert "Suggest 0 for removal" in bart and "Move 0 to Removed" not in bart


def test_dates_and_faces_of_what_they_see(site, con):
    cora = client(site, con, "Cora")
    photos = site["photos"]
    seen, zed = photos["cora_bart.jpg"], photos["zed.jpg"]
    r = cora.post(f"/api/images/{seen}/date-ok", headers=APP)
    assert r.status_code == 200 and r.json()["undo"] and seen in settings.get(con, scan_dates.OK_KEY, [])
    assert cora.post(f"/api/images/{zed}/date-ok", headers=APP).status_code == 404
    r = cora.post("/api/images/no-faces-ok", json={"image_ids": [seen]}, headers=APP)
    assert r.status_code == 200 and seen in settings.get(con, faces.NONE_OK_KEY, [])
    assert cora.post("/api/images/no-faces-ok", json={"image_ids": [zed]}, headers=APP).status_code == 404
    assert cora.post("/api/images/look-again", json={"image_ids": [seen]}, headers=APP).status_code == 200
    assert seen in settings.get(con, faces.LOOK_AGAIN_KEY, [])
    assert cora.post("/api/images/look-again", json={"image_ids": [zed]}, headers=APP).status_code == 404
    assert cora.post(f"/api/images/{seen}/faces-found", headers=APP).status_code == 200
    assert cora.post(f"/api/images/{zed}/faces-found", headers=APP).status_code == 404
    face = con.execute("SELECT id FROM face WHERE image_id = ? AND person_id IS NOT NULL", (seen,)).fetchone()[0]
    zed_face = con.execute("SELECT id FROM face WHERE image_id = ?", (zed,)).fetchone()[0]
    assert cora.post(f"/api/faces/{face}/age-ok", headers=APP).status_code == 200
    assert cora.post(f"/api/faces/{zed_face}/age-ok", headers=APP).status_code == 404
