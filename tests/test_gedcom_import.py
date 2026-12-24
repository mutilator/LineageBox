"""Family trees brought in: what another program's file says that the import must keep, or say it left out; and a
LineageBox export brought into another install's empty catalog, in both versions (docs/development.md)."""
import threading
import uuid

import pytest
from fastapi.testclient import TestClient

from lineagebox import db, documents, events, family, gedcom, gedcom_checks, gedcom_import, people
from lineagebox.config import Config
from lineagebox.web import app as webapp
from tests.conftest import LAN

HEAD = "0 HEAD\n1 GEDC\n2 VERS 5.5.1\n1 CHAR UTF-8\n"
VERSIONS = ("7.0", "5.5.1")


@pytest.fixture
def other(tmp_path):
    """Another install's empty catalog, for a tree to come back into."""
    root = tmp_path / "other"
    (root / "lib").mkdir(parents=True)
    c = db.connect(Config(share_root=root, folders=("lib",), data_dir=root / "data", update_repository=""))
    yield c
    c.close()


def bring(con, file):
    """A file (its records, or a whole export) brought in; the report."""
    raw = file if isinstance(file, bytes) else (HEAD + file + "\n0 TRLR\n").encode()
    return gedcom_import.apply(con, gedcom_import.start(con, "tree.ged", raw))


def add(con, name, sex=None):
    given, surname = events.split_name(name)
    pid = con.execute("INSERT INTO person(name, uid, sex, given_name, surname, names_checked) VALUES (?, ?, ?, ?, ?, 1)",
                      (name, str(uuid.uuid4()), sex, given, surname)).lastrowid
    con.commit()
    return pid


def one(con, sql, *args):
    return con.execute(sql, args).fetchone()[0]


# ---- bringing it in ------------------------------------------------------------------------------------------------

def test_an_import_pressed_twice_comes_in_once(con, cfg, monkeypatch):
    """Bring it in pressed again while the first is still working (the page reloaded, a proxy that gave up waiting):
    the second waits, and answers with the first one's report."""
    people = "\n".join(f"0 @I{n}@ INDI\n1 NAME {name} /Miller/" for n, name in enumerate(("Ada", "Ben", "Cora")))
    import_id = gedcom_import.start(con, "tree.ged", (HEAD + people + "\n0 TRLR\n").encode())
    both, check = threading.Barrier(2, timeout=10), gedcom_checks.check

    def slow(*args):  # both have looked the matches over before either writes
        items = check(*args)
        both.wait()
        return items

    monkeypatch.setattr(gedcom_checks, "check", slow)
    reports = []

    def press():
        mine = db.connect(cfg)
        try:
            reports.append(gedcom_import.apply(mine, import_id))
        finally:
            mine.close()

    presses = [threading.Thread(target=press) for _ in range(2)]
    [t.start() for t in presses]
    [t.join() for t in presses]
    assert one(con, "SELECT count(*) FROM person") == 3
    assert len(reports) == 2 and reports[0] == reports[1] and reports[0]["new"] == 3


def test_what_was_picked_on_the_page_is_brought_in_saved_or_not(con, cfg):
    """Bring it in sends who is who as the page shows it: a match changed without pressing Save these choices is
    followed, and one that needs a look first says that the choices are kept."""
    ada, rose, twin = add(con, "Ada Miller", "female"), add(con, "Rose Kerr", "female"), add(con, "Ida Baker", "female")
    web = TestClient(webapp.create_app(cfg), client=LAN)
    web.headers["X-Requested-With"] = "lineagebox"
    import_id = gedcom_import.start(con, "tree.ged", (HEAD + "0 @I1@ INDI\n1 NAME Ada /Miller/\n1 SEX F\n"
                                    "0 @I2@ INDI\n1 NAME Rosalind /Karr/\n1 SEX F\n0 TRLR\n").encode())
    assert gedcom_import.load(con, import_id)[2]["@I1@"]["choice"] == ada
    page = web.get(f"/family/import/{import_id}").text
    assert 'id="who-is-who"' in page and 'data-with="#who-is-who"' in page
    apply = f"/api/family/import/{import_id}/apply"
    r = web.post(apply, json={"@I1@": "new", "@I2@": "new", "name:@I1@": "Ida Baker", "name:@I1@_id": twin,
                              "name:@I2@": "Ida Baker", "name:@I2@_id": twin})
    assert r.status_code == 400 and "choices are saved" in r.json()["detail"]  # one person for two in the file
    r = web.post(apply, json={"@I1@": "new", "@I2@": "new", "name:@I1@": "", "name:@I2@": "Rose Kerr"})
    assert r.status_code == 200, r.text
    assert {r[0] for r in con.execute("SELECT name FROM person_name WHERE person_id = ?", (rose,))} == {"Rosalind Karr"}
    assert one(con, "SELECT count(*) FROM person") == 4  # the file's Ada is someone new
    assert web.post(apply, json={"@I1@": str(ada)}).status_code == 200  # brought in already: nothing more
    assert one(con, "SELECT count(*) FROM person") == 4 and gedcom_import.load(con, import_id)[2]["@I1@"]["choice"] is None
    # nor for a press that found it not yet brought in, and then had to wait for the first: "Ada Miller" is two people now
    gedcom_import.set_choices(con, import_id, {"@I1@": "Ada Miller", "@I2@": "new"})
    assert gedcom_import.load(con, import_id)[2]["@I2@"]["choice"] == rose
    r = web.post(f"/api/family/import/{import_id}/choices", json={"@I1@": str(ada)})
    assert r.status_code == 400 and "brought in already" in r.json()["detail"]


