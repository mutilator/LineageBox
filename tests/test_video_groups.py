"""A video's faces that look like one person nobody has named, grouped on Name faces' card (people.video_groups): the
card shows the others ticked, every answer goes to the ticked ones, a member can't reach a video they don't see; and
recognition learns only from the clearest hand-named face of a person in each video."""
import re

import numpy as np
import pytest
from fastapi.testclient import TestClient

from lineagebox import access, people
from lineagebox.web import app as webapp
from lineagebox.web.routes import naming
from tests.conftest import LAN, rel
from tests.test_naming_queue import APP, card_face, face_row, family, member  # noqa: F401 (family is a fixture)
from tests.test_people import DIM, add_face, image, lib  # noqa: F401 (lib is a fixture)

BASIS = np.linalg.qr(np.random.default_rng(11).standard_normal((DIM, 8)))[0].T.astype(np.float32)  # e0..e7: unrelated


def mix(*parts):
    """A face embedding with chosen likeness: mix((0.45, 0), (0.893, 1)) is 0.45 like e0 and 0.893 like e1 (a unit
    vector, so those are its cosines to e0 and e1)."""
    v = sum(w * BASIS[i] for w, i in parts)
    return (v / np.linalg.norm(v)).astype(np.float32)


def row(i, emb, frame, quality=22.0):
    return {"id": i, "embedding": emb.tobytes(), "frame": frame, "quality": quality}


def test_groups_are_the_faces_most_like_one_clearer_face():
    anchor, turned = row(1, mix((1, 0)), 0, 30), row(2, mix((0.5, 0), (0.87, 1)), 1, 20)
    other = row(3, mix((1, 5)), 2, 25)
    assert people.video_groups([turned, other, anchor], []) == [[1, 2]]  # clearest first, whatever the order given
    # a face of the same frame is another person, however alike: never in the group, but the start of their own, which
    # their face on another frame then joins (rather than the first person's)
    twin = row(2, mix((0.5, 0), (0.87, 1)), 0, 20)
    assert people.video_groups([anchor, twin], []) == []
    assert people.video_groups([anchor, twin, row(4, mix((0.45, 0), (0.89, 1)), 3, 15)], []) == [[2, 4]]
    # a face joins the clearer one, not the other way round
    assert people.video_groups([row(1, mix((1, 0)), 0, 18), row(2, mix((0.5, 0), (0.87, 1)), 1, 30)], []) == [[2, 1]]


def test_a_face_most_like_a_named_face_joins_no_group():
    named = row(9, mix((1, 0)), 5)
    first = row(1, mix((1, 1)), 0, 30)
    near_both = row(2, mix((0.8, 0), (0.6, 1)), 1, 20)  # 0.8 like the named face, 0.6 like the clearer unnamed one
    assert people.video_groups([first, near_both], [named]) == []  # the named face wins: not swept into a group
    assert people.video_groups([first, near_both], []) == [[1, 2]]  # without it, they are one


def test_the_margin_over_the_next_face_is_kept():
    a, b = row(1, mix((1, 0)), 0, 30), row(2, mix((1, 1)), 1, 29)
    # 0.5 like the first, 0.45 like the second: not clear enough which, so it is a face of its own
    unsure = row(3, mix((0.5, 0), (0.45, 1), (0.74, 2)), 2, 20)
    assert people.video_groups([a, b, unsure], []) == []
    assert people.video_groups([a, unsure], []) == [[1, 3]]
    # under VIDEO_GROUP_SIMILARITY: not grouped at all
    assert people.video_groups([a, row(3, mix((0.35, 0), (0.94, 2)), 2, 20)], []) == []


# ---- the card ---------------------------------------------------------------------------------------------------------

