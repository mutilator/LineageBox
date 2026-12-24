import dataclasses
import html
import re
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from lineagebox import events, family, media, people, search, settings, tours
from lineagebox.config import Config
from lineagebox.folders import FolderIndex
from lineagebox.ingest import ingest
from lineagebox.scan import scan
from lineagebox.web import app as webapp
from tests.conftest import LAN, rel, write_jpeg

RNG = np.random.default_rng(7)
DIM = 512


def unit(v):
    return (v / np.linalg.norm(v)).astype(np.float32)


A, B = unit(RNG.standard_normal(DIM)), unit(RNG.standard_normal(DIM))  # two people, unrelated directions


def like(v, noise=0.3):
    """Another photo of the same person: cosine ~0.96 to v, ~0.92 to other photos of them."""
    return unit(v + noise * unit(RNG.standard_normal(DIM)))


@pytest.fixture
def lib(con, cfg, library):
    """12 photos big enough for usable faces: Owen\\o0-5 and Lucas\\l0-5."""
    for i in range(6):
        write_jpeg(library / "Owen" / f"o{i}.jpg", size=(200, 200), color=(40 * i, 10, 10))
        write_jpeg(library / "Lucas" / f"l{i}.jpg", size=(200, 200), color=(10, 40 * i, 10))
    scan(con, cfg)
    ingest(con, cfg)
    con.execute("""UPDATE folder SET kind = 'person', people_hint = '["Owen"]' WHERE path = 'lib/Owen'""")
    con.commit()
    search.rebuild(con)
    return con


def image(con, path):
    return con.execute("SELECT image_id FROM file WHERE path = ?", (path,)).fetchone()[0]