def test_a_choice_made_while_an_import_starts_is_the_one_brought_in(con, cfg, monkeypatch):
    ann = add(con, "Ann Baker", "female")
    import_id = gedcom_import.start(con, "tree.ged", (HEAD + "0 @I1@ INDI\n1 NAME Ann /Baker/\n1 SEX F\n0 TRLR\n"
                                                      ).encode())
    assert gedcom_import.load(con, import_id)[2]["@I1@"]["choice"] == ann
    check, seen = gedcom_checks.check, []

    def meanwhile(c, data, matches):
        if not seen:
            other = db.connect(cfg)
            gedcom_import.set_choices(other, import_id, {"@I1@": "new"})
            other.close()
        seen.append(matches["@I1@"]["choice"])
        return check(c, data, matches)

    monkeypatch.setattr(gedcom_checks, "check", meanwhile)
    assert gedcom_import.apply(con, import_id)["new"] == 1
    assert seen == [ann, None] and one(con, "SELECT count(*) FROM person WHERE name = 'Ann Baker'") == 2


def test_a_groups_long_name_doesnt_stop_an_import(con):
    long = "The " + "very " * 12 + "good friends of the lake house"
    report = bring(con, f"0 @I1@ INDI\n1 NAME Ada /Miller/\n1 _GROUP {long}\n1 _GROUP Teachers\n1 _GROUP\n"
                        f"0 @I2@ INDI\n1 NAME Ben /Baker/")
    groups = [r[0] for r in con.execute("SELECT name FROM person_group ORDER BY name")]
    assert groups[0] == "Teachers" and len(groups) == 2 and long.startswith(groups[1].rstrip("…")) and len(groups[1]) <= 60
    assert one(con, "SELECT count(*) FROM person") == 2
    assert len(report["skipped"]) == 1 and "Ada Miller" in report["skipped"][0]  # the group with no name


# ---- names ---------------------------------------------------------------------------------------------------------

def test_the_whole_surname_and_what_follows_it_come_in(con):
    """GEDCOM has places of their own for a surname's prefix (SPFX) and for Jr. and Sr. (NSFX), and a comma between
    two surnames; the name as it is written, with the surname between slashes, has them all."""
    bring(con, """0 @I1@ INDI
1 NAME Ludwig /van Beethoven/
2 GIVN Ludwig
2 SPFX van
2 SURN Beethoven
0 @I2@ INDI
1 NAME Pieter
2 GIVN Pieter
2 SPFX de
2 SURN Groot
0 @I3@ INDI
1 NAME John /Smith/ Jr.
2 GIVN John
2 SURN Smith
2 NSFX Jr.
0 @I4@ INDI
1 NAME John /Smith/ Sr.
0 @I5@ INDI
1 NAME Maria /Garcia Lopez/
2 SURN Garcia, Lopez
0 @I6@ INDI
1 NAME /Nagy/ Anna
2 GIVN Anna
2 SURN Nagy""")
    assert [tuple(r) for r in con.execute("SELECT name, given_name, surname FROM person ORDER BY id")] == [
        ("Ludwig van Beethoven", "Ludwig", "van Beethoven"), ("Pieter de Groot", "Pieter", "de Groot"),
        ("John Smith Jr.", "John", "Smith"), ("John Smith Sr.", "John", "Smith"),
        ("Maria Garcia Lopez", "Maria", "Garcia Lopez"), ("Anna Nagy", "Anna", "Nagy")]


def test_father_and_son_of_one_name_are_told_apart(con):
    smith = add(con, "John Smith", "male")
    both = "0 @I1@ INDI\n1 NAME John /Smith/ Jr.\n1 SEX M\n0 @I2@ INDI\n1 NAME John /Smith/ Sr.\n1 SEX M\n0 TRLR\n"
    just_one = both.split("0 @I2@")[0] + "0 TRLR\n"
    how = lambda file: {x: (m["choice"], m["how"]) for x, m in gedcom_import.load(  # noqa: E731
        con, gedcom_import.start(con, "tree.ged", (HEAD + file).encode()))[2].items()}
    assert how(just_one) == {"@I1@": (smith, "likely")}  # a John Smith, but which one isn't said
    assert how(both) == {"@I1@": (None, "unsure"), "@I2@": (None, "unsure")}  # they fit him alike
    con.execute("UPDATE person SET name = 'John Smith Sr.' WHERE id = ?", (smith,))
    son = add(con, "John Smith Jr.", "male")
    con.execute("UPDATE person SET given_name = 'John', surname = 'Smith' WHERE id = ?", (son,))
    con.commit()
    assert how(both) == {"@I1@": (son, "sure"), "@I2@": (smith, "sure")}


