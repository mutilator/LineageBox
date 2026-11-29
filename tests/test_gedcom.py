"""GEDCOM: carrying the family over (migration 009), dates, events and names, and the export (7.0, 5.5.1, GEDZIP)."""
import io
import sqlite3
import zipfile

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from lineagebox import db, events, gedcom, gedcom_import, people
from lineagebox.web import app as webapp
from tests.conftest import LAN

APP = {"X-Requested-With": "lineagebox"}
PEOPLE = ["Walter Baker", "Edna Baker", "Mike Baker", "Linda Baker", "Katherine Miller", "Rosa Baker",
          "Daniel Miller", "Gary Miller", "Helen Porter", "Diane Miller", "Kevin Whitfield", "Anna Van Dyke",
          "Rex", "Owen Miller", "Jake"]


@pytest.fixture
def fam(cfg):
    """A family entered before migration 009, as an older catalog has it: grandparents and step-siblings entered as plain
    relationships, a sister with no parents, couples of unknown sex, a pet and a friend."""
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(cfg.db_path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    db.migrate(con, cfg, upto=8)
    ids = {n: con.execute("INSERT INTO person(name) VALUES (?)", (n,)).lastrowid for n in PEOPLE}
    for name, sex in (("Walter Baker", "male"), ("Edna Baker", "female"), ("Rosa Baker", "female"),
                      ("Gary Miller", "male"), ("Owen Miller", "male")):
        con.execute("UPDATE person SET sex = ? WHERE id = ?", (sex, ids[name]))
    con.execute("UPDATE person SET birth_date = '2011-06-15' WHERE id = ?", (ids["Owen Miller"],))
    con.execute("UPDATE person SET deceased = 1 WHERE id = ?", (ids["Walter Baker"],))
    for child, parents in (("Mike Baker", ("Walter Baker", "Edna Baker")), ("Katherine Miller", ("Mike Baker", "Linda Baker")),
                           ("Daniel Miller", ("Gary Miller", "Helen Porter")), ("Kevin Whitfield", ("Diane Miller",)),
                           ("Anna Van Dyke", ("Diane Miller",)), ("Owen Miller", ("Daniel Miller", "Katherine Miller"))):
        for p in parents:
            con.execute("INSERT INTO parent(child_id, parent_id) VALUES (?, ?)", (ids[child], ids[p]))
    a, b = sorted((ids["Rosa Baker"], ids["Katherine Miller"]))
    con.execute("INSERT INTO sibling(a, b) VALUES (?, ?)", (a, b))
    for x, y, current in (("Walter Baker", "Edna Baker", 1), ("Mike Baker", "Linda Baker", 1),
                          ("Daniel Miller", "Katherine Miller", 1), ("Gary Miller", "Helen Porter", 0),
                          ("Gary Miller", "Diane Miller", 1)):
        a, b = sorted((ids[x], ids[y]))
        con.execute("INSERT INTO partner(a, b, current, married) VALUES (?, ?, ?, 1)", (a, b, current))
    for who, kind, of in (("Walter Baker", "grandfather", "Rosa Baker"), ("Edna Baker", "grandmother", "Katherine Miller"),
                          ("Kevin Whitfield", "step-brother", "Daniel Miller"), ("Anna Van Dyke", "step-sister", "Daniel Miller"),
                          ("Rex", "pet", "Daniel Miller"), ("Jake", "friend", "Owen Miller")):
        con.execute("INSERT INTO relation(person_id, of_id, kind) VALUES (?, ?, ?)", (ids[who], ids[of], kind))
    # Daniel's faces look male: that decides which of Daniel and Katherine is the husband
    image = con.execute("INSERT INTO image(sha256, format, width, height, stage) VALUES (?, 'jpeg', 400, 300, 1)",
                        ("ab" * 32,)).lastrowid
    con.execute("INSERT INTO file(path, folder_id, image_id, size, mtime, last_seen) VALUES ('lib/a.jpg', "
                "(SELECT id FROM folder LIMIT 1), ?, 1, 1, '')", (image,)) if con.execute(
        "SELECT 1 FROM folder").fetchone() else None
    for _ in range(10):
        con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, embedding, person_id, assigned_by, est_sex, quality)
                       VALUES (?, 0.4, 0.3, 0.6, 0.6, ?, ?, 'user', 'M', 25)""",
                    (image, np.zeros(512, np.float32).tobytes(), ids["Daniel Miller"]))
    con.commit()
    db.migrate(con, cfg)
    yield con, ids
    con.close()


def test_the_family_is_carried_over(fam):
    con, ids = fam
    one = lambda sql, *a: con.execute(sql, a).fetchone()
    assert one("PRAGMA user_version")[0] >= 9
    assert one("SELECT count(*) FROM person WHERE uid IS NULL")[0] == 0
    assert one("SELECT count(DISTINCT uid) FROM person")[0] == len(PEOPLE)
    assert one("SELECT count(*) FROM partner WHERE uid IS NULL")[0] == 0
    assert {r[0] for r in con.execute("SELECT DISTINCT pedi FROM parent")} == {"birth"}
    # Rosa, Katherine's sister, has Katherine's parents now; the sibling link isn't needed
    rosa = {r[0] for r in con.execute("SELECT parent_id FROM parent WHERE child_id = ?", (ids["Rosa Baker"],))}
    assert rosa == {ids["Mike Baker"], ids["Linda Baker"]} and one("SELECT count(*) FROM sibling")[0] == 0
    # family words that the links say anyway are gone; the pet and the friend stay
    assert sorted(r[0] for r in con.execute("SELECT kind FROM relation")) == ["friend", "pet"]
    sex = dict(con.execute("SELECT name, sex FROM person"))
    assert (sex["Kevin Whitfield"], sex["Anna Van Dyke"]) == ("male", "female")   # step-brother, step-sister
    assert (sex["Helen Porter"], sex["Diane Miller"]) == ("female", "female")     # Gary's wives
    assert (sex["Daniel Miller"], sex["Katherine Miller"]) == ("male", "female")  # the faces decided
    assert (sex["Mike Baker"], sex["Linda Baker"]) == (None, None)                # nothing to go by
    assert sex["Rex"] is None
    rows = {r["name"]: r for r in con.execute("SELECT * FROM person")}
    assert (rows["Anna Van Dyke"]["given_name"], rows["Anna Van Dyke"]["surname"]) == ("Anna", "Van Dyke")
    assert (rows["Rex"]["given_name"], rows["Rex"]["surname"]) == ("Rex", None)
    assert rows["Daniel Miller"]["name_type"] == "married" and rows["Kevin Whitfield"]["name_type"] == "birth"
    assert not rows["Daniel Miller"]["names_checked"]
    born = one("SELECT date, sort_date FROM event WHERE person_id = ? AND tag = 'BIRT'", ids["Owen Miller"])
    assert tuple(born) == ("15 JUN 2011", "2011-06-15") and rows["Owen Miller"]["birth_date"] == "2011-06-15"
    assert one("SELECT count(*) FROM event WHERE person_id = ? AND tag = 'DEAT'", ids["Walter Baker"])[0] == 1


@pytest.mark.parametrize("typed, gedcom, sort", [
    ("1984-06-12", "12 JUN 1984", "1984-06-12"), ("June 12, 1984", "12 JUN 1984", "1984-06-12"),
    ("12 Jun 1984", "12 JUN 1984", "1984-06-12"), ("6/12/1984", "12 JUN 1984", "1984-06-12"),
    ("Jun 1984", "JUN 1984", "1984-06"), ("1984-06", "JUN 1984", "1984-06"), ("1984", "1984", "1984"),
    ("about 1950", "ABT 1950", "1950"), ("ABT 1950", "ABT 1950", "1950"), ("before June 1960", "BEF JUN 1960", "1960-06"),
    ("between 1950 and 1955", "BET 1950 AND 1955", "1950"), ("1950-1955", "BET 1950 AND 1955", "1950"),
    ("from 1990 to 1995", "FROM 1990 TO 1995", "1990")])
def test_dates_as_people_type_them(typed, gedcom, sort):
    d = events.parse_date(typed)
    assert (d.gedcom, d.sort) == (gedcom, sort)
    assert events.parse_date(d.gedcom) == d  # what is stored reads back the same


def test_dates_for_people():
    assert events.show_date("12 JUN 1984") == "June 12, 1984"
    assert events.show_date("ABT 1950") == "about 1950" and events.show_date("BET 1950 AND 1955") == "between 1950 and 1955"
    for bad in ("1984-02-30", "soon", "13/45/2000"):
        with pytest.raises(events.Problem):
            events.parse_date(bad)


def _records(text):
    recs = gedcom.parse(text)
    by_xref = {r.xref: r for r in recs if r.xref}
    indi = {r.value("NAME"): r for r in recs if r.tag == "INDI"}
    return recs, by_xref, indi


def test_export_gedcom_7(fam, cfg):
    con, ids = fam
    daniel, katherine = ids["Daniel Miller"], ids["Katherine Miller"]
    events.save(con, None, tag="MARR", couple=(daniel, katherine), date_text="September 22 2001",
                place="Salem, Oregon, USA")
    con.commit()
    data, name = gedcom.export(con, cfg)
    assert name.endswith(".ged") and data.startswith("﻿0 HEAD".encode())
    recs, by_xref, indi = _records(data)
    head = recs[0]
    assert head.first("GEDC").value("VERS") == "7.0" and head.first("SCHMA").value("TAG").startswith("_PET urn:uuid:")
    assert recs[-1].tag == "TRLR"
    s = indi["Daniel /Miller/"]
    name_node = s.first("NAME")
    assert (name_node.value("TYPE"), name_node.value("GIVN"), name_node.value("SURN")) == ("MARRIED", "Daniel", "Miller")
    assert s.value("SEX") == "M" and len(s.value("UID")) == 36
    own = by_xref[s.value("FAMS")]
    assert own.value("HUSB") == f"@I{daniel}@" and own.value("WIFE") == f"@I{katherine}@"
    assert own.value("CHIL") == f"@I{ids['Owen Miller']}@"
    marr = own.first("MARR")
    assert (marr.value("DATE"), marr.value("PLAC"), marr.payload) == ("22 SEP 2001", "Salem, Oregon, USA", "")
    parents = by_xref[s.value("FAMC")]
    assert s.first("FAMC").value("PEDI") == "BIRTH" and parents.value("DIV") == "Y"  # Gary and Helen, divorced
    assert by_xref[indi["Rosa /Baker/"].value("FAMC")] is by_xref[indi["Katherine /Miller/"].value("FAMC")]
    assert indi["Owen /Miller/"].first("BIRT").value("DATE") == "15 JUN 2011"
    assert indi["Walter /Baker/"].value("DEAT") == "Y"
    pet = indi["Rex"]
    assert pet.value("_PET") == "Y" and pet.value("SEX") == "U"
    asso = s.first("ASSO")
    assert asso.payload == f"@I{ids['Rex']}@" and asso.value("ROLE") == "OTHER" and asso.first("ROLE").value("PHRASE") == "Pet"
    assert indi["Owen /Miller/"].first("ASSO").value("ROLE") == "FRIEND"  # Jake
    assert gedcom.ROLES["neighbour"] == gedcom.ROLES["neighbor"] == "NGHBR"  # a relation typed in British English
    assert all(r.value("UID") for r in recs if r.tag in ("INDI", "FAM"))


def test_a_couple_going_out_together_is_marked_in_the_export(fam, cfg):
    """GEDCOM has no tag for a couple who never married and aren't partners sharing a life, so LineageBox writes
    its own, _BOND, and reads it back."""
    con, ids = fam
    gary, diane = ids["Gary Miller"], ids["Diane Miller"]
    con.execute("UPDATE partner SET married = 0, dating = 1 WHERE a = ? AND b = ?",
                (min(gary, diane), max(gary, diane)))
    con.commit()
    data, _ = gedcom.export(con, cfg)
    recs, _by_xref, _indi = _records(data)
    theirs = [r for r in recs if r.tag == "FAM" and {r.value("HUSB"), r.value("WIFE")} == {f"@I{gary}@", f"@I{diane}@"}]
    assert len(theirs) == 1 and theirs[0].value("_BOND") == "dating" and theirs[0].first("MARR") is None
    assert recs[0].first("SCHMA") and "_BOND urn:uuid:" in str(data)
    import_id = gedcom_import.start(con, "back.ged", data)
    _, parsed, _matches = gedcom_import.load(con, import_id)
    assert [f["bond"] for f in parsed["families"].values() if f["bond"]] == ["dating"]


@pytest.mark.parametrize("version", ["7.0", "5.5.1"])
def test_every_line_break_in_a_note_is_a_cont_line(fam, cfg, version):
    """A note that has a bare CR (pasted from an old Mac file, or typed through the API) is still one note: written as
    it is, the text after it would be read as a line, and so a record, of its own."""
    con, ids = fam
    note = "Moved west\r0 @X1@ INDI\r1 NAME Made /Up/\r\n the end"
    events.save(con, None, tag="RESI", person_id=ids["Owen Miller"], date_text="2015", place="Salem, Oregon, USA")
    con.execute("UPDATE event SET note = ? WHERE tag = 'RESI'", (note,))  # as it is: saving may tidy it
    con.commit()
    data, _ = gedcom.export(con, cfg, version)
    recs, by_xref, indi = _records(data)
    assert "Made /Up/" not in indi and "@X1@" not in by_xref and len(indi) == len(PEOPLE)
    resi = indi["Owen /Miller/"].first("RESI")
    assert resi.value("NOTE") == "Moved west\n0 @X1@ INDI\n1 NAME Made /Up/\n\nthe end"


def test_export_gedcom_551_and_privacy(fam, cfg):
    con, ids = fam
    data, _ = gedcom.export(con, cfg, "5.5.1", private_living=True)
    recs, by_xref, indi = _records(data)
    head = recs[0]
    assert head.first("GEDC").value("VERS") == "5.5.1" and head.value("CHAR") == "UTF-8"
    assert by_xref[head.value("SUBM")].tag == "SUBM"
    walter = indi["Walter /Baker/"]  # died: nothing private
    assert walter.value("_UID") and not walter.value("UID") and walter.value("DEAT") == "Y"
    living = indi["Living /Miller/"]
    assert living.value("RESN") == "privacy" and not living.first("BIRT") and not living.first("ASSO")
    assert not any(n.first("BIRT") for n in indi.values() if n.value("RESN"))
    assert "Owen" not in data.decode() and "Daniel" not in data.decode()


def test_export_with_portraits(fam, cfg):
    con, ids = fam
    sha = "ab" * 32
    path = cfg.preview_path(sha)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (400, 300), "white").save(path, "JPEG")
    data, name = gedcom.export(con, cfg, photos=True)
    assert name.endswith(".gdz")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert sorted(z.namelist()) == ["gedcom.ged", f"media/{sha}.jpg"]
        recs, by_xref, indi = _records(z.read("gedcom.ged"))
    pointer = indi["Daniel /Miller/"].first("OBJE")
    crop = pointer.first("CROP")
    assert {t: int(crop.value(t)) for t in ("TOP", "LEFT", "HEIGHT", "WIDTH")} == {"TOP": 54, "LEFT": 119, "HEIGHT": 162, "WIDTH": 162}
    obje = by_xref[pointer.payload]
    assert obje.value("FILE") == f"media/{sha}.jpg" and obje.first("FILE").value("FORM") == "image/jpeg"
    # from the web app, the same zip, sent as it is made
    r = TestClient(webapp.create_app(cfg), client=LAN).get("/family/export?photos=true")
    assert r.status_code == 200 and r.headers["cache-control"] == "private"
    assert ".gdz" in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert z.namelist() == ["gedcom.ged", f"media/{sha}.jpg"] and z.testzip() is None
        assert _records(z.read("gedcom.ged"))[2].keys() == indi.keys()


def test_a_private_export_leaves_out_the_photos_of_living_people(fam, cfg):
    """Leaving out living people's details leaves their portraits out of the zip, not only out of the file, and the
    documents only they cite (a living person's certificate)."""
    con, ids = fam
    shas = {"ab" * 32: None, "cd" * 32: "Daniel Miller", "ef" * 32: "Walter Baker"}  # a portrait; two documents
    for sha, cited_by in shas.items():
        path = cfg.preview_path(sha)
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (400, 300), "white").save(path, "JPEG")
        if cited_by:
            image = con.execute("INSERT INTO image(sha256, format, width, height, stage) VALUES (?, 'jpeg', 4, 3, 1)",
                                (sha,)).lastrowid
            con.execute("INSERT INTO document(image_id, kind, title, created_at) VALUES (?, 'Letter', ?, '2026')",
                        (image, f"A letter of {cited_by}"))
            con.execute("INSERT INTO citation(image_id, person_id) VALUES (?, ?)", (image, ids[cited_by]))
    con.commit()
    whole, _ = gedcom.export(con, cfg, photos=True)
    with zipfile.ZipFile(io.BytesIO(whole)) as z:
        assert sorted(z.namelist()) == ["gedcom.ged", *sorted(f"media/{s}.jpg" for s in shas)]
    private, _ = gedcom.export(con, cfg, photos=True, private_living=True)
    with zipfile.ZipFile(io.BytesIO(private)) as z:  # Daniel is living: his portrait and his letter stay out
        assert sorted(z.namelist()) == ["gedcom.ged", f"media/{'ef' * 32}.jpg"]
        text = z.read("gedcom.ged").decode("utf-8-sig")
    assert "A letter of Walter Baker" in text and "Daniel" not in text and "ab" * 32 not in text


