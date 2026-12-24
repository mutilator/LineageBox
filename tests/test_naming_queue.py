"""People → Name faces: one face at a time, in the queue's order (asked about, looks like someone, recognized, groups),
the answers (yes, no, a name, skip, don't know), Check faces' yes, and a member's queue holding nothing from outside
their part of the family."""
import dataclasses
import json
import re

import pytest
from fastapi.testclient import TestClient

from lineagebox import accounts, catalog, faces, people, settings, worker
from lineagebox.web import app as webapp
from lineagebox.web.routes.naming import STEPS
from lineagebox.web.site import Site
from tests import family_fixture as fx
from tests.conftest import LAN, rel
from tests.test_people import RNG, DIM, A, B, add_face, image, lib, like, unit  # noqa: F401 (lib is a fixture)

APP = {"X-Requested-With": "lineagebox"}
C = unit(RNG.standard_normal(DIM))  # a third person, nobody named yet


def face_row(con, f):
    return tuple(con.execute("SELECT person_id, assigned_by FROM face WHERE id = ?", (f,)).fetchone())


def card_face(html):
    """The face a card is about, or the group."""
    m = re.search(r'class="naming-card[^"]*" data-(face|group)="(\d+)"', html)
    return (m.group(1), int(m.group(2))) if m else None


@pytest.fixture
def queue(lib, cfg):
    """Owen and Lucas named by hand on three photos each; a face someone asked about, one beside Lucas that looks like
    Owen, one recognized as Owen, and a group of four faces of someone else."""
    con = lib
    o = [image(con, rel("Owen", f"o{i}.jpg")) for i in range(6)]
    lu = [image(con, rel("Lucas", f"l{i}.jpg")) for i in range(6)]
    owen = people.name_faces(con, [add_face(con, i, like(A)) for i in o[:3]], "Owen")
    lucas = people.name_faces(con, [add_face(con, i, like(B)) for i in lu[:3]], "Lucas")
    asked = add_face(con, o[3], unit(RNG.standard_normal(DIM)))  # like nobody
    con.execute("INSERT INTO face_question(face_id, account_id, asked_at) VALUES (?, NULL, '2026-01-02T10:00:00')",
                (asked,))
    brother = add_face(con, lu[0], unit(A + 1.1 * B), x=0.5)  # beside Lucas: suggested as Owen
    recognized = add_face(con, o[4], like(A))
    group = [add_face(con, i, like(C), x=0.5) for i in (lu[3], lu[4], lu[5], o[5])]
    con.commit()
    assert people.identify(con) == 1 and face_row(con, recognized) == (owen, "auto")
    con.executemany("UPDATE face SET cluster_id = 5 WHERE id = ?", [(f,) for f in group])
    con.commit()
    return {"con": con, "owen": owen, "lucas": lucas, "asked": asked, "brother": brother, "recognized": recognized,
            "group": group, "o": o, "lu": lu}