@pytest.fixture
def video(lib):
    """A video with three faces of one person nobody has named: the clearest (q30), a turned one (q20) and a small one
    (q18), the last two 0.45 like the first and unlike each other (so naming the first names neither at once), and a
    stranger on a frame of their own."""
    con = lib
    vid = image(con, rel("Owen", "o0.jpg"))
    con.execute("UPDATE image SET media = 'video' WHERE id = ?", (vid,))

    def face(emb, frame, quality):
        return con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding, frame)
                              VALUES (?, 0, 0, 0.5, 1, 0.9, ?, ?, ?)""", (vid, quality, emb.tobytes(), frame)).lastrowid

    f = {"clear": face(mix((1, 0)), 0, 30), "turned": face(mix((0.45, 0), (0.893, 1)), 1, 20),
         "small": face(mix((0.45, 0), (0.893, 2)), 2, 18), "stranger": face(mix((1, 6)), 3, 25), "video": vid}
    con.commit()
    return f


def client(cfg):
    return TestClient(webapp.create_app(cfg), client=LAN)


def test_video_group_of_leaves_out_what_is_named_or_set_aside(video, lib):
    con = lib
    assert people.video_group_of(con, video["small"]) == [video["clear"], video["turned"], video["small"]]
    assert people.video_group_of(con, video["stranger"]) == [video["stranger"]]
    people.set_aside(con, [video["turned"]])
    assert people.video_group_of(con, video["small"]) == [video["clear"], video["small"]]
    people.name_faces(con, [video["clear"]], "Owen")  # named: the others are its own to be named after, not a group
    assert people.video_group_of(con, video["small"]) == [video["small"]]
    assert people.video_group_of(con, video["clear"]) == [video["clear"]]  # a named face has no group


def test_the_card_shows_the_others_ticked_and_leads_with_the_clearest(video, lib, cfg):
    con = lib
    con.execute("INSERT INTO face_question(face_id, account_id, asked_at) VALUES (?, NULL, '2026-01-02T10:00:00')",
                (video["small"],))
    con.commit()
    page = client(cfg).get("/people/name/next?only=asked").text
    assert card_face(page) == ("face", video["small"])  # someone asked about the small one: it stays the card's face
    ticks = re.findall(r'name="together" value="(\d+)" checked', page)
    assert sorted(map(int, ticks)) == sorted([video["clear"], video["turned"]])
    assert "2 more faces like this one in this video" in page and "Ignore every unnamed face in this video" in page
    assert f'data-url="/api/images/{video["video"]}/ignore-unnamed"' in page
    assert f'data-skip-face="{video["small"]},' in page  # Skip passes the whole group over
    # the other steps lead with the group's clearest look
    card = naming._face_card(access.Viewer(), con, con, video["small"], group=2)
    assert card["face"]["id"] == video["clear"] and sorted(card["more"]) == sorted([video["turned"], video["small"]])
    # a face tapped on its photo is that face alone
    assert "naming-more" not in client(cfg).get(f"/people/name/face/{video['small']}?one=1").text
    # a photo's face never has any
    photo = add_face(con, image(con, rel("Lucas", "l0.jpg")), mix((1, 0)))
    con.commit()
    assert "naming-more" not in client(cfg).get(f"/people/name/face/{photo}").text


def test_a_name_goes_to_the_ticked_faces_only_and_undo_takes_it_all_back(video, lib, cfg):
    con, c = lib, client(cfg)
    r = c.post(f"/api/faces/{video['clear']}/name", json={"name": "Owen", "together": [video["turned"]]},
               headers=APP)
    assert r.status_code == 200, r.text
    owen = r.json()["person_id"]
    assert face_row(con, video["clear"]) == (owen, "user") and face_row(con, video["turned"]) == (owen, "user")
    assert face_row(con, video["small"]) == (None, None)  # left unticked: stays, to come later on its own
    assert c.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert [face_row(con, video[k]) for k in ("clear", "turned", "small")] == [(None, None)] * 3


def test_an_answer_never_undoes_what_was_done_since(video, lib, cfg):
    """The card was opened before: one face was named another way, one set aside, by someone else meanwhile."""
    con, c = lib, client(cfg)
    baker = people.name_faces(con, [video["turned"]], "Baker")
    people.set_aside(con, [video["small"]])
    con.commit()
    r = c.post(f"/api/faces/{video['clear']}/yes", json={"person_id": people.name_faces(con, [], "Owen"),
                                                         "together": [video["turned"], video["small"]]}, headers=APP)
    assert r.status_code == 200, r.text
    assert face_row(con, video["turned"]) == (baker, "user")
    assert face_row(con, video["small"]) == (None, "rejected")
    assert face_row(con, video["clear"]) == (r.json()["person_id"], "user")


def test_yes_no_dont_know_and_not_a_face_cover_the_ticked_faces(video, lib, cfg):
    con, c = lib, client(cfg)
    owen = people.name_faces(con, [add_face(con, image(con, rel("Lucas", "l1.jpg")), mix((1, 0)))], "Owen")
    ids = [video["turned"], video["small"]]
    r = c.post(f"/api/faces/{video['clear']}/yes", json={"person_id": owen, "together": ids}, headers=APP)
    assert r.status_code == 200 and "2" not in r.json()["message"]
    assert {face_row(con, video[k]) for k in ("clear", "turned", "small")} == {(owen, "user")}
    assert c.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200

    r = c.post(f"/api/faces/{video['clear']}/no", json={"person_id": owen, "together": ids}, headers=APP)
    assert r.status_code == 200
    said = {x[0] for x in con.execute("SELECT face_id FROM face_not_person WHERE person_id = ?", (owen,))}
    assert said == {video["clear"], *ids}
    assert c.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert not con.execute("SELECT 1 FROM face_not_person WHERE person_id = ?", (owen,)).fetchone()

    r = c.post(f"/api/faces/{video['clear']}/skip", json={"together": [video["turned"]]}, headers=APP)
    assert r.status_code == 200
    r = c.post(f"/api/faces/{video['clear']}/not-a-face", json={"together": ids}, headers=APP)
    assert r.status_code == 200
    assert {face_row(con, video[k]) for k in ("clear", "turned", "small")} == {(None, "not_a_face")}
    assert c.post(f"/api/changes/{r.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert {face_row(con, video[k]) for k in ("clear", "turned", "small")} == {(None, None)}
    # without a body, as before
    assert c.post(f"/api/faces/{video['stranger']}/not-a-face", headers=APP).status_code == 200


def test_only_faces_of_the_same_video_can_go_along(video, lib, cfg):
    con, c = lib, client(cfg)
    elsewhere = add_face(con, image(con, rel("Lucas", "l2.jpg")), mix((1, 3)))
    con.commit()
    r = c.post(f"/api/faces/{video['clear']}/name", json={"name": "Owen", "together": [elsewhere]}, headers=APP)
    assert r.status_code == 400 and face_row(con, video["clear"]) == (None, None)
    r = c.post(f"/api/faces/{video['clear']}/name", json={"name": "Owen", "together": [999999]}, headers=APP)
    assert r.status_code == 404


def test_a_member_cant_pass_faces_from_a_video_they_dont_see(family, cfg, con):
    ph, cora = family["photos"], family["cora"]
    mine, zeds = ph["cora_bart.jpg"], ph["zed.jpg"]
    con.executemany("UPDATE image SET media = 'video' WHERE id = ?", [(mine,), (zeds,)])

    def face(image_id, emb, frame):
        return con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding, frame)
                              VALUES (?, 0, 0, 0.5, 1, 0.9, 25, ?, ?)""", (image_id, emb.tobytes(), frame)).lastrowid
    a, b = face(mine, mix((1, 0)), 0), face(mine, mix((0.45, 0), (0.893, 1)), 1)
    hidden = face(zeds, mix((1, 0)), 0)
    con.commit()
    c = member(cfg, con, cora)
    card = c.get(f"/people/name/face/{a}").text
    assert f'name="together" value="{b}"' in card and f'/face/{hidden}"' not in card
    r = c.post(f"/api/faces/{a}/name", json={"name": "Milo", "together": [hidden]}, headers=APP)
    assert r.status_code == 404 and face_row(con, a) == (None, None) and face_row(con, hidden) == (None, None)
    r = c.post(f"/api/faces/{a}/name", json={"name": "Milo", "together": [b]}, headers=APP)
    assert r.status_code == 200, r.text
    assert face_row(con, a)[0] == face_row(con, b)[0] is not None
    change = con.execute("SELECT summary, undo FROM change_log ORDER BY id DESC LIMIT 1").fetchone()
    assert change["summary"] == "Named 2 faces Milo" and str(b) in change["undo"]