def test_events_and_names_on_the_pages(fam, cfg):
    con, ids = fam
    daniel, katherine = ids["Daniel Miller"], ids["Katherine Miller"]
    c = TestClient(webapp.create_app(cfg), client=LAN)
    assert "Life events" in c.get(f"/person/{daniel}").text
    r = c.post(f"/api/people/{daniel}/events", json={"tag": "MARR", "partner": str(katherine),
                                                     "date": "September 22 2001", "place": "Salem"}, headers=APP)
    assert r.status_code == 200
    assert c.post(f"/api/people/{daniel}/events", json={"tag": "DIV", "date": "2001"}, headers=APP).status_code == 400
    page = c.get(f"/person/{katherine}").text
    assert "Married" in page and "September 22, 2001" in page and "Salem" in page  # the couple's: on both pages
    assert c.post(f"/api/people/{daniel}/details", json={"birth_date": "about 1974", "deceased": []},
                  headers=APP).status_code == 200
    born = con.execute("SELECT date FROM event WHERE person_id = ? AND tag = 'BIRT'", (daniel,)).fetchone()[0]
    assert born == "ABT 1974" and con.execute("SELECT birth_date FROM person WHERE id = ?", (daniel,)).fetchone()[0] is None
    assert c.post(f"/api/people/{daniel}/details", json={"birth_date": "soon", "deceased": []},
                  headers=APP).status_code == 400
    assert c.post(f"/api/people/{katherine}/names", json={"name": "Katherine Baker", "type": "birth"},
                  headers=APP).status_code == 200
    assert c.post(f"/api/people/{daniel}/name-parts", json={"given": "Daniel J", "surname": "Miller", "type": "birth"},
                  headers=APP).status_code == 200
    names = c.get("/family/names").text
    assert "Anna Van Dyke" in names and f'/api/people/{daniel}/name-parts' not in names  # checked now
    c.post("/api/family/names/confirm", headers=APP)
    assert con.execute("SELECT count(*) FROM person WHERE NOT names_checked").fetchone()[0] == 0
    r = c.get("/family/export?version=7.0")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    recs, by_xref, indi = _records(r.content)
    ch = indi["Katherine /Miller/"]
    assert [n.payload for n in ch.all("NAME")] == ["Katherine /Miller/", "Katherine /Baker/"]
    assert ch.all("NAME")[1].value("TYPE") == "BIRTH"