def test_one_face_at_a_time_in_order(queue, cfg):
    q, con = queue, queue["con"]
    client = TestClient(webapp.create_app(cfg), client=LAN)
    assert 'href="/people/name"' in client.get("/people").text  # reached from People

    page = client.get("/people/name").text
    for step, n in (("All", 4), ("Asked about", 1), ("Looks like someone", 1), ("Recognized, to check", 1),
                    ("Groups to name", 1)):
        assert re.search(rf">{step} <span>{n}</span>", page), step
    # 1. the face someone asked about, which looks like nobody: a box for who it is, Don't know, Skip
    assert card_face(page) == ("face", q["asked"]) and "Who is this?" in page and "Someone asked" in page
    assert f'data-url="/api/faces/{q["asked"]}/name"' in page and f'data-url="/api/faces/{q["asked"]}/skip"' in page
    assert f'src="/face/{q["asked"]}"' in page and 'class="naming-box"' in page  # the face, and on its photo
    for key in ("n", "d", "s"):
        assert f'data-key="{key}"' in page, key
    assert f'href="/people/name?only=&amp;skip={q["asked"]}&amp;skip_groups="' in page  # Skip without the script

    # 2. Skip: the face beside Lucas, suggested as Owen
    skipped = f"skip={q['asked']}"
    card = client.get(f"/people/name/next?{skipped}").text
    assert card_face(card) == ("face", q["brother"]) and "Is this" in card and ">Owen</a>?" in card
    assert "isn't named in this photo yet" in card and "With Lucas" in card
    assert 'data-key="y"' in card and 'data-key="n"' in card and "<html" not in card  # a card, not a page
    yes = client.post(f"/api/faces/{q['brother']}/yes", json={"person_id": q["owen"]})
    assert yes.status_code == 403  # only from the site's own scripts
    yes = client.post(f"/api/faces/{q['brother']}/yes", json={"person_id": q["owen"]}, headers=APP)
    assert yes.status_code == 200 and yes.json()["message"] == "Named Owen."
    assert face_row(con, q["brother"]) == (q["owen"], "user")

    # 3. the face recognized automatically, least certain first; No takes the name off, and nobody else is close
    card = client.get(f"/people/name/next?{skipped}").text
    assert card_face(card) == ("face", q["recognized"]) and "Recognized automatically" in card
    assert f'data-again="/people/name/face/{q["recognized"]}"' in card
    no = client.post(f"/api/faces/{q['recognized']}/no", json={"person_id": q["owen"]}, headers=APP)
    assert no.status_code == 200 and "Not Owen" in no.json()["message"]
    assert face_row(con, q["recognized"]) == (None, None)
    assert [r[0] for r in con.execute("SELECT person_id FROM face_not_person WHERE face_id = ?",
                                      (q["recognized"],))] == [q["owen"]]
    again = client.get(f"/people/name/face/{q['recognized']}").text
    assert card_face(again) == ("face", q["recognized"]) and "Who is this?" in again and "Is this" not in again
    assert people.identify(con, [q["recognized"]]) == 0  # nor recognized as him again

    # 4. the group: its faces, a name box
    card = client.get(f"/people/name/next?skip={q['asked']},{q['recognized']}").text
    assert card_face(card) == ("group", 5) and re.search(r"4 faces\s+in 4 photos", card)
    url = re.search(r'data-url="(/api/clusters/5/name\?[^"]+)"', card).group(1).replace("&amp;", "&")
    named = client.post(url, json={"name": "Cleo"}, headers=APP)
    assert named.status_code == 200
    assert {face_row(con, f) for f in q["group"]} == {(named.json()["person_id"], "user")}

    # nothing left but what was skipped
    card = client.get(f"/people/name/next?skip={q['asked']},{q['recognized']}").text
    assert card_face(card) is None and "the ones you skipped" in card
    # Don't know: never asked of them again (without accounts, the question is taken off)
    assert client.post(f"/api/faces/{q['asked']}/skip", headers=APP).status_code == 200
    assert card_face(client.get("/people/name/next").text) is None


def test_one_step_only_and_the_kept_queue(queue, cfg):
    q, con = queue, queue["con"]
    client = TestClient(webapp.create_app(cfg), client=LAN)
    assert card_face(client.get("/people/name?only=groups").text) == ("group", 5)
    assert card_face(client.get("/people/name?only=recognized").text) == ("face", q["recognized"])
    # answered elsewhere (on the photo's page, by the worker): left out of the kept queue as it is walked
    people.name_faces(con, [q["recognized"]], "Owen")
    assert card_face(client.get("/people/name/next?only=recognized").text) is None
    con.execute("UPDATE face SET cluster_id = NULL WHERE cluster_id = 5")
    con.commit()
    assert card_face(client.get("/people/name/next?only=groups").text) is None
    assert card_face(client.get("/people/name/next?only=nonsense").text) == ("face", q["asked"])  # all of them