def add_face(con, image_id, emb, quality=22.0, x=0.0):
    return con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding)
                          VALUES (?, ?, 0, ?, 1, 0.9, ?, ?)""", (image_id, x, x + 0.5, quality, emb.tobytes())).lastrowid


def test_cluster_name_identify_and_search(lib, cfg):
    con = lib
    owen = [image(con, rel("Owen", f"o{i}.jpg")) for i in range(6)]
    lucas = [image(con, rel("Lucas", f"l{i}.jpg")) for i in range(6)]
    o_faces = [add_face(con, i, like(A)) for i in owen[:5]]
    for i in lucas[:4]:
        add_face(con, i, like(B))
    blurry = add_face(con, owen[5], like(A), quality=9.0)  # below the quality bar: never clustered or recognized
    con.commit()

    clusters, faces = people.cluster(con)
    assert (clusters, faces) == (2, 9)
    o_cluster = con.execute("SELECT cluster_id FROM face WHERE id = ?", (o_faces[0],)).fetchone()[0]
    folders = FolderIndex(con)
    images = [r[0] for r in con.execute("SELECT image_id FROM face WHERE cluster_id = ?", (o_cluster,))]
    assert people.suggest_name(folders, images, taken=set()) == "Owen"
    assert people.suggest_name(folders, images, taken={"owen"}) is None

    people.name_faces(con, people.cluster_faces(con, o_cluster), "Owen")
    assert {r["id"] for r in search.query(con, "owen")} >= set(owen[:5])

    # new faces: one clear Owen, one halfway between the brothers once Lucas is named, two Owens in one photo
    l_cluster = con.execute("SELECT DISTINCT cluster_id FROM face WHERE image_id = ?", (lucas[0],)).fetchone()[0]
    people.name_faces(con, people.cluster_faces(con, l_cluster), "Lucas")
    clear = add_face(con, lucas[5], like(A))
    ambiguous = add_face(con, lucas[4], unit(A + B))
    twin1 = add_face(con, owen[0], like(A), x=0.5)  # owen[0] already has Owen, named by hand
    con.commit()
    assert people.identify(con) == 1
    row = lambda f: con.execute("SELECT person_id, assigned_by FROM face WHERE id = ?", (f,)).fetchone()
    assert row(clear)["assigned_by"] == "auto"
    assert row(ambiguous)["person_id"] is None
    assert row(twin1)["person_id"] is None  # Owen cannot be in the same photo twice
    assert row(blurry)["person_id"] is None

    # a wrong match set aside stays out
    people.set_aside(con, [clear])
    assert people.identify(con) == 0 and row(clear)["assigned_by"] == "rejected"

    # renaming to an existing name merges
    oid = con.execute("SELECT id FROM person WHERE name = 'Owen'").fetchone()[0]
    lid = con.execute("SELECT id FROM person WHERE name = 'Lucas'").fetchone()[0]
    assert people.rename(con, lid, "owen") == oid
    assert con.execute("SELECT count(*) FROM person").fetchone()[0] == 1


@pytest.mark.parametrize("answer", ["name", "not a face", "not them", "beside", "merge"])
def test_recognition_leaves_what_people_said_while_it_worked(lib, cfg, monkeypatch, answer):
    """Comparing every unnamed face takes a while: what someone says on the site meanwhile is never written over, and
    someone merged away meanwhile costs nobody else their name."""
    from lineagebox import face_ages

    con, app_header = lib, {"X-Requested-With": "lineagebox"}
    client = TestClient(webapp.create_app(cfg), client=LAN)
    photos = [image(con, rel("Owen", f"o{i}.jpg")) for i in range(6)]
    owen = people.name_faces(con, [add_face(con, i, like(A)) for i in photos[:3]], "Owen")
    lucas = people.name_faces(con, [add_face(con, i, like(B), x=0.5) for i in photos[:3]], "Lucas")
    face, other = add_face(con, photos[4], like(A)), add_face(con, photos[5], like(B))
    beside = add_face(con, photos[4], unit(RNG.standard_normal(DIM)), x=0.5)
    jake = people.person_id(con, "Jake")
    con.commit()
    births = face_ages.earliest_births

    def meanwhile(c):  # the last thing identify looks up before it writes
        monkeypatch.setattr(face_ages, "earliest_births", births)
        url, body = {"name": (f"/api/faces/{face}/name", {"name": "Jake"}),
                     "not a face": (f"/api/faces/{face}/not-a-face", None),
                     "not them": (f"/api/faces/{face}/no", {"person_id": owen}),
                     "beside": (f"/api/faces/{beside}/name", {"name": "Owen"}),
                     "merge": (f"/api/people/{lucas}/merge", {"into": jake})}[answer]
        assert client.post(url, json=body, headers=app_header).status_code == 200
        return births(c)

    monkeypatch.setattr(face_ages, "earliest_births", meanwhile)
    row = lambda f: tuple(con.execute("SELECT person_id, assigned_by FROM face WHERE id = ?", (f,)).fetchone())
    recognized = people.identify(con)
    assert row(face) == {"name": (jake, "user"), "not a face": (None, "not_a_face"), "not them": (None, None),
                         "beside": (None, None), "merge": (owen, "auto")}[answer]
    assert row(other) == ((None, None) if answer == "merge" else (lucas, "auto"))
    assert recognized == 1


def test_finding_more_photos_is_the_workers(lib, cfg, monkeypatch):
    """Find more photos of these people asks the worker, so nobody's pages wait for it: the page says it is under way
    until it is done, then has itself loaded again."""
    from lineagebox import faces, worker

    con, app_header = lib, {"X-Requested-With": "lineagebox"}
    owen = people.name_faces(con, [add_face(con, image(con, rel("Owen", f"o{i}.jpg")), like(A)) for i in range(3)], "Owen")
    face = add_face(con, image(con, rel("Owen", "o3.jpg")), like(A))
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    row = lambda: tuple(con.execute("SELECT person_id, assigned_by FROM face WHERE id = ?", (face,)).fetchone())
    page = client.get("/people").text
    assert 'data-api="/api/people/identify"' in page and "data-live" not in page and "3 photos" in page
    assert client.post("/api/people/identify", headers=app_header).json() == {"reload": True}
    assert row() == (None, None)  # not in the web app
    page = client.get("/people").text
    assert 'data-live="/people/finding"' in page and 'data-api="/api/people/identify"' not in page
    assert "data-reload-page" not in client.get("/people/finding").text
    monkeypatch.setattr(worker, "detect", lambda *a, **k: faces.FaceStats())  # without the face models
    worker.run_once(con, dataclasses.replace(cfg, describe_enabled=False))  # nor Ollama
    assert row() == (owen, "auto")
    assert "recognized 1 faces" in con.execute("SELECT group_concat(message) FROM activity").fetchone()[0]
    assert "data-reload-page" in client.get("/people/finding").text
    page = client.get("/people").text
    assert 'data-api="/api/people/identify"' in page and "data-live" not in page and "4 photos" in page


def test_faces_are_grouped_as_hdbscan_would_group_them():
    """_closest_links works out what HDBSCAN goes by, many faces at a time: the groups are the same."""
    from sklearn.cluster import HDBSCAN

    rng = np.random.default_rng(11)
    faces = [unit(rng.standard_normal(DIM)) for _ in range(120)]  # strangers, one photo each
    for size in (4, 5, 9, 30, 90):  # and people, some clearer than others
        who = unit(rng.standard_normal(DIM))
        faces += [unit(who + rng.uniform(0.5, 1.4) * unit(rng.standard_normal(DIM))) for _ in range(size)]
    faces.append(faces[-1])  # the same picture twice
    X = np.stack(faces)[rng.permutation(len(faces))]
    links = people._closest_links(X)
    ours = HDBSCAN(min_cluster_size=4, min_samples=1, metric="precomputed", copy=True).fit_predict(links)
    theirs = HDBSCAN(min_cluster_size=4, min_samples=2, copy=True).fit_predict(X)
    assert links.nnz == 2 * (len(X) - 1)
    groups = lambda labels: {frozenset(np.nonzero(labels == n)[0].tolist()) for n in set(labels.tolist())}
    assert groups(ours) == groups(theirs) and ours.max() >= 4


def test_a_folders_name_is_only_suggested_while_nobody_has_it(lib):
    con = lib
    con.execute("""UPDATE folder SET people_hint = '["Élodie"]' WHERE path = 'lib/Owen'""")
    folders, images = FolderIndex(con), [image(con, rel("Owen", f"o{i}.jpg")) for i in range(4)]
    assert people.suggest_name(folders, images, people.names_given(con)) == "Élodie"
    people.name_faces(con, [add_face(con, images[0], like(A))], "Élodie")
    assert people.suggest_name(folders, images, people.names_given(con)) is None


def test_seen_together(lib, cfg):
    """An unnamed face next to someone already named is suggested as the closest person who isn't in that photo."""
    con = lib
    o = [image(con, rel("Owen", f"o{i}.jpg")) for i in range(6)]
    lu = [image(con, rel("Lucas", f"l{i}.jpg")) for i in range(6)]
    owen = people.name_faces(con, [add_face(con, i, like(A)) for i in o[:3]], "Owen")
    lucas = people.name_faces(con, [add_face(con, i, like(B)) for i in lu[:3]], "Lucas")
    both = unit(A + 1.1 * B)  # a brother: a little more like Lucas, too close to both for recognition
    brother = add_face(con, lu[0], both, x=0.5)
    twin = add_face(con, lu[0], like(both, 0.5), x=0.8)  # less like Owen, in the same photo: only one can be him
    other = add_face(con, lu[1], both, x=0.5)
    alone = add_face(con, o[3], both)  # nobody named in this photo: left to recognition
    stranger = add_face(con, lu[2], unit(RNG.standard_normal(DIM)), x=0.5)  # like nobody
    con.commit()
    assert people.identify(con) == 0
    assert people.beside_named(con) == 4
    found = people.together(con)
    assert [(s["person_id"], [f["id"] for f in s["faces"]], s["seen_with"]) for s in found] == [
        (owen, [brother, other], [(lucas, 2)])]

    client = TestClient(webapp.create_app(cfg), client=LAN)
    assert 'href="/cleanup/faces"' in client.get("/people").text  # unnamed faces are confirmed under Cleanup
    assert client.get("/people/together?page=1", follow_redirects=False).headers["location"] ==         "/cleanup/faces?page=1&show=together"
    page = client.get("/cleanup/faces").text  # Seen together comes first while it has faces
    assert 'aria-current="page">Seen together' in page
    assert f'data-api="/api/people/{owen}/faces"' in page and "in photos with Lucas (2)" in page
    assert f'value="{brother}"' in page and f'value="{twin}"' not in page and f'value="{alone}"' not in page
    url, app_header = f"/api/people/{owen}/faces", {"X-Requested-With": "lineagebox"}
    assert client.post(url, json={"yes": [brother]}).status_code == 403
    assert client.post("/api/people/9999/faces", json={"yes": [brother]}, headers=app_header).status_code == 404
    # ticked: named; unticked: not him, so neither suggested nor recognized as him again
    assert client.post(url, json={"yes": [brother], "no": [other]}, headers=app_header).json() == {"named": 1}
    row = lambda f: tuple(con.execute("SELECT person_id, assigned_by FROM face WHERE id = ?", (f,)).fetchone())
    assert row(brother) == (owen, "user") and row(other) == (None, None)
    assert people.together(con) == []
    # the page keeps who the faces may be through the reload after a confirm, without what the confirm changed
    page = client.get("/cleanup/faces?show=together").text
    assert f'value="{brother}"' not in page and f'value="{other}"' not in page
    assert f'data-api="/api/people/{owen}/faces"' not in page
    clear = add_face(con, lu[3], like(A), x=0.5)  # plainly Owen, but said not to be
    people.confirm(con, owen, [], [clear])
    assert people.identify(con) == 0 and row(clear) == (None, None)
    assert "No suggestions" in client.get("/cleanup/faces?show=together").text

    # a page opened before: what became of its faces since counts. One recognized as him meanwhile loses his name with
    # the no, and one said not to be a face, or named by hand as someone else, stays as it is with the yes
    since, no_face, by_hand = (add_face(con, lu[4], like(A), x=x) for x in (0, 0.3, 0.6))
    con.execute("UPDATE face SET person_id = ?, assigned_by = 'auto' WHERE id = ?", (owen, since))
    con.execute("UPDATE face SET assigned_by = 'not_a_face' WHERE id = ?", (no_face,))
    con.commit()
    people.name_faces(con, [by_hand], "Lucas")
    said = client.post(url, json={"yes": [no_face, by_hand], "no": [since]}, headers=app_header)
    assert said.json() == {"named": 0} and row(since) == (None, None)
    assert row(no_face) == (None, "not_a_face") and row(by_hand) == (lucas, "user")

    # merging carries over who a face is not
    typo = people.person_id(con, "Owenn")
    people.confirm(con, typo, [], [stranger])
    people.merge(con, typo, owen)
    assert {r[0] for r in con.execute("SELECT person_id FROM face_not_person WHERE face_id = ?", (stranger,))} == {owen}