# ---- what the file says of each event ------------------------------------------------------------------------------

def test_an_events_notes_come_in_shared_ones_too(con):
    """Some programs (Gramps) write every note as a record of its own, which the event points at."""
    bring(con, """0 @I1@ INDI
1 NAME Ada /Miller/
1 SEX F
1 FAMS @F1@
1 BIRT
2 DATE 1901
2 NOTE @N1@
2 NOTE The doctor was late.
1 OCCU Teacher
2 NOTE @N9@
0 @I2@ INDI
1 NAME Tom /Miller/
1 SEX M
1 FAMS @F1@
0 @F1@ FAM
1 HUSB @I2@
1 WIFE @I1@
1 MARR
2 DATE 1920
2 NOTE @N2@
0 @N1@ NOTE Born in the barn,
1 CONT in the snow.
0 @N2@ NOTE It rained.""")
    notes = dict(con.execute("SELECT tag, note FROM event"))
    assert notes == {"BIRT": "Born in the barn,\nin the snow.\nThe doctor was late.", "MARR": "It rained.",
                     "OCCU": None}  # the note it points at isn't in the file


HOMES = """0 @I1@ INDI
1 NAME Ada /Miller/
1 _UID homes-1
1 RESI
2 NOTE A rented room.
1 RESI
2 PLAC Boston
1 RESI
2 PLAC Denver, Colorado
1 CENS
2 DATE 1920
2 PLAC Salem
2 NOTE With her sister.
1 CENS
2 DATE 1920
2 PLAC Lynn
1 CENS
2 DATE 1920
2 PLAC Lynn
1 CHR
2 DATE 1901
2 PLAC Salem"""


def places(con):
    return sorted((r[0], r[1] or "", r[2] or "") for r in con.execute("SELECT tag, place, note FROM event"))


def test_two_homes_of_one_date_are_two(con):
    """Events of one date, or of none, in different places are different events, and brought in again each finds its
    own; one written twice is one."""
    all_of_them = sorted([("RESI", "", "A rented room."), ("RESI", "Boston", ""), ("RESI", "Denver, Colorado", ""),
                          ("CENS", "Salem", "With her sister."), ("CENS", "Lynn", ""), ("CHR", "Salem", "")])
    assert bring(con, HOMES)["events"] == 6
    assert places(con) == all_of_them
    again = bring(con, HOMES)
    assert places(con) == all_of_them and (again["events"], again["conflicts"]) == (0, [])


def test_an_event_here_is_found_by_its_place(con):
    ada = add(con, "Ada Miller")
    con.execute("UPDATE person SET uid = 'homes-1' WHERE id = ?", (ada,))
    for tag, date, place in (("RESI", None, "Boston, Massachusetts"), ("RESI", None, "Denver"), ("CENS", "1920", None),
                             ("CHR", "1901", "Lynn")):
        con.execute("INSERT INTO event(person_id, tag, date, sort_date, place) VALUES (?, ?, ?, ?, ?)",
                    (ada, tag, date, date, place))
    con.commit()
    report = bring(con, HOMES)
    # Boston and Denver are said more or less fully, and the census with no place takes one of the two; the room and
    # the other census are new
    assert [p for tag, p, _ in places(con) if tag == "RESI"] == ["", "Boston, Massachusetts", "Denver"]
    assert [p for tag, p, _ in places(con) if tag == "CENS"] == ["Lynn", "Salem"]
    # someone is christened once: what is here stays, and the report says so
    assert [p for tag, p, _ in places(con) if tag == "CHR"] == ["Lynn"]
    assert report["conflicts"] == ["Ada Miller: christened in Salem in the file, Lynn here (kept)"]


@pytest.mark.parametrize("choice", ["keep", "theirs"])
@pytest.mark.parametrize("here", ["1859", "1861", "1870"])
def test_someone_is_born_once_whatever_the_file_says_twice(con, here, choice):
    """Other programs keep every birth date they were given: they are one birth, whichever of them is the one here,
    and with the file's chosen on the import page it is the one the page showed."""
    ada = add(con, "Ada Miller")
    con.execute("UPDATE person SET uid = 'twice-1' WHERE id = ?", (ada,))
    events.save(con, None, person_id=ada, tag="BIRT", date_text=here)
    con.commit()
    import_id = gedcom_import.start(con, "tree.ged", (HEAD + """0 @I1@ INDI
1 NAME Ada /Miller/
1 _UID twice-1
1 BIRT
2 DATE 1859
1 BIRT
2 DATE 1861
0 TRLR
""").encode())
    _, data, matches = gedcom_import.load(con, import_id)
    clash = next(i for i in gedcom_checks.check(con, data, matches) if i.key == "event:BIRT")
    gedcom_import.set_choices(con, import_id, {"resolve:@I1@:event:BIRT": choice, "confirm:@I1@": str(ada)})
    report = gedcom_import.apply(con, import_id)
    born = [r[0] for r in con.execute("SELECT date FROM event")]
    assert born == [clash.there if choice == "theirs" else here]
    assert bool(report["replaced"]) == (choice == "theirs") and (report["conflicts"] or choice == "theirs")


