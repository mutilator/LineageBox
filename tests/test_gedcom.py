"""GEDCOM: carrying the family over (migration 009), dates, events and names, and the export (7.0, 5.5.1, GEDZIP)."""
import html
import io
import re
import sqlite3
import zipfile
from datetime import datetime

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from lineagebox import db, documents, events, family, gedcom, gedcom_import, people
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
    ("from 1990 to 1995", "FROM 1990 TO 1995", "1990"), ("from 1950", "FROM 1950", "1950"),
    ("since June 1950", "FROM JUN 1950", "1950-06"), ("until 1960", "TO 1960", "1960"),
    ("Sept 12, 1984", "12 SEP 1984", "1984-09-12"), ("June 12th, 1984", "12 JUN 1984", "1984-06-12"),
    ("the 1st of May 1984", "1 MAY 1984", "1984-05-01"), ("6-12-1984", "12 JUN 1984", "1984-06-12"),
    ("6.12.1984", "12 JUN 1984", "1984-06-12"), ("12-Jun-1984", "12 JUN 1984", "1984-06-12"),
    ("c.1950", "ABT 1950", "1950"), ("~1950", "ABT 1950", "1950")])
def test_dates_as_people_type_them(typed, gedcom, sort):
    d = events.parse_date(typed)
    assert (d.gedcom, d.sort) == (gedcom, sort)
    assert events.parse_date(d.gedcom) == d  # what is stored reads back the same


def test_dates_for_people():
    assert events.show_date("12 JUN 1984") == "June 12, 1984"
    assert events.show_date("ABT 1950") == "about 1950" and events.show_date("BET 1950 AND 1955") == "between 1950 and 1955"
    assert events.show_date("FROM JUN 1950") == "from June 1950" and events.show_date("TO 1960") == "to 1960"
    assert events.parse_date("6-12-1984", day_first=True).sort == "1984-12-06"
    for bad in ("1984-02-30", "soon", "13/45/2000", "12th", "from", "6-12/1984"):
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
    # it is living people's business: not in an export with their details left out
    assert "_BOND" not in "".join(gedcom.export(con, cfg, private_living=True)[0].decode().split("0 @I")[1:])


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


def test_a_private_export_shows_the_first_of_an_old_line(con, cfg):
    """Their names are often all that is known of them: the dates of their children and grandchildren, and their own
    wedding, say they are long gone. Anyone who may be alive stays out."""
    this_year = datetime.now().year
    old = {}
    for name, birth in (("Ephraim", None), ("Hosea", None), ("Ruth", "1851"), ("Wed Early", None), ("Wed Early Too", None),
                        ("Some Day", "AFT 1850"), ("Any Time", f"BET 1850 AND {this_year - 60}"), ("Alma", None),
                        ("Ben", str(this_year - 80)), ("Step", None), ("Mistyped", str(this_year - 90)),
                        ("Child of 1870", str(this_year - 60))):
        old[name] = con.execute("INSERT INTO person(name, uid, given_name, surname) VALUES (?, ?, ?, 'Miller')",
                                (f"{name} Miller", name, name)).lastrowid
        if birth:
            con.execute("INSERT INTO event(person_id, tag, date, sort_date) VALUES (?, 'BIRT', ?, ?)",
                        (old[name], birth, birth.split()[-3 if "AND" in birth else -1]))
    for child, parent, how in (("Hosea", "Ephraim", "birth"), ("Ruth", "Hosea", "birth"), ("Ben", "Alma", "birth"),
                               ("Ruth", "Step", "foster"), ("Child of 1870", "Mistyped", "birth")):
        family.add_parent(con, old[child], old[parent], pedi=how)
    family.add_partner(con, old["Wed Early"], old["Wed Early Too"], True, "married")
    events.save(con, None, tag="MARR", couple=(old["Wed Early"], old["Wed Early Too"]), date_text="1890")
    events.save(con, None, tag="RESI", person_id=old["Child of 1870"], date_text="1870", place="Salem")  # for 1970
    con.commit()
    _, _, indi = _records(gedcom.export(con, cfg, private_living=True)[0])
    assert {name.split(" /")[0] for name in indi} == {"Ephraim", "Hosea", "Ruth", "Wed Early", "Wed Early Too", "Living"}