def test_merging_one_person_named_twice(lib, cfg):
    con = lib
    lu = [image(con, rel("Lucas", f"l{i}.jpg")) for i in range(4)]
    lucas = people.name_faces(con, [add_face(con, i, like(B)) for i in lu[:2]], "Lucas")
    typo = people.name_faces(con, [add_face(con, i, like(B)) for i in lu[2:]], "lukas")
    owen = people.person_id(con, "Owen")
    con.execute("UPDATE person SET sex = 'male' WHERE id = ?", (lucas,))
    con.execute("UPDATE person SET sex = 'female' WHERE id = ?", (typo,))
    events.save(con, None, tag="BIRT", person_id=typo, date_text="2014-08-21")
    family.link(con, typo, "brother", owen)
    settings.put(con, "me", typo)
    tour = tours.save_tour(con, None, None, tours.clean({"who": {"mode": "people", "person_ids": [owen, typo]}}),
                           "The boys")
    client = TestClient(webapp.create_app(cfg), client=LAN)
    app_header = {"X-Requested-With": "lineagebox"}

    page = client.get(f"/person/{typo}").text
    assert f'data-api="/api/people/{typo}/merge"' in page
    assert f'<option value="{lucas}">Lucas</option>' in page and f'<option value="{typo}">' not in page
    url = f"/api/people/{typo}/merge"
    assert client.post(url, json={"into": lucas}).status_code == 403
    assert client.post(url, json={"into": typo}, headers=app_header).status_code == 400
    assert client.post(url, json={"into": 9999}, headers=app_header).status_code == 404
    # the page's form sends the picked id as text
    assert client.post(url, json={"into": str(lucas)}, headers=app_header).json() == {"person_id": lucas}

    assert con.execute("SELECT count(*) FROM person WHERE id = ?", (typo,)).fetchone()[0] == 0
    assert {r[0] for r in con.execute("SELECT image_id FROM face WHERE person_id = ?", (lucas,))} == set(lu)
    p = con.execute("SELECT birth_date, sex FROM person WHERE id = ?", (lucas,)).fetchone()
    assert (p["birth_date"], p["sex"]) == ("2014-08-21", "male")  # blanks filled in; what Lucas had stays
    assert [s["id"] for s in family.links(family.load(con), lucas)["siblings"]] == [owen]
    assert family.me(con) == lucas
    assert tours.tour(con, tour)["spec"]["who"]["person_ids"] == [owen, lucas]
    assert {r["id"] for r in search.query(con, "lucas")} >= set(lu)

    # renaming to a new name, or only changing case, keeps the same person
    assert people.rename(con, lucas, "lucas  james") == lucas
    assert people.rename(con, lucas, "Lucas James") == lucas
    assert con.execute("SELECT name FROM person WHERE id = ?", (lucas,)).fetchone()[0] == "Lucas James"
    assert {r["id"] for r in search.query(con, "james")} >= set(lu)


