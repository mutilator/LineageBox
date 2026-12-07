"""Ignoring the unnamed faces of a photo or video in one click: only faces nobody named or set aside, who may do it,
Undo, and where the buttons show."""
from fastapi.testclient import TestClient

from lineagebox import people
from lineagebox.web import app as webapp
from tests.conftest import LAN, rel
from tests.test_naming_queue import APP, family, face_row, member  # noqa: F401 (family is a fixture)
from tests.test_people import A, B, add_face, image, lib, like  # noqa: F401 (lib is a fixture)


def video_with_faces(con, name="o0.jpg"):
    """A video (a picture turned into one) with Owen named by hand, one recognized, one set aside, one not a face and
    three nobody has looked at, one of them too small to be usable."""
    vid = image(con, rel("Owen", name))
    other = image(con, rel("Owen", "o1.jpg"))
    con.execute("UPDATE image SET media = 'video' WHERE id = ?", (vid,))
    owen = people.name_faces(con, [add_face(con, other, like(A))], "Owen")
    f = {"user": add_face(con, vid, like(A), x=0.0), "auto": add_face(con, vid, like(A), x=0.1),
         "rejected": add_face(con, vid, like(B), x=0.2), "not_a_face": add_face(con, vid, like(B), x=0.3),
         "u1": add_face(con, vid, like(B), x=0.4), "u2": add_face(con, vid, like(B), x=0.5),
         "tiny": add_face(con, vid, like(B), quality=3.0, x=0.6)}
    con.execute("UPDATE face SET frame = 0, person_id = ?, assigned_by = 'user' WHERE id = ?", (owen, f["user"]))
    con.execute("UPDATE face SET frame = 1, person_id = ?, assigned_by = 'auto' WHERE id = ?", (owen, f["auto"]))
    con.execute("UPDATE face SET frame = 2, assigned_by = 'rejected' WHERE id = ?", (f["rejected"],))
    con.execute("UPDATE face SET frame = 3, assigned_by = 'not_a_face' WHERE id = ?", (f["not_a_face"],))
    con.execute("UPDATE face SET frame = 4 WHERE id IN (?, ?, ?)", (f["u1"], f["u2"], f["tiny"]))
    con.commit()
    return vid, f, owen


def test_only_unnamed_faces_are_set_aside_and_undo_puts_them_back(lib, cfg):
    con = lib
    vid, f, owen = video_with_faces(con)
    assert people.unnamed_faces(con, vid) == [f["u1"], f["u2"], f["tiny"]]
    before = {k: face_row(con, v) for k, v in f.items()}
    client = TestClient(webapp.create_app(cfg), client=LAN)
    r = client.post(f"/api/images/{vid}/ignore-unnamed", headers=APP)
    assert r.status_code == 200 and r.json()["faces"] == 3 and r.json()["undo"]
    for k in ("user", "auto", "rejected", "not_a_face"):
        assert face_row(con, f[k]) == before[k], k
    for k in ("u1", "u2", "tiny"):
        assert face_row(con, f[k]) == (None, "rejected"), k
    assert people.unnamed_faces(con, vid) == []
    summary = con.execute("SELECT summary FROM change_log ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert summary == "Ignored 3 faces in a video"
    again = client.post(f"/api/images/{vid}/ignore-unnamed", headers=APP).json()
    assert again["faces"] == 0 and not again["undo"]
    assert client.post(f"/api/changes/{r.json()['undo']}/undo", headers=APP).status_code == 200
    assert {k: face_row(con, v) for k, v in f.items()} == before
    assert client.post("/api/images/999999/ignore-unnamed", headers=APP).status_code == 404
    assert client.post(f"/api/images/{vid}/ignore-unnamed").status_code in (400, 403)  # only from the app


def test_the_buttons_show_for_a_video_with_unnamed_faces_only(lib, cfg):
    con = lib
    vid, f, owen = video_with_faces(con)
    photo = image(con, rel("Owen", "o2.jpg"))
    add_face(con, photo, like(B))
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get(f"/image/{vid}").text
    assert f"/api/images/{vid}/ignore-unnamed" in page and "Ignore the 3 unnamed faces" in page
    assert f"/api/images/{photo}/ignore-unnamed" not in client.get(f"/image/{photo}").text
    # Confirm faces: the video's row has it (two people named in it), the photo's would not
    people.name_faces(con, [add_face(con, vid, like(B), x=0.7)], "Lucas")
    con.execute("UPDATE face SET frame = 5 WHERE image_id = ? AND frame IS NULL", (vid,))
    con.commit()
    rows, _ = people.to_finish(con)
    assert [r["id"] for r in rows] == [vid]
    text = client.get("/cleanup/faces?show=finish").text
    assert f"/api/images/{vid}/ignore-unnamed" in text and f'data-remove="#fin{vid}"' in text
    assert "Ignore every unnamed face in this video" in text  # no count: this list leaves out the unusable ones
    client.post(f"/api/images/{vid}/ignore-unnamed", headers=APP)
    assert f"/api/images/{vid}/ignore-unnamed" not in client.get(f"/image/{vid}").text
    add_face(con, vid, like(B), x=0.9)
    con.commit()
    assert ">Ignore the unnamed face<" in client.get(f"/image/{vid}").text  # one: not "the 1 unnamed faces"
    client.post(f"/api/images/{vid}/ignore-unnamed", headers=APP)
    con.execute("UPDATE image SET media = 'photo' WHERE id = ?", (vid,))
    add_face(con, vid, like(B), x=0.8)
    con.commit()
    assert f"/api/images/{vid}/ignore-unnamed" not in client.get("/cleanup/faces?show=finish").text


def test_a_member_ignores_faces_in_a_video_they_see_and_not_in_one_they_dont(family, cfg, con):
    ph = family["photos"]
    seen, hidden = ph["cora_bart.jpg"], ph["zed.jpg"]
    con.execute("UPDATE image SET media = 'video' WHERE id IN (?, ?)", (seen, hidden))
    con.execute("UPDATE face SET frame = 0 WHERE image_id IN (?, ?)", (seen, hidden))
    con.commit()
    mine, theirs = people.unnamed_faces(con, seen), people.unnamed_faces(con, hidden)
    assert mine and theirs
    cora = member(cfg, con, family["cora"])
    r = cora.post(f"/api/images/{hidden}/ignore-unnamed", headers=APP)
    assert r.status_code == 404 and people.unnamed_faces(con, hidden) == theirs
    r = cora.post(f"/api/images/{seen}/ignore-unnamed", headers=APP)
    assert r.status_code == 200 and r.json()["faces"] == len(mine)
    assert people.unnamed_faces(con, seen) == []
    change = con.execute("SELECT account_id FROM change_log ORDER BY id DESC LIMIT 1").fetchone()
    assert change["account_id"] == family["cora"]["id"]
    assert cora.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert people.unnamed_faces(con, seen) == mine