def _paper(con, cfg, sha, title, **cites):
    """A photo marked as a document, with a preview, cited by a person or an event."""
    path = cfg.preview_path(sha)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (400, 300), "white").save(path, "JPEG")
    image = con.execute("INSERT INTO image(sha256, format, width, height, stage) VALUES (?, 'jpeg', 4, 3, 1)",
                        (sha,)).lastrowid
    con.execute("INSERT INTO document(image_id, kind, title, created_at) VALUES (?, 'Letter', ?, '2026')", (image, title))
    for column, value in cites.items():
        con.execute(f"INSERT INTO citation(image_id, {column}) VALUES (?, ?)", (image, value))
    return image


@pytest.mark.parametrize("version", ["7.0", "5.5.1"])
def test_an_export_has_only_the_papers_the_tree_is_borne_out_by(fam, cfg, version):
    """The library's other papers (the Historical page finds every one) say nothing about the tree, and what only
    admins see isn't for whoever gets the file, cited or not."""
    con, ids = fam
    daniel = ids["Daniel Miller"]
    born = events.save(con, None, tag="BIRT", person_id=daniel, date_text="1980")
    _paper(con, cfg, "c1" * 32, "Birth certificate", event_id=born)
    _paper(con, cfg, "c2" * 32, "A tax return")  # of nobody in the tree
    con.execute("UPDATE image SET hidden = 1 WHERE id = ?",
                (_paper(con, cfg, "c3" * 32, "A medical letter", person_id=daniel),))
    con.execute("INSERT INTO folder(path, name, hidden) VALUES ('lib/Private', 'Private', 1)")
    in_folder = _paper(con, cfg, "c4" * 32, "A will", person_id=daniel)
    con.execute("INSERT INTO file(path, folder_id, image_id, size, mtime, last_seen) VALUES ('lib/Private/will.jpg', "
                "(SELECT id FROM folder WHERE path = 'lib/Private'), ?, 1, 1, '')", (in_folder,))
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    with zipfile.ZipFile(io.BytesIO(client.get(f"/family/export?photos=true&version={version}").content)) as z:
        text, names = z.read("gedcom.ged").decode("utf-8-sig"), z.namelist()
    recs, by_xref, indi = _records(text)
    assert [r.value("TITL") for r in recs if r.tag == "SOUR"] == ["Birth certificate"]
    assert not any(t in text for t in ("tax return", "medical letter", "A will"))
    assert f"media/{'c1' * 32}.jpg" in names and not {f"media/{s * 32}.jpg" for s in ("c2", "c3", "c4")} & set(names)
    pointers = [n.payload for n in _every(recs) if gedcom.is_pointer(n.payload)]
    assert pointers and all(p in by_xref for p in pointers)  # none to a record left out
    # the whole export (Settings → Backup), the family's own copy, has the cited ones only admins see
    whole = gedcom.export_parts(con, cfg, version, with_hidden=True)[0].decode()
    assert "A medical letter" in whole and "A will" in whole and "tax return" not in whole


def _every(nodes):
    for n in nodes:
        yield n
        yield from _every(n.children)