def test_people_pages_and_api(lib, cfg):
    con = lib
    for i in range(5):
        # o4's face is the clearest, so the page shows it first in Owen's group
        add_face(con, image(con, rel("Owen", f"o{i}.jpg")), like(A), quality=30.0 if i == 4 else 22.0)
        add_face(con, image(con, rel("Lucas", f"l{i}.jpg")), like(B))
    con.commit()
    people.cluster(con)  # HDBSCAN never reports a single all-in-one cluster, so the test needs two people
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/cleanup/faces?show=groups").text
    assert 'value="Owen"' in page and "suggested from folder names" in page
    o0 = image(con, rel("Owen", "o0.jpg"))
    face, cid = con.execute("SELECT id, cluster_id FROM face WHERE image_id = ?", (o0,)).fetchone()
    other = con.execute("SELECT id FROM face WHERE cluster_id != ?", (cid,)).fetchone()[0]
    app_header = {"X-Requested-With": "lineagebox"}

    assert client.post(f"/api/clusters/{cid}/name?face={face}", json={"name": "Owen"}).status_code == 403
    # a page from before a regroup: the group number now belongs to other faces
    stale = client.post(f"/api/clusters/{cid}/name?face={other}", json={"name": "Owen"}, headers=app_header)
    assert stale.status_code == 409 and "Reload" in stale.json()["detail"]
    assert client.post(f"/api/clusters/{cid}/ignore?face={other}", headers=app_header).status_code == 409
    assert con.execute("SELECT count(*) FROM person").fetchone()[0] == 0

    # a stranger taken out of the group before naming it, even the first face, which the page sends to recognize
    # the group by
    name_url = html.unescape(re.search(rf'data-api="(/api/clusters/{cid}/name\?[^"]+)"', page).group(1))
    stranger = int(re.search(r"face=(\d+)", name_url).group(1))
    o4 = image(con, rel("Owen", "o4.jpg"))
    assert stranger == con.execute("SELECT id FROM face WHERE image_id = ?", (o4,)).fetchone()[0]
    assert f'data-api="/api/faces/{stranger}/reject"' in page
    assert client.post(f"/api/faces/{stranger}/reject", headers=app_header).status_code == 200
    r = client.post(name_url, json={"name": "Owen"}, headers=app_header)
    assert r.status_code == 200
    pid = r.json()["person_id"]
    assert con.execute("SELECT count(*) FROM face WHERE person_id = ?", (pid,)).fetchone()[0] == 4
    assert con.execute("SELECT assigned_by FROM face WHERE id = ?", (stranger,)).fetchone()[0] == "rejected"
    person = client.get(f"/person/{pid}").text  # its photos load by age group, all at once for a few
    groups = re.findall(r'data-later="(/person/\d+/life/[^"]+)"', person)
    assert sum(client.get(g).text.count('class="tile"') for g in groups) == 4

    # the name boxes suggest everyone, with what tells two people of the same name apart, relatives with no photos too
    assert "data-names" in client.get("/cleanup/faces?show=groups").text and "data-names" in person
    grandpa = people.person_id(con, "Owen Senior")
    events.save(con, None, tag="BIRT", person_id=grandpa, date_text="1931")
    events.save(con, None, tag="DEAT", person_id=grandpa, date_text="12 June 2001")
    events.add_name(con, grandpa, "Gus", "nickname")
    con.commit()
    choices = {p["name"]: p for p in client.get("/api/people/names").json()}
    assert choices["Owen"]["photos"] == 4 and choices["Owen"]["face"]
    assert choices["Owen Senior"] == {"id": grandpa, "name": "Owen Senior", "face": None, "photos": 0,
                                      "about": "1931–2001", "also": "Gus"}

    # a stranger named along with a group comes first among the faces named by hand
    wrong = add_face(con, image(con, rel("Lucas", "l5.jpg")), unit(RNG.standard_normal(DIM)))
    people.name_faces(con, [wrong], "Owen")
    assert people.least_typical_first(con, pid)[0]["id"] == wrong
    person = client.get(f"/person/{pid}").text
    assert f'href="/person/{pid}/faces"' in person and "Named by hand" not in person  # checking faces is its own page
    faces = client.get(f"/person/{pid}/faces").text
    assert "5 faces named by hand" in person and "5 faces named by hand" in faces  # by anyone in the family, not "you"
    named = faces[faces.index("Named by hand"):]
    assert re.findall(r'class="face" id="f(\d+)"', named)[0] == str(wrong)
    fid = con.execute("SELECT id FROM face LIMIT 1").fetchone()[0]
    crop = client.get(f"/face/{fid}")
    assert crop.status_code == 200 and crop.headers["content-type"] == "image/jpeg"
    photo = client.get(f"/image/{image(con, rel('Owen', 'o0.jpg'))}").text
    assert f'href="/person/{pid}">Owen</a>' in photo