# ---- what recognition learns from ---------------------------------------------------------------------------------------

def test_recognition_learns_from_the_clearest_hand_named_face_of_a_person_in_a_video(lib):
    con = lib
    vid, vid2 = image(con, rel("Owen", "o1.jpg")), image(con, rel("Owen", "o2.jpg"))
    con.executemany("UPDATE image SET media = 'video' WHERE id = ?", [(vid,), (vid2,)])

    def vface(emb, frame, quality, video=vid):
        return con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding, frame)
                              VALUES (?, 0, 0, 0.5, 1, 0.9, ?, ?, ?)""", (video, quality, emb.tobytes(),
                                                                           frame)).lastrowid

    blurry, clear = vface(mix((0.3, 0), (0.95, 3)), 0, 16), vface(mix((1, 0)), 1, 30)
    tied_1, tied_2 = vface(mix((1, 4)), 0, 20, vid2), vface(mix((1, 4)) * 0.99, 1, 20, vid2)
    photos = [add_face(con, image(con, rel("Lucas", f"l{i}.jpg")), mix((1, 0), (0.1, 5))) for i in (0, 1)]
    con.commit()
    con.execute("INSERT INTO person(id, name) VALUES (1, 'Owen')")
    for faces in ([blurry, clear], [tied_1, tied_2]):
        con.executemany("""UPDATE face SET person_id = 1, assigned_by = 'user' WHERE id = ?""", [(f,) for f in faces])
    con.executemany("UPDATE face SET person_id = 1, assigned_by = 'user' WHERE id = ?", [(f,) for f in photos])
    con.commit()
    who, K, theirs = people._hand_named_faces(con)
    assert who == [1] and len(K) == 4 and len(K[theirs[0]]) == 4  # the clearest in each video, both photos' faces
    wanted = {clear, tied_1, *photos}
    taught = {r[0] for r in con.execute(f"SELECT id FROM {people._TEACHING}")}
    assert taught == wanted  # equal clearness: the lowest id

    # the blurry face itself is not among the examples: nothing taught is like it
    assert (K @ mix((0.3, 0), (0.95, 3))).max() < 0.9
    # the cache follows what is named by hand: a clearer face in the second video takes over from its first
    more = vface(mix((1, 7)), 4, 25, vid2)
    con.execute("UPDATE face SET person_id = 1, assigned_by = 'user' WHERE id = ?", (more,))
    con.commit()
    assert len(people._hand_named_faces(con)[1]) == 4
    assert not np.array_equal(K, people._hand_named_faces(con)[1])  # read again, not the kept ones
    assert {r[0] for r in con.execute(f"SELECT id FROM {people._TEACHING}")} == {clear, more, *photos}
    # and a photo's second face of the person still teaches, however blurry
    blurry_photo = add_face(con, image(con, rel("Lucas", "l3.jpg")), mix((1, 2)), quality=16.0)
    con.execute("UPDATE face SET person_id = 1, assigned_by = 'user' WHERE id = ?", (blurry_photo,))
    con.commit()
    assert len(people._hand_named_faces(con)[1]) == 5