def test_a_portrait_is_never_a_photo_only_admins_see(fam, cfg):
    """The zip has the photo whole, not only the face: someone's clearest one that anyone may see is taken instead."""
    con, ids = fam
    other = _paper(con, cfg, "d1" * 32, "At the lake")
    con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, embedding, person_id, assigned_by, quality)
                   VALUES (?, 0.4, 0.3, 0.6, 0.6, ?, ?, 'user', 5)""",
                (other, np.zeros(512, np.float32).tobytes(), ids["Daniel Miller"]))
    con.execute("UPDATE image SET hidden = 1 WHERE sha256 = ?", ("ab" * 32,))
    path = cfg.preview_path("ab" * 32)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (400, 300), "white").save(path, "JPEG")
    con.commit()
    with zipfile.ZipFile(io.BytesIO(gedcom.export(con, cfg, photos=True)[0])) as z:
        assert sorted(z.namelist()) == ["gedcom.ged", f"media/{'d1' * 32}.jpg"]


def test_a_private_export_has_no_photo_a_living_person_is_named_in(fam, cfg):
    """Walter's portrait goes with him, but the zip has the photo whole: not one with his living family beside him,
    however clear he is in it, but his clearest of the others, or none."""
    con, ids = fam
    alone, with_daniel, with_rosa = (_paper(con, cfg, sha * 32, "x") for sha in ("d1", "d2", "d3"))
    con.executemany("""INSERT INTO face(image_id, x1, y1, x2, y2, embedding, person_id, assigned_by, quality)
                       VALUES (?, 0.4, 0.3, 0.6, 0.6, ?, ?, ?, ?)""",
                    [(image, np.zeros(512, np.float32).tobytes(), ids[who], by, quality) for image, who, by, quality in (
                        (alone, "Walter Baker", "user", 5), (with_daniel, "Walter Baker", "user", 50),
                        (with_daniel, "Daniel Miller", "auto", 5), (with_rosa, "Walter Baker", "user", 40))])
    con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '')", (with_rosa, ids["Rosa Baker"]))
    con.commit()

    def pictures(private):
        with zipfile.ZipFile(io.BytesIO(gedcom.export(con, cfg, photos=True, private_living=private)[0])) as z:
            return {n[6:8] for n in z.namelist() if n.startswith("media/")}
    assert pictures(True) == {"d1"} and "d2" in pictures(False)
    con.execute("DELETE FROM face WHERE image_id = ?", (alone,))
    con.commit()
    assert pictures(True) == set()


@pytest.mark.parametrize("version", ["7.0", "5.5.1"])
def test_a_private_export_leaves_out_the_sources_of_living_people(fam, cfg, version):
    """A source written down (its title often says whose birth it is, and when), and its files, go with the person."""
    con, ids = fam
    birth = events.save(con, None, tag="BIRT", person_id=ids["Daniel Miller"], date_text="12 May 1980")
    for title, target in (("Birth register, Daniel Miller, 12 May 1980", f"e:{birth}"),
                          ("Obituary of Walter", f"p:{ids['Walter Baker']}"), ("Of nobody", None)):
        sid = documents.save_source(con, None, title, note=f"Note of {title}")
        con.execute("INSERT INTO tree_media(source_id, file) VALUES (?, ?)", (sid, f"https://example.com/{sid}.jpg"))
        if target:
            documents.cite_source(con, sid, target)
    con.commit()
    text = gedcom.export(con, cfg, version, private_living=True)[0].decode()
    recs, _, _ = _records(text)
    assert [r.value("TITL") for r in recs if r.tag == "SOUR"] == ["Obituary of Walter"]
    assert "Daniel" not in text and len([r for r in recs if r.tag == "OBJE"]) == 1
    assert "Birth register" in gedcom.export(con, cfg, version)[0].decode()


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


def _event_form(page, event_id):
    """What the form of an event on a person's page sends when nothing in it is touched."""
    form = page.split(f'id="ev{event_id}"')[1].split("</form>")[0]
    sent = {k: html.unescape(v) for k, v in re.findall(r'<input[^>]* name="(\w+)" value="([^"]*)"', form)}
    note = re.search(r'<textarea name="note"[^>]*>(.*?)</textarea>', form, re.S)[1]
    return sent | {"note": html.unescape(note).replace("\n", "\r\n")}  # as a browser sends the lines of a box