def test_a_faces_picture_asked_for_twice_at_once_is_written_once(lib, cfg, monkeypatch):
    """Written again while the first is sent, it arrived empty on Windows."""
    face = add_face(lib, image(lib, rel("Owen", "o0.jpg")), like(A))
    lib.commit()
    app, both, written = webapp.create_app(cfg), threading.Barrier(2, timeout=20), []
    picture_path, save = Config.picture_path, media.atomic_save

    def when_both_ask(self, sha, frame=None):  # each has seen by now that the picture isn't made yet
        both.wait()
        return picture_path(self, sha, frame)
    monkeypatch.setattr(Config, "picture_path", when_both_ask)
    monkeypatch.setattr(media, "atomic_save", lambda im, path, *a, **k: (written.append(path), save(im, path, *a, **k)))
    with ThreadPoolExecutor(2) as people_looking:
        asked = [people_looking.submit(TestClient(app, client=LAN).get, f"/face/{face}") for _ in range(2)]
        assert [a.result().status_code for a in asked] == [200, 200]
    assert len(written) == 1 and asked[0].result().content == asked[1].result().content != b""


def test_not_them_leaves_the_face_to_name(lib, cfg):
    """'not Owen' on a photo takes the wrong name off and keeps the face there to be named as whoever it is."""
    con = lib
    o0 = image(con, rel("Owen", "o0.jpg"))
    face = add_face(con, o0, like(A))
    owen = people.name_faces(con, [face], "Owen")
    stranger = add_face(con, o0, unit(RNG.standard_normal(DIM)), x=0.5)
    people.set_aside(con, [stranger])  # set aside before this change: shown again, to be named
    client = TestClient(webapp.create_app(cfg), client=LAN)
    app_header = {"X-Requested-With": "lineagebox"}
    page = client.get(f"/image/{o0}").text
    assert f'data-api="/api/faces/{face}/not"' in page and f'data-api="/api/faces/{stranger}/name"' in page
    assert client.post(f"/api/faces/{face}/not").status_code == 403
    assert client.post("/api/faces/99999/not", headers=app_header).status_code == 404
    assert client.post(f"/api/faces/{face}/not", headers=app_header).status_code == 200
    assert tuple(con.execute("SELECT person_id, assigned_by FROM face WHERE id = ?", (face,)).fetchone()) == (None, None)
    assert {r[0] for r in con.execute("SELECT person_id FROM face_not_person WHERE face_id = ?", (face,))} == {owen}
    assert f'data-api="/api/faces/{face}/name"' in client.get(f"/image/{o0}").text
    lucas = client.post(f"/api/faces/{face}/name", json={"name": "Lucas"}, headers=app_header).json()["person_id"]
    assert lucas != owen
    assert f'data-api="/api/faces/{face}/not"' in client.get(f"/person/{lucas}/faces").text  # × there does the same


def test_fix_names_a_face_as_someone_else(lib, cfg):
    """'Fix' on a named face opens a box for who it really is: the new name goes on, and the face is never suggested or
    recognized as the wrong person again. Fixed back, it is them after all."""
    con = lib
    o0 = image(con, rel("Owen", "o0.jpg"))
    face = add_face(con, o0, like(A))
    owen = people.name_faces(con, [face], "Owen")
    client = TestClient(webapp.create_app(cfg), client=LAN)
    app_header = {"X-Requested-With": "lineagebox"}
    page = client.get(f"/image/{o0}").text
    assert f'data-toggle="#fix{face}"' in page and ">Fix</button>" in page and "not Owen</button>" not in page
    fix = page[page.index(f'id="fix{face}"'):]
    fix = fix[:fix.index("</span>")]  # a box for who it is, and don't know who (take the name off)
    assert f'data-api="/api/faces/{face}/name"' in fix and f'data-api="/api/faces/{face}/not"' in fix
    lucas = client.post(f"/api/faces/{face}/name", json={"name": "Lucas"}, headers=app_header).json()["person_id"]
    named = con.execute("SELECT person_id, assigned_by FROM face WHERE id = ?", (face,)).fetchone()
    assert lucas != owen and tuple(named) == (lucas, "user")
    assert [r[0] for r in con.execute("SELECT person_id FROM face_not_person WHERE face_id = ?", (face,))] == [owen]
    client.post(f"/api/faces/{face}/name", json={"name": "Owen", "name_id": owen}, headers=app_header)
    assert [r[0] for r in con.execute("SELECT person_id FROM face_not_person WHERE face_id = ?", (face,))] == [lucas]