def test_a_wedding_said_twice_is_the_one_here(con):
    couple = """0 @I1@ INDI
1 NAME Ada /Miller/
1 _UID wed-1
0 @I2@ INDI
1 NAME Tom /Miller/
1 _UID wed-2
0 @F1@ FAM
1 HUSB @I2@
1 WIFE @I1@
"""
    bring(con, couple + "1 MARR\n2 DATE 1920\n2 PLAC Salem")
    bring(con, couple + "1 MARR\n2 PLAC Salem\n2 NOTE In the garden.\n1 MARR\n2 DATE 1920\n2 PLAC Salem, Oregon")
    assert [tuple(r) for r in con.execute("SELECT date, place, note FROM event")] == [("1920", "Salem", "In the garden.")]


FACTS = """0 @I1@ INDI
1 NAME Ada /Miller/
2 NPFX Dr.
1 SEX F
1 _UID facts-1
1 SSN 000-00-0000
1 BIRT
2 DATE 1901
2 NOTE Born in the barn.
1 DEAT
2 DATE 1980
2 AGE 79y
2 CAUS Old age
1 DSCR Tall, red hair
1 FACT Private, 3rd Infantry
2 TYPE Service
1 _MILT Nurse in the war
2 DATE 1943
1 _GRANGE Master
2 DATE 1950
1 _BADGE 12
1 CHRA
2 DATE 1930
1 RESI
2 ADDR 12 Main St
3 CONT Salem
1 NOTE Short.
1 NOTE A long account of her life.
0 @I2@ INDI
1 NAME Tom /Miller/
1 SEX M
1 _UID facts-2
0 @F1@ FAM
1 HUSB @I2@
1 WIFE @I1@
1 NOTE They met at a dance.
1 CENS
2 DATE 1920
2 PLAC Salem
0 @F2@ FAM
1 WIFE @I1@
1 MARR
2 DATE 1919
2 PLAC Lynn
1 NOTE He is not named in any letter.
0 @R1@ REPO
1 NAME The archive"""


def written(con):
    """Every event, note and name in the catalog, to look words up in and to compare."""
    return [[tuple(r) for r in con.execute(f"SELECT {cols} FROM {table} ORDER BY id")] for table, cols in (
        ("event", "tag, type, date, place, note"), ("person", "name, notes"), ("person_name", "name"))]


def test_facts_with_no_kind_here_are_other_events_and_the_rest_is_said(con):
    report = bring(con, FACTS)
    evts = {(t, k): (d, p, n) for t, k, d, p, n in written(con)[0]}
    assert evts == {("BIRT", None): ("1901", None, "Born in the barn."), ("DEAT", None): ("1980", None, "Cause: Old age"),
                    ("EVEN", "Description"): (None, None, "Tall, red hair"),
                    ("EVEN", "Service"): (None, None, "Private, 3rd Infantry"),
                    ("MILI", None): ("1943", None, "Nurse in the war"), ("EVEN", "Grange"): ("1950", None, "Master"),
                    ("EVEN", "Christened as an adult"): ("1930", None, None),
                    ("RESI", None): (None, "12 Main St, Salem", None),
                    ("EVEN", "Family note"): (None, None, "They met at a dance."),
                    ("EVEN", "In a census"): ("1920", "Salem", None),
                    ("EVEN", "Married"): ("1919", "Lynn", None)}  # with someone the file doesn't name: hers
    assert one(con, "SELECT notes FROM person WHERE uid = 'facts-1'") == (
        "Short.\nA long account of her life.\nHe is not named in any letter.")
    assert report["left"] == ["1 × AGE (ages), of events", "1 × NPFX (titles before a name), of names",
                              "1 × REPO (archives)", "1 × SSN (Social Security numbers), of people",
                              "1 × _BADGE, of people"]
    before = written(con)
    again = bring(con, FACTS)
    assert written(con) == before and [again[k] for k in ("new", "events", "notes", "names")] == [0, 0, 0, 0]


def test_notes_join_the_ones_here(con):
    """Of someone here already: a note is never written over, and what the file adds to it goes below."""
    ada = add(con, "Ada Miller", "female")
    con.execute("UPDATE person SET uid = 'facts-1', notes = 'Short, and by hand.', biography = 'Her story.' WHERE id = ?",
                (ada,))
    for tag, date, note in (("BIRT", "1901", None), ("DEAT", "1981", "In her sleep."), ("MILI", "1943", "@N1@")):
        con.execute("INSERT INTO event(person_id, tag, date, sort_date, note) VALUES (?, ?, ?, ?, ?)",
                    (ada, tag, date, date, note))
    con.commit()
    report = bring(con, FACTS + "\n0 @I3@ INDI\n1 NAME Ben /Miller/")
    notes = {r[0]: r[1] for r in con.execute("SELECT tag, note FROM event WHERE tag != 'EVEN'")}
    assert notes["BIRT"] == "Born in the barn."
    assert notes["MILI"] == "Nurse in the war"  # in place of the note's number in an older import's file
    assert notes["DEAT"] == "In her sleep."  # another date: what is here stays, and the report has the file's words
    assert report["conflicts"] == [
        "Ada Miller: died 1980 in the file, 1981 here (kept). Its note in the file: “Cause: Old age”"]
    assert one(con, "SELECT notes FROM person WHERE id = ?", ada) == (
        "Short, and by hand.\nA long account of her life.\nHe is not named in any letter.")