def test_saving_one_thing_leaves_the_rest_of_an_event(fam, cfg):
    """The boxes of an event sent back as they were change nothing, whatever an import wrote there: a wedding's type
    has no box, a note is longer than one typed here."""
    con, ids = fam
    daniel, katherine = ids["Daniel Miller"], ids["Katherine Miller"]
    c = TestClient(webapp.create_app(cfg), client=LAN)
    post = lambda path, body: c.post(f"/api/people/{daniel}/{path}", json=body, headers=APP)
    note = "From the family Bible.\n\n" + "Dr. Hale came over the pass in the snow. " * 600
    wed = con.execute("""INSERT INTO event(couple_a, couple_b, tag, type, date, sort_date, note)
                         VALUES (?, ?, 'MARR', 'Church wedding', '1950', '1950', ?)""",
                      (min(daniel, katherine), max(daniel, katherine), note.strip())).lastrowid
    born = events.save(con, None, tag="BIRT", person_id=daniel, date_text="June 1, 1920", note="In the old house.")
    con.commit()
    row = lambda e: tuple(con.execute("SELECT type, date, place, note FROM event WHERE id = ?", (e,)).fetchone())
    sent = _event_form(c.get(f"/person/{daniel}").text, wed)
    assert post("events", sent | {"place": "Boise"}).status_code == 200
    assert row(wed) == ("Church wedding", "1950", "Boise", note.strip())
    assert post("events", sent | {"place": "Boise", "note": note + "!"}).status_code == 400  # a changed one is measured
    # the birth date's own form, and "passed away" beside it
    assert post("details", {"birth_date": "June 1, 1920", "deceased": ["yes"]}).status_code == 200
    assert post("details", {"birth_date": "June 2, 1920", "deceased": ["yes"]}).status_code == 200
    assert row(born) == (None, "2 JUN 1920", None, "In the old house.")
    # Born again, with the Add form: only what it says is changed
    assert post("events", {"tag": "BIRT", "date": "", "place": "Salem", "type": "", "note": ""}).status_code == 200
    assert row(born) == (None, "2 JUN 1920", "Salem", "In the old house.")
    assert post("details", {"birth_date": "", "deceased": ["yes"]}).status_code == 200  # the date alone is taken off
    assert row(born) == (None, None, "Salem", "In the old house.")


@pytest.mark.parametrize("stored, sort", [("FROM 1950", "1950"), ("TO 1960", "1960"), ("11 FEB 1699/00", "1699-02-11"),
                                          ("(the winter after the war)", None)])
def test_an_events_place_is_added_whatever_its_date_says(fam, cfg, stored, sort):
    """Dates an import kept in their own words are left as they are when only something else is changed."""
    con, ids = fam
    daniel = ids["Daniel Miller"]
    c = TestClient(webapp.create_app(cfg), client=LAN)
    home, born = (con.execute("INSERT INTO event(person_id, tag, date, sort_date) VALUES (?, ?, ?, ?)",
                              (daniel, tag, stored, sort)).lastrowid for tag in ("RESI", "BIRT"))
    con.commit()
    page = c.get(f"/person/{daniel}").text
    sent = _event_form(page, home) | {"place": "Salem"}
    assert c.post(f"/api/people/{daniel}/events", json=sent, headers=APP).status_code == 200
    birth = html.unescape(re.search(r'name="birth_date" value="([^"]*)"', page)[1])
    assert c.post(f"/api/people/{daniel}/details", json={"birth_date": birth, "deceased": ["yes"]},
                  headers=APP).status_code == 200
    assert [tuple(r) for r in con.execute("SELECT date, sort_date, place FROM event WHERE id IN (?, ?) ORDER BY id",
                                          (home, born))] == [(stored, sort, "Salem"), (stored, sort, None)]
    assert con.execute("SELECT 1 FROM event WHERE person_id = ? AND tag = 'DEAT'", (daniel,)).fetchone()