def test_looking_for_faces_again(lib, cfg, monkeypatch):
    """A photo looked at again more closely: faces missed the first time are added and recognized, one marked not a
    face comes back, and unnamed faces show who they most look like among those not in the photo yet."""
    from lineagebox import faces
    con = lib
    o = [image(con, rel("Owen", f"o{i}.jpg")) for i in range(6)]
    lu = [image(con, rel("Lucas", f"l{i}.jpg")) for i in range(3)]
    owen = people.name_faces(con, [add_face(con, i, like(A)) for i in o[2:5]], "Owen")
    lucas = people.name_faces(con, [add_face(con, i, like(B)) for i in lu], "Lucas")
    known = add_face(con, o[1], like(B))  # left half, found the first time
    hidden = add_face(con, o[1], unit(RNG.standard_normal(DIM)), x=0.5)  # right half
    people.set_aside(con, [hidden], "not_a_face")
    con.commit()
    size = Image.open(cfg.preview_path(con.execute("SELECT sha256 FROM image WHERE id = ?", (o[1],)).fetchone()[0])).width

    # the same two again, and a new one: Owen (boxes on a 48-pixel photo)
    seen = [([0, 0, 24, 48], like(B)), ([24, 0, 48, 48], unit(RNG.standard_normal(DIM))), ([6, 30, 30, 48], like(A))]

    class Model:
        class det_model:
            @staticmethod
            def detect(bgr, max_num, metric):
                return np.array([[*(np.array(box) * size / 48), 0.9] for box, _ in seen]), np.zeros((len(seen), 5, 2))

        class Reader:  # the recognition model: an embedding of norm 22
            @staticmethod
            def get(bgr, f):
                f.embedding = 22.0 * next(emb for box, emb in seen if np.allclose(np.array(box) * size / 48, f.bbox))

        models = {"detection": None, "recognition": Reader}

    monkeypatch.setattr(faces, "ensure_models", lambda con, models_dir: None)
    monkeypatch.setattr(faces, "load_model", lambda models_dir, **how: Model())
    client = TestClient(webapp.create_app(cfg), client=LAN)
    app_header = {"X-Requested-With": "lineagebox"}
    url = f"/api/images/{o[1]}/faces"
    page = client.get(f"/image/{o[1]}").text
    assert f'data-api="{url}"' in page and f'id="f{hidden}"' not in page
    assert client.post(url).status_code == 403
    assert client.post(url, headers=app_header).json() == {
        "message": "Found 1 more face; brought back 1; recognized 1.", "reload": True}
    new = con.execute("SELECT id, person_id, assigned_by FROM face WHERE image_id = ? ORDER BY id", (o[1],)).fetchall()
    assert [tuple(r)[1:] for r in new] == [(None, None), (None, None), (owen, "auto")]
    assert client.post(url, headers=app_header).json() == {"message": "No other faces found."}

    # the unnamed face that looks like Lucas, who isn't in this photo: one click names it
    page = client.get(f"/image/{o[1]}").text
    assert f'data-api="/api/people/{lucas}/faces" data-body=\'{{"yes": [{known}]}}\'' in page and ">Lucas?</button>" in page
    assert f'data-api="/api/faces/{hidden}/not-a-face"' in page
    assert client.post(f"/api/faces/{hidden}/not-a-face", headers=app_header).status_code == 200
    assert f'id="f{hidden}"' not in client.get(f"/image/{o[1]}").text


def test_a_photos_unnamed_faces_are_in_sight_and_only_a_crowd_folds_but_its_largest(lib, cfg):
    """A photo's page shows at once that faces are unnamed (the user's call, 2026-12-12): People counts them and each
    has its box to name it. Only a crowd's, more than six, fold away, all but the three largest."""
    con = lib
    photo = image(con, rel("Owen", "o0.jpg"))

    def face(size):
        return con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding)
                              VALUES (?, 0, 0, ?, ?, 0.9, 22, ?)""",
                           (photo, size, size, unit(RNG.standard_normal(DIM)).tobytes())).lastrowid

    owen, few = face(0.5), [face(0.1), face(0.2)]
    con.commit()
    people.name_faces(con, [owen], "Owen")
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get(f"/image/{photo}").text
    assert '<small class="unnamed-count">2 unnamed</small>' in page and 'class="unnamed-faces"' not in page
    assert f'<div class="face-row named-row" id="f{owen}">' in page
    assert all(f'<div class="face-row unnamed-row" id="f{f}">' in page for f in few)
    crowd = few + [face(size) for size in (0.05, 0.3, 0.06, 0.07, 0.4, 0.08)]  # eight unnamed: a crowd
    con.commit()
    page = client.get(f"/image/{photo}").text
    fold = page.index('<details class="unnamed-faces">')
    assert '<small class="unnamed-count">8 unnamed</small>' in page and "5 more unnamed faces" in page[fold:]
    largest = {crowd[i] for i in (1, 3, 6)}  # 0.2, 0.3 and 0.4 wide
    assert all(page.index(f'id="f{f}"') < fold for f in largest)
    assert all(page.index(f'id="f{f}"') > fold for f in set(crowd) - largest)


def test_people_page_shows_30_at_a_time(con, cfg):
    scan(con, cfg)
    ingest(con, cfg)
    image_id = con.execute("SELECT id FROM image WHERE error IS NULL ORDER BY id LIMIT 1").fetchone()[0]
    for i in range(35):
        con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-11-02')",
                    (image_id, people.person_id(con, f"Person {i:02d}")))
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/people").text
    assert page.count('class="person-card"') == 35 and page.count('" hidden data-text=') == 5
    assert 'data-more="#people-filter"' in page and "5 more" in page and 'data-limit="30"' in page
    photo = client.get(f"/image/{image_id}").text  # its details, files, albums and tools folded away
    assert photo.count('<details class="info-panel"') == 4 and "<h2>Tools</h2>" in photo


def test_faces_of_a_video_and_photos_to_finish(lib, cfg):
    con = lib
    C = unit(RNG.standard_normal(DIM))  # a third person
    video, video2, photo = (image(con, rel("Lucas", f"l{i}.jpg")) for i in (5, 4, 0))
    con.executemany("UPDATE image SET media = 'video' WHERE id = ?", [(video,), (video2,)])  # their faces get frames

    def face(image_id, emb, frame=None, x=0.0):
        return con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding, frame)
                              VALUES (?, ?, 0, ?, 1, 0.9, 22, ?, ?)""", (image_id, x, x + 0.5, emb.tobytes(),
                                                                          frame)).lastrowid

    owen_named, turned_away = face(video, like(A), 0), face(video, like(A), 1)  # the same boy, kept as two faces
    beside_himself = face(video, like(A), 2, x=0.5)  # on a frame where he is named already: someone else
    face_on_2, stranger = face(video, like(A), 2), face(video, unit(RNG.standard_normal(DIM)), 3)
    lucas_named = face(video, like(B), 4)
    con.commit()
    owen, lucas = people.name_faces(con, [owen_named, face_on_2], "Owen"), people.name_faces(con, [lucas_named], "Lucas")
    row = lambda f: tuple(con.execute("SELECT person_id, assigned_by FROM face WHERE id = ?", (f,)).fetchone())
    assert row(turned_away) == (owen, "auto")  # named with him, by naming him in the video
    assert row(beside_himself) == (None, None) and row(stranger) == (None, None)

    first, second = face(video2, like(C), 0), face(video2, like(C), 1)
    con.commit()
    cousin = people.name_faces(con, [first], "Cousin")
    assert row(second) == (cousin, "auto")
    people.not_them(con, [second])  # "not Cousin": taken off, and not named as her again
    assert people.name_in_videos(con) == 0 and row(second) == (None, None)

    # a photo with two people named and a third face: the likeliest person not in it is suggested
    face(photo, like(A)), face(photo, like(B), x=0.5)
    third = face(photo, like(C), x=0.25)
    con.commit()
    people.name_faces(con, [r[0] for r in con.execute("SELECT id FROM face WHERE image_id = ? AND id != ? ORDER BY id",
                                                      (photo, third))][:1], "Owen")
    people.name_faces(con, [r[0] for r in con.execute("SELECT id FROM face WHERE image_id = ? AND id != ? ORDER BY id",
                                                      (photo, third))][1:], "Lucas")
    found, total = people.to_finish(con)
    by_id = {p["id"]: p for p in found}
    assert set(by_id) == {photo, video} and total == 2
    assert [f["suggest"] for f in by_id[photo]["faces"]] == [(cousin, "Cousin")]
    assert by_id[photo]["named"] == [(lucas, "Lucas"), (owen, "Owen")]
    assert {f["id"] for f in by_id[video]["faces"]} == {beside_himself, stranger}

    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/cleanup/faces?show=finish").text
    assert f'id="ff{third}"' in page and ">Cousin?</button>" in page and "data-reload" in page  # a video reloads
    assert 'aria-current="page">Photos to finish' in page