def test_the_import_page_says_what_did_not_come_in(con, cfg):
    import_id = gedcom_import.start(con, "tree.ged", (HEAD + FACTS + "\n0 TRLR\n").encode())
    gedcom_import.apply(con, import_id)
    page = TestClient(webapp.create_app(cfg), client=LAN).get(f"/family/import/{import_id}").text
    assert "1 × SSN (Social Security numbers), of people" in page and "Notes and life stories added: 2" in page


def test_what_a_file_says_did_not_happen_is_not_brought_in(con):
    """Some programs write "not divorced" and "not dead" as events with N for their payload."""
    report = bring(con, """0 @I1@ INDI
1 NAME Ada /Miller/
1 DEAT N
1 EVEN N
2 TYPE Served on a jury
0 @I2@ INDI
1 NAME Tom /Baker/
1 DEAT Y
0 @F1@ FAM
1 HUSB @I2@
1 WIFE @I1@
1 MARR
2 DATE 1990
1 DIV N""")
    assert dict(con.execute("SELECT name, deceased FROM person")) == {"Ada Miller": 0, "Tom Baker": 1}
    assert tuple(con.execute("SELECT current, married FROM partner").fetchone()) == (1, 1)
    assert sorted(r[0] for r in con.execute("SELECT tag FROM event")) == ["DEAT", "EVEN", "MARR"]
    assert report["left"] == ["1 × NO (what did not happen), of families", "1 × NO (what did not happen), of people"]


# ---- a LineageBox export brought into another catalog -------------------------------------------------------------

@pytest.mark.parametrize("version", VERSIONS)
def test_every_paragraph_of_a_life_story_comes_back_whole(con, cfg, other, version):
    """5.5.1 cuts lines over 200 characters into CONC lines, which go one level under the NOTE like its CONT lines:
    under the CONT, any program that follows the levels loses the rest of the paragraph."""
    pid = add(con, "Ada Miller", "female")
    story = "She was born on the farm.\n" + "She taught at the village school for years. " * 12 + "THE END\nand more."
    birth = "Born at home.\n" + "The doctor came through the snow on a sleigh. " * 9 + "All well."
    con.execute("UPDATE person SET biography = ? WHERE id = ?", (story, pid))
    con.execute("INSERT INTO event(person_id, tag, date, sort_date, note) VALUES (?, 'BIRT', '1901', '1901', ?)",
                (pid, birth))
    con.commit()
    data = gedcom.export(con, cfg, version)[0]
    bring(other, data)
    assert one(other, f"SELECT {'biography' if version == '7.0' else 'notes'} FROM person") == story
    assert one(other, "SELECT note FROM event") == birth
    level = 0
    for line in data.decode("utf-8-sig").splitlines():  # each CONT and CONC is one level under the line it is of
        at, tag = int(line.split()[0]), line.split()[1]
        assert at == level + 1 if tag in ("CONT", "CONC") else at <= level + 1, line
        level = level if tag in ("CONT", "CONC") else at


@pytest.mark.parametrize("version", VERSIONS)
def test_couples_come_back_as_they_are_to_each_other(con, cfg, other, version):
    """Whether a couple are together still: GEDCOM says so of no couple but the divorced, and of those who married
    each other again only by the dates."""
    couples = {"Ann Ash, Bob Ash": (0, "partner", ()), "Cleo Birch, Dan Birch": (0, "dating", ()),
               "Eve Cole, Finn Cole": (1, "dating", ()), "Gail Dunn, Hal Dunn": (1, "partner", ()),
               "Iris Elm, Jack Elm": (0, "married", ()), "Kay Frost, Leo Frost": (1, "married", ()),
               "May Gray, Ned Gray": (1, "married", (("MARR", "1920"), ("DIV", "1930"), ("MARR", "1935"))),
               "Ona Hart, Pat Hart": (0, "married", (("MARR", "1920"), ("DIV", "1930"), ("MARR", "1935"))),
               "Quin Ives, Ray Ives": (1, "married", (("MARR", "1920"), ("DIV", None))),
               "Sue Jay, Tom Jay": (0, "married", (("MARR", "1920"), ("MARR", "12 MAY 1921"), ("DIV", "1930")))}
    for names, (current, bond, evts) in couples.items():
        a, b = (add(con, name, sex) for name, sex in zip(names.split(", "), ("female", "male")))
        family.add_partner(con, a, b, bool(current), bond)
        for tag, date in evts:
            events.save(con, None, tag=tag, couple=(a, b), date_text=date or "")
    con.commit()

    def dump(c):
        return {f"{r['one']}, {r['two']}": (r["current"], r["married"], r["dating"], r["evts"]) for r in c.execute(
            """SELECT x.name AS one, y.name AS two, p.*, (SELECT group_concat(tag || coalesce(' ' || date, ''), '; ')
                                                          FROM (SELECT * FROM event e WHERE e.couple_a = p.a
                                                                AND e.couple_b = p.b AND (e.tag != 'DIV' OR e.date)
                                                                ORDER BY sort_date)) AS evts
               FROM partner p JOIN person x ON x.id = p.a JOIN person y ON y.id = p.b ORDER BY x.name""")}

    data = gedcom.export(con, cfg, version)[0]
    report = bring(other, data)
    assert dump(other) == {" ".join(k.split()): v for k, v in dump(con).items()} and report["conflicts"] == []
    before = dump(other)
    assert bring(other, data)["conflicts"] == [] and dump(other) == before