def test_the_partner_of_a_wedding_is_there_to_pick(fam, cfg):
    """Every kind of a couple's event asks who with: the only partner is picked already. An "other event" may be the
    person's alone, and is unless it is said to be theirs together."""
    con, ids = fam
    daniel, katherine = ids["Daniel Miller"], ids["Katherine Miller"]
    c = TestClient(webapp.create_app(cfg), client=LAN)
    form = c.get(f"/person/{daniel}").text.split('id="add-event"')[1].split("</form>")[0]
    shown, options = re.search(r'data-show-if="tag=([^"]*)">[^<]*<select name="partner"[^>]*>(.*?)</select>', form,
                               re.S).groups()
    assert set(shown.split(",")) == {t.lower() for t in events.COUPLE_EVENTS if t != "EVEN"}
    assert re.findall(r'value="(\d*)"', options) == [str(katherine)]
    add = lambda **said: c.post(f"/api/people/{daniel}/events", json={"partner": str(katherine), "together": ""} | said,
                                headers=APP).status_code
    assert add(tag="MARL", date="1999") == 200
    assert add(tag="EVEN", type="moved to Oregon") == 200
    assert add(tag="EVEN", type="opened the shop", together=str(katherine)) == 200
    whose = dict(con.execute("SELECT coalesce(type, tag), person_id FROM event WHERE tag IN ('MARL', 'EVEN')").fetchall())
    assert whose == {"MARL": None, "moved to Oregon": daniel, "opened the shop": None}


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
    assert "choose" not in c.post(f"/api/people/{rex}/names", json={"name": "Baker", "type": "birth"}, headers=APP).json()


def test_nobody_has_two_birth_names(con, cfg):
    """The name someone goes by counts as a birth name until another is entered: hers is her married name then, his
    one he is also known as. A kind chosen by hand stays."""
    c = TestClient(webapp.create_app(cfg), client=LAN)
    kind = lambda pid: con.execute("SELECT name_type FROM person WHERE id = ?", (pid,)).fetchone()[0]  # noqa: E731

    def born(name: str, birth_name: str, sex=None, checked=0) -> tuple[int, dict]:
        pid = people.person_id(con, name)
        con.execute("UPDATE person SET sex = ?, names_checked = ? WHERE id = ?", (sex, checked, pid))
        con.commit()
        r = c.post(f"/api/people/{pid}/names", json={"name": birth_name, "type": "birth", "checked": True}, headers=APP)
        return pid, r.json()

    carol, said = born("Carol Miller", "Carol Baker", "female")
    assert kind(carol) == "married" and "Carol Miller counts as their married name" in said["message"]
    exported = gedcom.export(con, cfg, "7.0")[0].decode()
    assert exported.count("2 TYPE BIRTH") == 1 and exported.count("2 TYPE MARRIED") == 1
    assert c.post(f"/api/changes/{said['undo']}/undo", headers=APP).status_code == 200
    assert kind(carol) == "birth" and events.other_names(con, carol) == []
    assert kind(born("Ruth Porter", "Klein")[0]) == "married"      # a surname alone
    assert kind(born("Paul Porter", "Paul Klein", "male")[0]) == "aka"
    assert kind(born("Peggy Hale", "Margaret Hale", "female")[0]) == "aka"
    ann, said = born("Ann Reyes", "Ann Reyes", "female")  # the name she goes by
    assert kind(ann) == "birth" and said == {}
    joan, said = born("Joan Reyes", "Joan Kerr", "female", checked=1)
    assert kind(joan) == "birth" and "Joan Reyes is entered as a birth name too" in said["message"]


def test_what_follows_a_surname_isnt_the_surname(con):
    for name, parts in (("Tom Miller III", ("Tom", "Miller")), ("Bob Hill, Sr.", ("Bob", "Hill")),
                        ("Peter van Dyke jr", ("Peter", "van Dyke")), ("Tom Jr.", ("Tom Jr.", None)),
                        ("Mary Ann Senior", ("Mary Ann", "Senior")), ("Ivy", ("Ivy", None)), ("Jr", ("Jr", None))):
        assert events.split_name(name) == parts
    tom = people.person_id(con, "Tom Miller III")
    row = con.execute("SELECT name, given_name, surname FROM person WHERE id = ?", (tom,)).fetchone()
    assert tuple(row) == ("Tom Miller III", "Tom", "Miller")
    assert events.whole_name(con, tom, "Baker", "birth") == "Tom Baker"