@pytest.mark.parametrize("step", ["groups", "recognized", "suggested"])
def test_an_undone_answer_is_asked_about_again(queue, cfg, step):
    q = queue
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = lambda: client.get(f"/people/name?only={step}").text
    count = lambda html: int(re.search(rf">{STEPS[step]} <span>(\d+)</span>", html).group(1))
    asked = card_face(page())
    assert count(page()) == 1
    url, body = {"groups": (f"/api/clusters/5/name?{'&'.join(f'face={f}' for f in q['group'])}", {"name": "Cloe"}),
                 "recognized": (f"/api/faces/{q['recognized']}/yes", {"person_id": q["owen"]}),
                 "suggested": (f"/api/faces/{q['brother']}/yes", {"person_id": q["owen"]})}[step]
    answer = client.post(url, json=body, headers=APP)
    assert answer.status_code == 200
    card = client.get(f"/people/name/next?only={step}").text
    assert card_face(card) is None and count(page()) == 0
    assert f"""data-naming-left='{{"{step}": 0}}'""" in card  # app.js puts it on the step's button
    assert client.post(f"/api/changes/{answer.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert asked is not None and card_face(client.get(f"/people/name/next?only={step}").text) == asked
    assert card_face(page()) == asked and count(page()) == 1


@pytest.mark.parametrize("big", [False, True])
@pytest.mark.parametrize("step, answer", [("groups", "name"), ("recognized", "yes"), ("recognized", "no"),
                                          ("suggested", "yes"), ("suggested", "no"), ("suggested", "reject"),
                                          ("suggested", "not-a-face")])
def test_an_answer_undone_after_the_queue_was_listed_again_is_asked_about_again(queue, cfg, monkeypatch, step, answer,
                                                                                big):
    """The lists kept a while were made after the answer, and lack its face: undoing it has them made again, on a big
    library too, where who the faces may be is what the worker worked out without it."""
    q, con = queue, queue["con"]
    asked = {"groups": ("group", 5), "recognized": ("face", q["recognized"]), "suggested": ("face", q["brother"])}[step]
    site = lambda: TestClient(webapp.create_app(cfg), client=LAN)
    card = lambda client: card_face(client.get(f"/people/name/next?only={step}").text)
    assert card(site()) == asked
    url, body = {"name": (f"/api/clusters/5/name?{'&'.join(f'face={f}' for f in q['group'])}", {"name": "Cloe"}),
                 "yes": (f"/api/faces/{asked[1]}/yes", {"person_id": q["owen"]}),
                 "no": (f"/api/faces/{asked[1]}/no", {"person_id": q["owen"]})}.get(
                     answer, (f"/api/faces/{asked[1]}/{answer}", None))
    said = site().post(url, json=body, headers=APP)
    assert said.status_code == 200
    people.keep_beside(con)
    if big:  # too many faces to compare them all while someone waits, but not to compare one
        monkeypatch.setattr(people, "BESIDE_AT_ONCE", 10)
        monkeypatch.setattr(Site, "later", lambda *work: None)  # what the site does behind the page isn't done yet
    client = site()
    assert card(client) is None
    assert client.post(f"/api/changes/{said.json()['undo']}/undo-own", headers=APP).status_code == 200
    assert card(client) == asked
    assert card_face(client.get("/people/name?only=" + step).text) == asked


def test_who_the_faces_may_be_follows_the_photos(queue, cfg):
    """A photo that is there again, or whose date was put right, has its faces suggested though no face was named."""
    q, con = queue, queue["con"]
    likely = lambda: [(face, pid) for face, pid, *_ in people.keep_beside(con)]
    photo, both = q["lu"][0], [(q["brother"], q["owen"])]
    assert likely() == both
    for change, back in (("UPDATE file SET missing = 1 WHERE image_id = ?", "UPDATE file SET missing = 0 WHERE image_id = ?"),
                         ("UPDATE image SET taken_at = '1980-01-01', taken_at_source = 'exif' WHERE id = ?",
                          "UPDATE image SET taken_at = '2010-01-01' WHERE id = ?")):
        con.execute("DELETE FROM event")
        con.execute("INSERT INTO event(person_id, tag, date, sort_date) VALUES (?, 'BIRT', '2000', '2000')", (q["owen"],))
        con.execute(change, (photo,))
        assert likely() == []
        con.execute(back, (photo,))
        assert likely() == both


def test_two_faces_of_one_photo_are_never_both_suggested_as_one_person(queue, cfg, monkeypatch):
    """The likelier of the two was set aside when they were compared, and is back: yes to every sure face would else
    name both of them."""
    q, con = queue, queue["con"]
    people.set_aside(con, [q["brother"]])
    twin = add_face(con, q["lu"][0], unit(A + 1.2 * B), x=0.2)
    con.commit()
    assert [f[0] for f in people.keep_beside(con)] == [twin]
    monkeypatch.setattr(people, "BESIDE_AT_ONCE", 10)
    con.execute("UPDATE face SET assigned_by = NULL WHERE id = ?", (q["brother"],))
    con.commit()
    likely, current = people.kept_beside(con)
    assert {f[0] for f in likely} == {twin, q["brother"]} and not current
    assert [[f["id"] for f in g["faces"]] for g in people.together(con, likely)] == [[q["brother"]]]


def test_who_the_faces_beside_people_named_may_be_is_kept_ready(queue, cfg, monkeypatch):
    """Comparing them with every face named takes a while on a big library: the worker keeps the answer, and nobody
    waits for it again. What was said since is left out of it, and it is brought up to date behind the page."""
    q, con = queue, queue["con"]
    monkeypatch.setattr(worker, "detect", lambda *a, **k: faces.FaceStats())  # without the face models
    worker.run_once(con, dataclasses.replace(cfg, describe_enabled=False))  # nor Ollama
    compared, likely = [], people.likely_beside
    monkeypatch.setattr(people, "likely_beside", lambda c: compared.append(1) or likely(c))
    monkeypatch.setattr(people, "BESIDE_AT_ONCE", 0)  # a big library
    suggested = lambda site: card_face(site.get("/people/name?only=suggested").text)
    app = webapp.create_app(cfg)
    client = TestClient(app, client=LAN)
    assert suggested(client) == ("face", q["brother"])
    assert people.keep_beside(con) and compared == []  # nothing changed: kept as it is

    # Owen named by hand in that photo: the face beside him can't be him too, at once
    him = add_face(con, q["lu"][0], like(A), x=0.8)
    con.commit()
    client.post(f"/api/faces/{him}/name", json={"name": "Owen", "name_id": q["owen"]}, headers=APP)
    assert suggested(client) is None

    # what is behind is shown as it is, less what no longer holds, and brought up to date for the next look
    newer = add_face(con, q["lu"][1], like(A), x=0.5)
    con.commit()
    app = webapp.create_app(cfg)
    client = TestClient(app, client=LAN)
    assert suggested(client) is None
    app.state.site.settle()
    add_face(con, q["lu"][2], unit(A + 1.1 * B), x=0.5)
    con.commit()
    assert compared == [1] and suggested(client) == ("face", newer)
    app.state.site.settle()
    assert compared == [1]  # not again after every answer: every few minutes at most


def test_yes_and_no_keep_what_people_said(queue, cfg):
    q, con = queue, queue["con"]
    client = TestClient(webapp.create_app(cfg), client=LAN)
    lucas_face = con.execute("SELECT id FROM face WHERE person_id = ? LIMIT 1", (q["lucas"],)).fetchone()[0]
    # a face named by hand as someone else since the card was shown keeps that name
    r = client.post(f"/api/faces/{lucas_face}/yes", json={"person_id": q["owen"]}, headers=APP)
    assert r.status_code == 409 and "Fix" in r.json()["detail"]
    assert face_row(con, lucas_face) == (q["lucas"], "user")
    people.set_aside(con, [q["asked"]], "not_a_face")
    assert client.post(f"/api/faces/{q['asked']}/yes", json={"person_id": q["owen"]}, headers=APP).status_code == 409
    assert client.post("/api/faces/99999/yes", json={"person_id": q["owen"]}, headers=APP).status_code == 404
    assert client.post(f"/api/faces/{q['brother']}/yes", json={"person_id": 99999}, headers=APP).status_code == 404
    # yes to someone it was said not to be: them after all; yes again: as it was
    people.not_this_person(con, q["owen"], [q["brother"]])
    assert client.post(f"/api/faces/{q['brother']}/yes", json={"person_id": q["owen"]}, headers=APP).status_code == 200
    assert face_row(con, q["brother"]) == (q["owen"], "user")
    assert con.execute("SELECT count(*) FROM face_not_person WHERE face_id = ?", (q["brother"],)).fetchone()[0] == 0
    assert people.is_them(con, q["owen"], [q["brother"]]) == [q["brother"]]
    # no to someone else than the face's name: noted, and the name stays
    assert client.post(f"/api/faces/{lucas_face}/no", json={"person_id": q["owen"]}, headers=APP).status_code == 200
    assert face_row(con, lucas_face) == (q["lucas"], "user")


def test_who_says_what_to_ask_about_a_face(queue, cfg):
    """For a page that asks about a face tapped on its photo: as JSON, or as a card of its own."""
    q = queue
    client = TestClient(webapp.create_app(cfg), client=LAN)
    who = client.get(f"/api/faces/{q['brother']}/who").json()
    assert who["named"] is None and who["suggest"]["person_id"] == q["owen"] and who["suggest"]["name"] == "Owen"
    assert who["suggest"]["face"] and who["photo"]["src"].startswith("/p/") and len(who["box"]) == 4
    assert who["card"] == f"/people/name/face/{q['brother']}?one=1" and who["asked"] is False
    who = client.get(f"/api/faces/{q['recognized']}/who").json()
    assert who["named"] == {"person_id": q["owen"], "name": "Owen", "by": "auto", "sure": 0.98}
    assert who["suggest"] is None
    who = client.get(f"/api/faces/{q['asked']}/who").json()
    assert who["named"] is None and who["suggest"] is None and who["asked"] is True
    assert client.get("/api/faces/99999/who").status_code == 404
    card = client.get(f"/people/name/face/{q['brother']}?one=1").text
    assert card_face(card) == ("face", q["brother"]) and "naming-steps" not in card
    assert '<button type="button" data-answer="skip" data-key="s"' in card  # no link on to the queue


def test_check_faces_says_yes(queue, cfg):
    q, con = queue, queue["con"]
    more = add_face(con, q["o"][5], like(A), x=0.1)
    con.commit()
    assert people.identify(con, [more]) == 1
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get(f"/person/{q['owen']}/faces").text
    assert f'data-yes-faces="/api/people/{q["owen"]}/yes"' in page
    assert f'data-api="/api/faces/{q["recognized"]}/yes"' in page and f'data-api="/api/faces/{more}/not"' in page
    url = f"/api/people/{q['owen']}/yes"
    assert client.post(url, json={"yes": [q["recognized"]]}).status_code == 403
    assert client.post(url, json={"yes": [99999]}, headers=APP).status_code == 404
    r = client.post(url, json={"yes": [q["recognized"], more]}, headers=APP)
    assert r.status_code == 200 and r.json()["named"] == 2 and "2 faces confirmed as Owen" in r.json()["message"]
    assert face_row(con, q["recognized"]) == face_row(con, more) == (q["owen"], "user")
    assert "Recognized automatically" not in client.get(f"/person/{q['owen']}/faces").text


def test_people_without_a_named_face_show_a_photo_or_their_initial(queue, cfg):
    q, con = queue, queue["con"]
    added = people.person_id(con, "Nana Miller")
    con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-01-01')",
                (q["lu"][5], added))
    con.commit()
    row = next(p for p in catalog.people(con) if p["id"] == added)
    sha = catalog.image(con, q["lu"][5])["sha256"]
    assert row["cover_face"] is None and row["cover_photo"] == sha
    assert next(p for p in catalog.people(con) if p["id"] == q["owen"])["cover_photo"] is None
    page = TestClient(webapp.create_app(cfg), client=LAN).get("/people").text
    assert "/face/None" not in page and f'src="/t/{sha}"' in page