@pytest.mark.parametrize("version", VERSIONS)
def test_parents_who_arent_a_couple_dont_become_one(con, cfg, other, version):
    """Two people entered as someone's parents and nothing else of each other; and a widower married again, whose late
    wife stays his wife whichever of the two weddings comes first in the file."""
    kit, rosa, joe, tom, sue, ada = (add(con, name, sex) for name, sex in (
        ("Kit Baker", None), ("Rosa Baker", "female"), ("Joe Hall", "male"), ("Tom Miller", "male"),
        ("Sue Miller", "female"), ("Ada Miller", "female")))
    for parent in (rosa, joe):
        family.add_parent(con, kit, parent)
    events.save(con, None, person_id=ada, tag="DEAT", date_text="1950")
    events.sync_person(con, ada)
    family.add_partner(con, tom, ada, True, "married")
    family.add_partner(con, tom, sue, True, "married")
    con.commit()
    couples = lambda c: sorted((x, y, current) for x, y, current in c.execute(  # noqa: E731
        """SELECT min(x.name, y.name), max(x.name, y.name), current FROM partner p JOIN person x ON x.id = p.a
           JOIN person y ON y.id = p.b"""))
    assert couples(con) == [("Ada Miller", "Tom Miller", 1), ("Sue Miller", "Tom Miller", 1)]
    data = gedcom.export(con, cfg, version)[0]
    for c in (other, con):
        report = bring(c, data)
        assert couples(c) == [("Ada Miller", "Tom Miller", 1), ("Sue Miller", "Tom Miller", 1)]
        assert one(c, "SELECT count(*) FROM parent") == 2 and report["conflicts"] == []


@pytest.mark.parametrize("version", VERSIONS)
def test_every_foster_parent_comes_back(con, cfg, other, version):
    """One home after another: a family in the file has two parents at the most."""
    kit, tom, ada, fay, sue = (add(con, name) for name in (
        "Kit Baker", "Tom Miller", "Ada Miller", "Fay Foster", "Sue Hall"))
    for parent in (tom, fay, ada, sue):
        family.add_parent(con, kit, parent, pedi="foster")
    family.add_partner(con, tom, ada, True, "married")
    con.commit()
    data = gedcom.export(con, cfg, version)[0]
    for c in (other, con):
        bring(c, data)
        assert sorted(tuple(r) for r in c.execute("""SELECT p.name, x.pedi FROM parent x
                                                     JOIN person p ON p.id = x.parent_id""")) == [
            (name, "foster") for name in ("Ada Miller", "Fay Foster", "Sue Hall", "Tom Miller")]
        assert one(c, "SELECT count(*) FROM partner") == 1


def test_a_couple_who_married_again_after_a_divorce(con):
    """In another program's file, by the dates; brought in again, their second wedding is no clash with the first."""
    file = """0 @I1@ INDI
1 NAME Ada /Miller/
1 _UID wed-1
0 @I2@ INDI
1 NAME Tom /Miller/
1 _UID wed-2
0 @F1@ FAM
1 HUSB @I2@
1 WIFE @I1@
1 MARR
2 DATE 1935
2 PLAC Salem
1 DIV
2 DATE 3 MAY 1930
1 MARR
2 DATE 1920
2 PLAC Lynn"""
    bring(con, file)
    assert tuple(con.execute("SELECT current, married FROM partner").fetchone()) == (1, 1)
    evts = [tuple(r) for r in con.execute("SELECT tag, date, place FROM event ORDER BY sort_date")]
    assert evts == [("MARR", "1920", "Lynn"), ("DIV", "3 MAY 1930", None), ("MARR", "1935", "Salem")]
    import_id = gedcom_import.start(con, "tree.ged", (HEAD + file + "\n0 TRLR\n").encode())
    _, data, matches = gedcom_import.load(con, import_id)
    assert gedcom_checks.check(con, data, matches) == []
    assert gedcom_import.apply(con, import_id)["conflicts"] == []
    assert [tuple(r) for r in con.execute("SELECT tag, date, place FROM event ORDER BY sort_date")] == evts