@pytest.mark.parametrize("how", ["fix", "not", "no"])
def test_a_wrong_name_put_right_in_a_video_is_put_right_on_its_other_frames(lib, cfg, how):
    """Naming a face of a video names those like it on its other frames. When that name was wrong, they don't keep it,
    unless it was given them by hand or they are like one that was."""
    con = lib
    video = image(con, rel("Lucas", "l3.jpg"))
    con.execute("UPDATE image SET media = 'video' WHERE id = ?", (video,))
    seen = [unit(A + 0.9 * unit(RNG.standard_normal(DIM))) for _ in range(4)]  # one boy, less alike on each frame
    boy = [add_face(con, video, e) for e in seen]
    jake = [add_face(con, video, like(B), x=0.5) for _ in range(2)]  # and Jake himself, on two others
    con.executemany("UPDATE face SET frame = ? WHERE id = ?", list(enumerate(boy + jake)))
    con.commit()
    client, app_header = TestClient(webapp.create_app(cfg), client=LAN), {"X-Requested-With": "lineagebox"}
    row = lambda f: tuple(con.execute("""SELECT p.name, f.assigned_by FROM face f LEFT JOIN person p
                                         ON p.id = f.person_id WHERE f.id = ?""", (f,)).fetchone())
    pid = client.post(f"/api/faces/{jake[0]}/name", json={"name": "Jake"}, headers=app_header).json()["person_id"]
    con.execute("UPDATE face SET person_id = ?, assigned_by = 'user' WHERE id = ?", (pid, boy[0]))  # a mistake
    con.commit()
    people.name_in_videos(con)
    assert [row(f) for f in boy[1:]] == [("Jake", "auto")] * 3 and row(jake[1]) == ("Jake", "auto")
    before = [tuple(r) for r in con.execute("SELECT id, person_id, assigned_by FROM face")]

    url, said = {"fix": ("name", {"name": "Lucas"}), "not": ("not", None), "no": ("no", {"person_id": pid})}[how]
    r = client.post(f"/api/faces/{boy[0]}/{url}", json=said, headers=app_header)
    assert r.status_code == 200, r.text
    assert [row(f) for f in jake] == [("Jake", "user"), ("Jake", "auto")]
    assert [row(f) for f in boy] == ([("Lucas", "user")] + [("Lucas", "auto")] * 3 if how == "fix"
                                     else [(None, None)] * 4)
    change = con.execute("SELECT max(id) FROM change_log").fetchone()[0]
    assert client.post(f"/api/changes/{change}/undo", headers=app_header).status_code == 200
    assert [tuple(r) for r in con.execute("SELECT id, person_id, assigned_by FROM face")] == before