# ---- a member -------------------------------------------------------------------------------------------------------

@pytest.fixture
def family(con, cfg, library):
    fam = fx.build(con, cfg, library)
    p, ph = fam["people"], fam["photos"]
    fx.account(con, p["Sam"], "sam@example.com", "admin")
    fam["cora"] = fx.account(con, p["Cora"], "cora@example.com")
    hank = con.execute("SELECT embedding FROM face WHERE person_id = ?", (p["Hank"],)).fetchone()[0]
    rex = con.execute("SELECT embedding FROM face WHERE person_id = ?", (p["Rex"],)).fetchone()[0]

    def face(photo, emb, x, **how):
        cols = ", ".join(how)
        return con.execute(f"""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding
                                                {', ' + cols if how else ''})
                               VALUES (?, ?, 0.1, ?, 0.5, 0.9, 25, ? {', ?' * len(how)})""",
                           (ph[photo], x, x + 0.1, emb, *how.values())).lastrowid

    fam["new"] = {
        # beside Cora and Bart: plainly Hank, whom Cora doesn't see (his photo with Sam she does)
        "like_hank": face("cora_bart.jpg", hank, 0.85),
        # Zed's photo, which Cora doesn't see: asked about, recognized as Zed, and in a group
        "zed_asked": face("zed.jpg", fx.unit(500).tobytes(), 0.7),
        "zed_auto": face("zed.jpg", fx.unit(501).tobytes(), 0.8, person_id=p["Zed"], assigned_by="auto",
                         assign_score=0.6),
        "zed_grouped": face("zed.jpg", fx.unit(502).tobytes(), 0.9, cluster_id=9),
        # recognized as Hank in the photo of him with Sam, which she sees: his name is not hers to check
        "hank_auto": face("hank_sam.jpg", hank, 0.85, person_id=p["Hank"], assigned_by="auto", assign_score=0.55),
        # Cora's own: one asked about, and one in the group
        "asked": face("cora_bart.jpg", fx.unit(503).tobytes(), 0.95),
        "grouped": face("rex.jpg", rex, 0.6, cluster_id=9),
    }
    for f in ("zed_asked", "asked"):
        con.execute("INSERT INTO face_question(face_id, account_id, asked_at) VALUES (?, NULL, '2026-01-01T09:00')",
                    (fam["new"][f],))
    con.commit()
    settings.save(con, cfg, {"accounts_enabled": True})
    return fam