@pytest.mark.parametrize("version", VERSIONS)
def test_the_name_the_family_uses_comes_back(con, cfg, other, version):
    joe = add(con, "Grandpa Joe", "male")
    con.execute("UPDATE person SET given_name = 'Joseph', surname = 'Baker' WHERE id = ?", (joe,))
    jr = add(con, "John van Dyke Jr.", "male")
    con.execute("UPDATE person SET given_name = 'John', surname = 'van Dyke' WHERE id = ?", (jr,))
    con.execute("INSERT INTO person_name(person_id, name, given_name, surname, type) VALUES "
                "(?, 'Johnny Berg III', 'Johnny', 'Berg', 'aka')", (jr,))
    rose = add(con, "Rose Kerr", "female")
    con.execute("INSERT INTO person_name(person_id, name, given_name, surname, type) VALUES "
                "(?, 'Holt', '', 'Holt', 'birth')", (rose,))  # her maiden name, and no more of it
    con.execute("INSERT INTO person(name, uid, surname, names_checked) VALUES ('Berg', 'berg-1', 'Berg', 1)")
    con.commit()
    data = gedcom.export(con, cfg, version)[0]
    bring(other, data)
    assert [tuple(r) for r in other.execute("""SELECT p.name, p.surname, n.name, n.type FROM person p
                                               LEFT JOIN person_name n ON n.person_id = p.id ORDER BY p.id""")] == [
        ("Joseph Baker", "Baker", "Grandpa Joe", "aka"), ("John van Dyke Jr.", "van Dyke", "Johnny Berg III", "aka"),
        ("Rose Kerr", "Kerr", "Holt", "birth"), ("Berg", "Berg", None, None)]
    names = [tuple(r) for r in con.execute("SELECT person_id, name FROM person_name")]
    bring(con, data)  # and back into the same catalog, nothing is new
    assert [tuple(r) for r in con.execute("SELECT person_id, name FROM person_name")] == names


def everything(con):
    """The whole tree as plain rows, by name, to compare two catalogs."""
    names = dict(con.execute("SELECT id, name FROM person"))
    who = lambda ids: tuple(sorted(names[i] for i in ids if i))  # noqa: E731
    rows = lambda sql: [tuple(r) for r in con.execute(sql)]  # noqa: E731
    return {"people": sorted(rows("SELECT name, given_name, surname, sex, deceased, biography, notes FROM person"), key=str),
            "names": sorted((names[p], *r) for p, *r in rows("SELECT person_id, name, type FROM person_name")),
            "events": sorted([(who(r[:3]), *r[3:]) for r in rows(
                "SELECT person_id, couple_a, couple_b, tag, type, date, sort_date, place, note FROM event")], key=str),
            "couples": sorted((who(r[:2]), *r[2:]) for r in rows("SELECT a, b, current, married, dating FROM partner")),
            "parents": sorted((names[c], names[p], how) for c, p, how in rows("SELECT child_id, parent_id, pedi FROM parent")),
            "siblings": sorted(who(r) for r in rows("SELECT a, b FROM sibling")),
            "relations": sorted((names[a], names[b], k) for a, b, k in rows("SELECT person_id, of_id, kind FROM relation")),
            "groups": sorted((names[p], g) for p, g in rows("SELECT person_id, name FROM person_group")),
            "sources": sorted(rows("""SELECT s.title, s.author, s.publication, s.note, c.page, c.person_id IS NULL
                                      FROM source s LEFT JOIN source_citation c ON c.source_id = s.id"""), key=str)}