def test_a_comma_before_what_follows_a_surname(con, cfg):
    people.person_id(con, "Bob Hill, Sr.")
    con.commit()
    out = gedcom.export(con, cfg, "7.0")[0].decode()
    assert "1 NAME Bob /Hill/ Sr." in out and "2 NSFX Sr." in out and out.count("1 NAME") == 1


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


@pytest.mark.parametrize("tag", ["DEAT", "BIRT"])
def test_merging_fills_in_what_the_kept_event_lacks(con, tag):
    """The one kept may hold no more than "passed away": the date, the place and the note of the other entry's event,
    and what is cited for it, are kept. What both say stays as the kept one says it."""
    twice, kept = people.person_id(con, "Tom M"), people.person_id(con, "Tom Miller")
    old = events.save(con, None, tag=tag, person_id=twice, date_text="March 3, 1910", place="Boise", note="In winter.")
    bible = con.execute("INSERT INTO source(title, created_at) VALUES ('The family Bible', '2026-01-01')").lastrowid
    con.execute("INSERT INTO source_citation(source_id, event_id) VALUES (?, ?)", (bible, old))
    if tag == "DEAT":
        events.set_deceased(con, kept, True)
    else:
        events.save(con, None, tag=tag, person_id=kept, place="Boise, Idaho", note="At home.")
    people.merge(con, twice, kept)
    e = con.execute("SELECT * FROM event WHERE person_id = ?", (kept,)).fetchall()
    assert [(r["tag"], r["date"], r["sort_date"]) for r in e] == [(tag, "3 MAR 1910", "1910-03-03")]
    assert (e[0]["place"], e[0]["note"]) == (("Boise", "In winter.") if tag == "DEAT" else
                                             ("Boise, Idaho", "At home.\n\nIn winter."))
    assert con.execute("SELECT event_id FROM source_citation").fetchall()[0][0] == e[0]["id"]


@pytest.mark.parametrize("kept, other, now", [
    ("1910", "March 3, 1910", "3 MAR 1910"), ("about 1910", "March 1910", "MAR 1910"),  # the same, known better
    ("March 3, 1910", "1910", "3 MAR 1910"), ("1911", "March 3, 1910", "1911"),
    ("before 1910", "March 3, 1910", "BEF 1910"), ("1910", "after 1910", "1910")])
def test_of_two_births_merged_the_day_is_kept(con, kept, other, now):
    """What the entry kept says stands, but where it has only the year of the other's date, that one's day is known."""
    tom, twice = people.person_id(con, "Tom Miller"), people.person_id(con, "Tom M")
    events.save(con, None, tag="BIRT", person_id=tom, date_text=kept)
    events.save(con, None, tag="BIRT", person_id=twice, date_text=other)
    people.merge(con, twice, tom)
    assert [r[0] for r in con.execute("SELECT date FROM event WHERE person_id = ?", (tom,))] == [now]


def test_merging_both_of_a_couple_leaves_one_wedding(con):
    """The same couple came in twice, wedding and all. Another wedding of theirs, on another day, stays."""
    ed, flo, ed2, flo2 = (people.person_id(con, n) for n in ("Ed Miller", "Flo Miller", "Ed M", "Flo M"))
    for a, b, when, place in ((ed, flo, "1950", ""), (ed2, flo2, "May 5, 1950", "Boise")):
        family.link(con, a, "wife", b)
        events.save(con, None, tag="MARR", couple=(a, b), date_text=when, place=place)
    events.save(con, None, tag="MARR", couple=(ed2, flo2), date_text="May 5, 1975", kind="Vows again")
    people.merge(con, ed2, ed)
    people.merge(con, flo2, flo)
    assert [tuple(r) for r in con.execute("SELECT date, place, type FROM event ORDER BY sort_date")] == [
        ("5 MAY 1950", "Boise", None), ("5 MAY 1975", None, "Vows again")]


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