def member(cfg, con, account):
    c = TestClient(webapp.create_app(cfg), client=LAN, follow_redirects=False)
    c.cookies.set(accounts.COOKIE, accounts.new_session(con, account["id"], 30))
    return c


def test_a_photo_a_member_no_longer_sees_leaves_the_queue_kept_for_them(family, cfg, con):
    """The lists are kept a few minutes: what they may see is asked each time."""
    fam = family
    bart = con.execute("SELECT embedding FROM face WHERE person_id = ?", (fam["people"]["Bart"],)).fetchone()[0]
    photo = fam["photos"]["rex.jpg"]
    face = con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding)
                          VALUES (?, 0.5, 0.1, 0.9, 0.6, 0.9, 25, ?)""", (photo, bart)).lastrowid
    con.commit()
    c = member(cfg, con, fam["cora"])
    assert card_face(c.get("/people/name?only=suggested").text) == ("face", face)
    assert f"/face/{face}" in c.get("/cleanup/faces?show=together").text
    admin = TestClient(c.app, client=LAN)
    sam = con.execute("SELECT id FROM account WHERE role = 'admin'").fetchone()[0]
    admin.cookies.set(accounts.COOKIE, accounts.new_session(con, sam, 30))
    assert admin.post(f"/api/images/{photo}/hidden", json={"hidden": True}, headers=APP).status_code == 200
    assert card_face(c.get("/people/name?only=suggested").text) is None
    assert f"/face/{face}" not in c.get("/cleanup/faces?show=together").text
    said = c.post("/api/faces/sure-yes", json={"step": "suggested", "at_least": 50}, headers=APP)
    assert "No faces" in said.json()["message"] and face_row(con, face) == (None, None)


def test_a_members_queue_holds_only_their_part_of_the_family(family, cfg, con):
    p, new = family["people"], family["new"]
    v = __import__("lineagebox.access", fromlist=["compute"]).compute(con, family["cora"])
    hidden_names = [n for n in fx.PEOPLE if n not in fx.SEES["Cora"]]
    hidden_faces = [r[0] for r in con.execute("SELECT id FROM face") if not v.sees_image(
        con.execute("SELECT image_id FROM face WHERE id = ?", (r[0],)).fetchone()[0])]
    hidden_faces += [new["hank_auto"]]  # in a photo she sees, but named as someone she doesn't
    c = member(cfg, con, family["cora"])
    shown, skip, groups, pages = [], [], [], []
    page = c.get("/people/name").text
    pages.append(page)
    while (found := card_face(page)) is not None:
        shown.append(found)
        (groups if found[0] == "group" else skip).append(found[1])
        page = c.get(f"/people/name/next?skip={','.join(map(str, skip))}&skip_groups={','.join(map(str, groups))}").text
        pages.append(page)
        assert len(shown) < 20
    assert ("face", new["asked"]) in shown and ("group", 9) in shown
    assert ("face", family["faces"]["rex.jpg"][0]) in shown  # Rex, recognized automatically: hers to check
    for kind, i in shown:
        assert kind == "group" or i not in hidden_faces, i
    for text in pages:
        for name in hidden_names:
            assert not re.search(rf"\b{name}\b", text), name
        for f in hidden_faces:
            assert f"/face/{f}\"" not in text and f"/api/faces/{f}/" not in text, f
    # the face that is plainly Hank is asked as "who is this?", Hank never suggested
    card = c.get(f"/people/name/face/{new['like_hank']}").text
    assert "Who is this?" in card and "Hank" not in card
    who = c.get(f"/api/faces/{new['hank_auto']}/who")
    assert who.status_code == 200 and who.json()["named"] == {"outside": True} and "Hank" not in who.text
    # the group shows only her faces of it
    card = c.get("/people/name/next?only=groups").text
    assert f'/face/{new["grouped"]}"' in card and f'/face/{new["zed_grouped"]}"' not in card

    # her answers: refused outside her part of the family, tracked inside it
    for url, body, status in ((f"/api/faces/{new['zed_auto']}/yes", {"person_id": p["Cora"]}, 404),
                              (f"/api/faces/{new['zed_auto']}/no", {"person_id": p["Zed"]}, 404),
                              (f"/api/faces/{new['hank_auto']}/no", {"person_id": p["Hank"]}, 403),
                              (f"/api/faces/{new['like_hank']}/yes", {"person_id": p["Hank"]}, 404),
                              (f"/api/people/{p['Hank']}/yes", {"yes": [new["hank_auto"]]}, 404),
                              (f"/api/people/{p['Cora']}/yes", {"yes": [new["zed_auto"]]}, 404)):
        r = c.post(url, json=body, headers=APP)
        assert r.status_code == status, (url, r.status_code, r.text)
    assert face_row(con, new["zed_auto"]) == (p["Zed"], "auto") and face_row(con, new["hank_auto"]) == (p["Hank"],
                                                                                                         "auto")
    rex_face = family["faces"]["rex.jpg"][0]
    r = c.post(f"/api/faces/{rex_face}/yes", json={"person_id": p["Rex"]}, headers=APP)
    assert r.status_code == 200 and r.json()["undo"]
    named = con.execute("SELECT person_id, assigned_by, named_by FROM face WHERE id = ?", (rex_face,)).fetchone()
    assert tuple(named) == (p["Rex"], "user", family["cora"]["id"])
    change = con.execute("SELECT account_id, summary, undo FROM change_log ORDER BY id DESC LIMIT 1").fetchone()
    assert change["account_id"] == family["cora"]["id"] and change["summary"] == "Named a face Rex"
    assert str(rex_face) in json.dumps(json.loads(change["undo"]))