@pytest.fixture
def tree(con):
    """A family with some of everything a tree can hold."""
    ids = {name: add(con, name, sex) for name, sex in (
        ("Ada Miller", "female"), ("Tom Miller", "male"), ("Søren Ødegård", "male"), ("山田 太郎", "male"),
        ("Rosa Baker", "female"), ("Joe Baker", "male"), ("Kit Baker", None), ("Ann Lee", "female"), ("Bea Lee", "female"),
        ("Fay Foster", "female"), ("Sid Berg", None), ("Una Berg", None), ("Rex", None), ("Bud Hall", "male"))}

    def event(who, tag, date="", place="", kind="", note=""):
        who = [ids[w] for w in who.split(" + ")]
        events.save(con, None, tag=tag, date_text=date, place=place, kind=kind, note=note,
                    **{"person_id": who[0]} if len(who) == 1 else {"couple": tuple(who)})

    for a, b, current, bond in (("Ada Miller", "Tom Miller", True, "married"), ("Ann Lee", "Bea Lee", True, "married"),
                                ("Rosa Baker", "Bud Hall", False, "partner"), ("Rosa Baker", "Joe Baker", True, "dating")):
        family.add_partner(con, ids[a], ids[b], current, bond)
    long = " ".join(["She taught at the village school for years, and wrote it all down."] * 7)
    event("Ada Miller", "BIRT", "about 1901", "Bergen, Norway", note=f"Born at home.\n{long}\n\n@ the farm")
    event("Ada Miller", "DEAT", "before 1980")
    for place in ("Boston", "Denver", "Denver, Colorado"):
        event("Ada Miller", "RESI", "", place)
    event("Ada Miller", "RESI", "1920", "Salem", kind="Rented a room")
    event("Ada Miller", "OCCU", "from 1920 to 1930", "", "Teacher", "one\n\n  two")
    event("Ada Miller", "EVEN", "1950", "", "Moved to Oregon")
    event("Ada Miller", "EVEN", "1951", "", "Moved again", "to Lynn")
    event("Tom Miller", "BIRT", "between 1900 and 1902")
    event("Tom Miller", "CENS")
    event("Tom Miller", "BURI", "1970", "Elmwood")
    event("Ada Miller + Tom Miller", "ENGA", "1919")
    event("Ada Miller + Tom Miller", "MARR", "1920", "Oslo")
    event("Ada Miller + Tom Miller", "DIV", "1930")
    event("Ada Miller + Tom Miller", "MARR", "1935", "Paris")
    event("Ada Miller + Tom Miller", "EVEN", "1940", "", "Golden years", "in the sun")
    for parent, how in (("Rosa Baker", "birth"), ("Ann Lee", "adopted"), ("Bea Lee", "adopted"), ("Fay Foster", "foster")):
        family.add_parent(con, ids["Kit Baker"], ids[parent], pedi=how)
    family.add_sibling(con, ids["Sid Berg"], ids["Una Berg"])
    for a, kind, b in (("Bud Hall", "best friend", "Tom Miller"), ("Bud Hall", "friend", "Ada Miller"),
                       ("Rex", "pet", "Tom Miller"), ("Bud Hall", "godfather", "Kit Baker"),
                       ("Joe Baker", "godparent", "Kit Baker"), ("Bud Hall", "coworker", "Ada Miller")):
        con.execute("INSERT INTO relation(person_id, of_id, kind) VALUES (?, ?, ?)", (ids[a], ids[b], kind))
    people.add_to_group(con, ids["Bud Hall"], "Teachers")
    for name, kind in (("Ada Baker", "birth"), ("Addie", "nickname"), ("Ada van Dyke", "married")):
        events.add_name(con, ids["Ada Miller"], name, kind)
    con.execute("UPDATE person SET biography = ?, notes = ? WHERE id = ?",
                ("Her story.\n\n0 @I9@ INDI", "@home a lot\nnote b @me", ids["Ada Miller"]))
    bible = documents.save_source(con, None, "Family Bible", "R. Baker", "Boston, 1890", "line one\nline two")
    documents.cite_source(con, bible, f"p:{ids['Ada Miller']}", "p. 3")
    documents.cite_source(con, bible, f"e:{one(con, 'SELECT id FROM event ORDER BY id')}", "p. 4")
    documents.save_source(con, None, "Of nobody yet", "", "", "")
    con.commit()
    return ids


@pytest.mark.parametrize("version", VERSIONS)
def test_a_whole_tree_comes_back_as_it_was(con, cfg, other, tree, version):
    whole = everything(con)
    data = gedcom.export(con, cfg, version)[0]
    report = bring(other, data)
    there = everything(other)
    if version == "5.5.1":  # no mark for a life story there: it comes back as the first of the notes
        *_, story, notes = next(p for p in whole["people"] if p[0] == "Ada Miller")
        whole["people"] = [(*p[:5], None, f"{story}\n{notes}") if p[0] == "Ada Miller" else p for p in whole["people"]]
    assert there == whole
    assert report["conflicts"] == report["skipped"] == report["left"] == []
    # brought in once more, there or where it came from, it adds nothing
    here = everything(con)
    for c, was in ((other, there), (con, here)):
        again = bring(c, data)
        assert everything(c) == was
        assert [again[k] for k in ("new", "names", "events", "links", "notes", "sources", "conflicts")] == [0] * 6 + [[]]


@pytest.mark.parametrize("version", VERSIONS)
def test_two_papers_of_one_title_stay_two(con, cfg, other, version):
    """Where the photos of them aren't, a tree's documents come in as sources: Ada's letter isn't Ben's, whatever the
    two are called."""
    for n, name in enumerate(("Ada Miller", "Ben Baker"), 1):
        image = con.execute("INSERT INTO image(sha256, format, width, height, stage) VALUES (?, 'jpeg', 4, 3, 1)",
                            (f"{n:064x}",)).lastrowid
        documents.save(con, image, "Letter", "")
        documents.cite(con, image, f"p:{add(con, name)}")
    con.commit()
    data = gedcom.export(con, cfg, version)[0]
    for _ in range(2):  # and brought in again, each finds its own
        bring(other, data)
        assert [tuple(r) for r in other.execute("""SELECT p.name, s.title, c.source_id FROM source_citation c
                                                   JOIN source s ON s.id = c.source_id JOIN person p ON p.id = c.person_id
                                                   ORDER BY p.id""")] == [
            ("Ada Miller", "Letter", 1), ("Ben Baker", "Letter", 2)]


def test_a_551_file_with_its_long_lines_a_level_too_deep_is_read_whole(con):
    """As LineageBox wrote them up to 1.16.2: a tree kept from then has its paragraphs whole all the same."""
    bring(con, "0 @I1@ INDI\n1 NAME Ada /Miller/\n1 NOTE Born on the farm.\n2 CONT She taught for thi\n3 CONC rty years\n"
               "3 CONC , all told.\n2 CONT THE END\n1 SEX F")
    assert one(con, "SELECT notes FROM person") == "Born on the farm.\nShe taught for thirty years, all told.\nTHE END"
    assert one(con, "SELECT sex FROM person") == "female"