def test_a_birth_name_of_one_word_is_asked_about(fam, cfg):
    """A birth or married name of one word is most likely a surname alone: the page is asked to offer it with their
    first names, to check, and it is saved only as it comes back (whole, changed, or kept alone). A nickname, a name
    of more words and someone whose first names aren't known are saved at once."""
    con, ids = fam
    katherine, rex = ids["Katherine Miller"], ids["Rex"]
    c = TestClient(webapp.create_app(cfg), client=LAN)
    url = f"/api/people/{katherine}/names"
    names = lambda pid: [tuple(r) for r in con.execute(
        "SELECT name, given_name, surname, type FROM person_name WHERE person_id = ? ORDER BY id", (pid,))]
    ask = c.post(url, json={"name": " Baker ", "type": "birth"}, headers=APP).json()["choose"]
    assert ask["title"] == "Katherine's whole birth name?" and ask["field"] == "name"
    assert (ask["value"], ask["keep"], ask["again"], ask["no"]) == ("Katherine Baker", "Baker", {"checked": True},
                                                                   "Keep just Baker")
    assert names(katherine) == []  # nothing saved before the answer
    assert c.post(url, json={"name": "Kate Baker", "type": "birth", "checked": True}, headers=APP).status_code == 200
    assert c.post(url, json={"name": "Porter", "type": "married", "checked": True}, headers=APP).status_code == 200
    assert "choose" in c.post(url, json={"name": "Smith", "type": "married"}, headers=APP).json()
    for name, kind in (("Kat", "nickname"), ("Kathy", "aka"), ("Kate Smith", "married")):
        assert c.post(url, json={"name": name, "type": kind}, headers=APP).json() == {}
    assert names(katherine) == [("Kate Baker", "Kate", "Baker", "birth"), ("Porter", "Porter", None, "married"),
                                ("Kat", "Kat", None, "nickname"), ("Kathy", "Kathy", None, "aka"),
                                ("Kate Smith", "Kate", "Smith", "married")]
    events.set_name_parts(con, katherine, "Katherine Ann", "Miller", "married")  # the first names as split, if they are
    con.commit()
    assert events.whole_name(con, katherine, "Baker", "birth") == "Katherine Ann Baker"
    assert c.post(f"/api/people/{rex}/names", json={"name": "Baker", "type": "birth"}, headers=APP).json() == {}