def test_two_faces_on_one_frame_are_never_named_as_one_person(lib):
    """Two unnamed faces on one frame of a video, both like someone named on another: only the likelier of them is
    named after them (nobody is on a frame twice), the other is left to be named."""
    con = lib
    video = image(con, rel("Lucas", "l3.jpg"))
    con.execute("UPDATE image SET media = 'video' WHERE id = ?", (video,))

    def face(emb, frame, x=0.0):
        return con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding, frame)
                              VALUES (?, ?, 0, ?, 1, 0.9, 22, ?, ?)""", (video, x, x + 0.5, emb.tobytes(),
                                                                          frame)).lastrowid

    named = face(like(A, noise=0.1), 0)
    closer, further = face(like(A, noise=0.1), 1), face(like(A, noise=0.4), 1, x=0.5)
    con.commit()
    owen = people.name_faces(con, [named], "Owen")
    who = lambda f: con.execute("SELECT person_id FROM face WHERE id = ?", (f,)).fetchone()[0]
    assert (who(closer), who(further)) == (owen, None)
    assert people.name_in_videos(con) == 0  # and not on a later pass either


def test_check_faces_and_name_faces_go_least_sure_first_alike(lib):
    """A person's Check faces and the Name faces queue give recognized faces in one order, those that now look more
    like someone else first, however far behind."""
    con = lib
    owen = [image(con, rel("Owen", f"o{i}.jpg")) for i in range(6)]
    pid = people.name_faces(con, [add_face(con, owen[0], like(A))], "Owen")
    faces = [add_face(con, i, like(A)) for i in owen[1:5]]
    for f, (score, lead) in zip(faces, [(0.6, -0.2), (0.3, -0.1), (0.7, 0.3), (0.55, 0.02)]):
        con.execute("""UPDATE face SET person_id = ?, assigned_by = 'auto', assign_score = ?, assign_lead = ?
                       WHERE id = ?""", (pid, score, lead, f))
    con.commit()
    queue = [f for f, _ in people.recognized_to_check(con)]
    rows = con.execute("SELECT * FROM face WHERE assigned_by = 'auto'").fetchall()
    assert [f["id"] for f in people.least_sure_first(rows)] == queue == [faces[0], faces[1], faces[3], faces[2]]


def test_a_name_taken_off_forgets_who_gave_it(lib):
    """Whichever way a face's name comes off (not them, set aside, no to "Is this them?"), nothing of it is left: not
    the account that named it either."""
    con = lib
    owen = [image(con, rel("Owen", f"o{i}.jpg")) for i in range(3)]
    faces = [add_face(con, i, like(A)) for i in owen]
    member = con.execute("""INSERT INTO account(email, role, created_at)
                            VALUES ('ann.miller@example.com', 'member', '2026-11-17')""").lastrowid
    con.commit()
    pid = people.name_faces(con, faces, "Owen", by=member)
    assert {r[0] for r in con.execute("SELECT named_by FROM face")} == {member}
    people.not_them(con, [faces[0]])
    people.set_aside(con, [faces[1]])
    people.not_this_person(con, pid, [faces[2]])
    assert [tuple(r) for r in con.execute("SELECT person_id, named_by, assign_score FROM face ORDER BY id")] == [
        (None, None, None)] * 3


def test_the_faces_named_by_hand_are_read_again_when_they_change(lib):
    """Who a face looks like goes by the faces named by hand, kept in memory between photos' pages: read again as soon
    as one is named or its name taken off, and told apart by the index alone."""
    con = lib
    owen = people.name_faces(con, [add_face(con, image(con, rel("Owen", "o0.jpg")), like(A))], "Owen")
    probe = add_face(con, image(con, rel("Owen", "o3.jpg")), like(B))
    con.commit()
    face = con.execute("SELECT id, embedding FROM face WHERE id = ?", (probe,)).fetchall()
    assert people._person_scores(con, face)[0] == [owen]
    lucas_face = add_face(con, image(con, rel("Lucas", "l0.jpg")), like(B))
    lucas = people.name_faces(con, [lucas_face], "Lucas")
    who, scores = people._person_scores(con, face)
    assert who == sorted([owen, lucas]) and scores[0][who.index(lucas)] > 0.8
    people.not_them(con, [lucas_face])
    assert people._person_scores(con, face)[0] == [owen]
    plan = " ".join(r[3] for r in con.execute("""EXPLAIN QUERY PLAN SELECT count(*), max(id), total(person_id)
                                                 FROM face WHERE assigned_by = 'user'"""))
    assert "COVERING INDEX face_assigned" in plan


def test_a_rename_or_merge_reindexes_photos_they_were_added_to(cfg, con, library):
    """Someone added to a photo by hand (no face found) is found by search under their new name after a rename, and
    under the kept name after a merge."""
    from lineagebox import scan as scan_mod, ingest as ingest_mod, search as search_mod
    scan_mod.scan(con, cfg)
    ingest_mod.ingest(con, cfg)
    image_id = con.execute("SELECT id FROM image WHERE error IS NULL ORDER BY id LIMIT 1").fetchone()[0]
    pid = people.person_id(con, "Wilbur Miller")
    con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-11-07')", (image_id, pid))
    con.commit()
    search_mod.index_new(con)
    people.rename(con, pid, "Wilbert Miller", merge_same=False)
    assert image_id in [r["id"] for r in search_mod.query(con, "wilbert")]
    other = people.person_id(con, "Grandpa Will")
    people.merge(con, pid, other)
    assert image_id in [r["id"] for r in search_mod.query(con, "grandpa will")]


def test_a_face_crop_without_its_preview_is_not_found(cfg, con, library):
    from fastapi.testclient import TestClient
    from lineagebox import scan as scan_mod, ingest as ingest_mod
    from lineagebox.web import app as webapp
    from tests.conftest import LAN
    scan_mod.scan(con, cfg)
    ingest_mod.ingest(con, cfg)
    image = con.execute("SELECT id, sha256 FROM image WHERE error IS NULL ORDER BY id LIMIT 1").fetchone()
    face = con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding)
                          VALUES (?, 0.1, 0.1, 0.5, 0.5, 0.9, 25, zeroblob(2048))""", (image["id"],)).lastrowid
    con.commit()
    cfg.picture_path(image["sha256"], None).unlink()
    assert TestClient(webapp.create_app(cfg), client=LAN).get(f"/face/{face}").status_code == 404