def test_merging_carries_events_over(fam):
    con, ids = fam
    typo = people.person_id(con, "Mike Bakker")
    events.save(con, None, tag="BIRT", person_id=typo, date_text="1950")
    a, b = sorted((typo, ids["Walter Baker"]))
    con.execute("INSERT INTO partner(a, b, current, married, uid) VALUES (?, ?, 0, 0, 'x')", (a, b))
    events.save(con, None, tag="EVEN", couple=(typo, ids["Walter Baker"]), kind="fishing trip", date_text="1980")
    people.merge(con, typo, ids["Mike Baker"])
    con.commit()
    born = con.execute("SELECT date FROM event WHERE person_id = ? AND tag = 'BIRT'", (ids["Mike Baker"],)).fetchone()
    assert born[0] == "1950"
    trip = con.execute("SELECT couple_a, couple_b FROM event WHERE type = 'fishing trip'").fetchone()
    assert sorted(trip) == sorted((ids["Mike Baker"], ids["Walter Baker"]))


def test_an_event_keeps_both_what_it_was_and_its_type():
    """"1 EVEN Constable of York Township / 2 TYPE Office": the type is Office and what it was is kept, as its note
    (before, the words were dropped when a type was given)."""
    raw = (b"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 @I1@ INDI\n1 NAME Ben /Baker/\n"
           b"1 EVEN Constable of York Township\n2 TYPE Office\n2 DATE 1768\n"
           b"1 EVEN Bought the mill\n2 TYPE Land\n2 NOTE On the creek.\n"
           b"1 EVEN Moved to Oregon\n2 DATE 1850\n0 TRLR\n")
    found = {e["type"]: e for e in gedcom_import.read(raw)["people"]["@I1@"]["events"]}
    assert found["Office"]["note"] == "Constable of York Township"
    assert found["Land"]["note"] == "Bought the mill\nOn the creek."
    assert found["Moved to Oregon"]["note"] is None  # with no type, what it was is its type, as before


def test_a_namesake_comes_in_under_their_own_name(con):
    """Someone in the file with the name of someone here, who isn't them, comes in under that same name (two John
    Smiths), as the name boxes tell namesakes apart: not "John Smith (1950)", nor "(imported)" with no birth year."""
    con.execute("INSERT INTO person(name) VALUES ('John Smith')")
    con.commit()
    raw = (b"0 HEAD\n1 GEDC\n2 VERS 5.5.1\n0 @I1@ INDI\n1 NAME John /Smith/\n1 BIRT\n2 DATE 1950\n"
           b"0 @I2@ INDI\n1 NAME John /Smith/\n0 TRLR\n")
    import_id = gedcom_import.start(con, "smiths.ged", raw)
    gedcom_import.set_choices(con, import_id, {"@I1@": "new", "@I2@": "new"})
    gedcom_import.apply(con, import_id)
    assert [r[0] for r in con.execute("SELECT name FROM person ORDER BY id")] == ["John Smith"] * 3


def test_a_long_occupation_is_kept_whole(con):
    """An attribute written as a sentence ("1 OCCU farmer; the farm land purchased from ...") keeps all of it as the
    event's note, under a short type: before 1.14.0 it was cut off at 80 characters, and the date at its end lost."""
    from lineagebox import gedcom_import
    long = ("farmer; the farm land purchased from his first wife's father, John Dauberman, on Oct. 25, 1864, in "
            "Kaneville Twp.")
    ged = ("0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME Sam /Harter/\n"
           f"1 OCCU {long}\n1 RESI {'presumably moved there after living in York County for some time after his marriage and then'}\n"
           "0 TRLR\n")
    p = gedcom_import.read(ged.encode())["people"]["@I1@"]
    occu = next(e for e in p["events"] if e["tag"] == "OCCU")
    assert occu["type"] == "farmer" and occu["note"] == long
    resi = next(e for e in p["events"] if e["tag"] == "RESI")
    assert len(resi["type"]) <= 80 and resi["type"].endswith("…") and resi["note"].endswith("and then")
    assert gedcom_import.shorter("Syntex Inc.: responsible for the laboratory animal colony; section manager, "
                                 "pathology") == "Syntex Inc.: responsible for the laboratory animal colony"
