"""Reading writing into the family tree (family_reader.py): what the AI's answer is taken to mean, who in it is who in
the tree, the changes offered, making the ticked ones, and the pages. The AI is never asked: its answer is the one the
prompt shows it, or one with the mistakes small models make."""
import base64
import copy
import html
import io
import json
import sqlite3
import threading
from collections import Counter

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from lineagebox import events, family, family_reader as fr, gedcom, llm
from lineagebox.web import app as webapp
from lineagebox.web.routes import reading as reading_routes
from tests.conftest import LAN

READ_BESIDE = reading_routes._read_beside  # as the site does it, in a thread: the client fixture reads at once
APP = {"X-Requested-With": "lineagebox"}
SOURCE = "https://news.example.com/obituaries/peggy-miller"
TEXT = fr.EXTRACT_SYSTEM.split("Text:\n", 1)[1].split("\nAnswer:", 1)[0]
ANSWER = json.loads(fr.EXTRACT_SYSTEM.split("Answer:\n", 1)[1])


def person(con, name, sex=None, given=None, surname=None):
    return con.execute("INSERT INTO person(name, sex, given_name, surname, names_checked) VALUES (?, ?, ?, ?, 1)",
                       (name, sex, given, surname)).lastrowid


@pytest.fixture
def tree(con):
    """Peggy's family as the tree has it before her obituary: her (born 1931, not 2 June 1930), her husband Tom, her
    father by the name he went by (Bud), her daughter Susan, Susan's husband, and her son James; and a Susan Carter
    who is someone else."""
    ids = {
        "peggy": person(con, "Peggy Miller", "female", "Margaret", "Miller"),
        "tom": person(con, "Tom Miller", "male", "Tom", "Miller"),
        "bud": person(con, "Bud Baker", "male", "Bud", "Baker"),
        "susan": person(con, "Susan Carter", "female", "Susan", "Carter"),
        "david": person(con, "David Carter", "male", "David", "Carter"),
        "james": person(con, "James Miller", "male", "James", "Miller"),
        "other_susan": person(con, "Susan Carter (Ohio)", "female", "Susan", "Carter"),
    }
    events.save(con, None, tag="BIRT", person_id=ids["peggy"], date_text="1931")
    for child, parent in (("peggy", "bud"), ("susan", "peggy"), ("susan", "tom"), ("james", "peggy"),
                          ("james", "tom")):
        con.execute("INSERT INTO parent(child_id, parent_id) VALUES (?, ?)", (ids[child], ids[parent]))
    for a, b in (("peggy", "tom"), ("susan", "david")):
        x, y = sorted((ids[a], ids[b]))
        con.execute("INSERT INTO partner(a, b, current, married) VALUES (?, ?, 1, 1)", (x, y))
    con.commit()
    return ids


def named(x, given, surname, sex, word="", of="", living="living", **more):
    """Someone as the AI lists them."""
    return {"id": x, "given": given, "surname": surname, "sex": sex, "living": living, "is": word, "of": of,
            "born": "", "died": "", **more}


def answered(*people, kind="obituary", marriages=(), **more):
    return {"kind": kind, "written": "", "about": {}, "people": list(people), "marriages": list(marriages), **more}


def parents_in(found):
    """{first name: the first names of the parents the reading links them to}."""
    name = {p["id"]: p["given"].split()[0] for p in found["people"]}
    out = {}
    for a, kind, b in fr._links(found):
        if kind == "parent":
            out.setdefault(name[b], set()).add(name[a])
    return out


def read(con, answer=ANSWER):
    found = fr.tidy(copy.deepcopy(answer))
    return found, fr.match(con, found)


def test_what_the_answer_is_taken_to_mean():
    found = fr.tidy(copy.deepcopy(ANSWER))
    p = {x["id"]: x for x in found["people"]}
    assert found["written"] == "3 MAR 2015" and found["kind"] == "obituary"
    facts = {f["tag"]: f for f in p["p1"]["facts"]}
    assert (facts["BIRT"]["date"], facts["BIRT"]["place"]) == ("2 JUN 1930", "Lima, Ohio, USA")
    assert facts["DEAT"]["note"] == "At Mercy Hospital"
    assert facts["BURI"]["place"] == "Oak Hill Cemetery, Lakeview, Ohio, USA"
    assert (facts["OCCU"]["type"], facts["OCCU"]["note"]) == ("School cook for 25 years", None)
    # those who had died before her, with no date given: before the obituary
    assert [f["date"] for f in p["p2"]["facts"]] == ["BEF 3 MAR 2015"]
    assert [f["date"] for f in p["p4"]["facts"]] == ["2001"]
    # where those living lived, then
    assert [(f["tag"], f["date"], f["place"]) for f in p["p5"]["facts"]] == [("RESI", "2015", "Dayton, Ohio, USA")]
    # surnames the notice leaves out: her sister Alice was born a Baker, her daughter Susan a Miller (her father's)
    assert (p["p12"]["surname"], p["p12"]["guessed"]) == ("Baker", ["surname"])
    assert p["p5"]["birth_surname"] == "Miller"
    assert found["marriages"][0]["date"] == "5 MAY 1951"


def test_the_mistakes_small_models_make_are_put_right():
    answer = {"kind": "obituary", "written": "2012", "people": [
        {"id": "p1", "given": "Henry", "surname": "Baker", "sex": "male", "living": "deceased", "died": "May 1, 2012"},
        {"id": "p2", "given": "Ann", "surname": "Jones", "sex": "female", "living": "deceased", "is": "wife",
         "of": "p1"},
        {"id": "p3", "given": "Susan", "surname": "Carter", "sex": "female", "living": "living", "is": "daughter",
         "of": "p1"},
        # given to the daughter by the surname, where the obituary lists him as Henry's
        {"id": "p4", "given": "Ben", "surname": "Carter", "sex": "male", "living": "living", "is": "grandson",
         "of": "p3"},
        {"id": "p5", "given": "John", "surname": "Baker", "sex": "male", "living": "living", "is": "son", "of": "p1"},
        # "John (Marty) Baker": Marty made a husband from the first name
        {"id": "p6", "given": "Marty", "surname": "Baker", "sex": "male", "living": "living", "is": "husband",
         "of": "p5"},
        {"id": "p7", "given": "Walter", "surname": "Baker", "sex": "male", "living": "deceased", "is": "father",
         "of": "p1"},
        {"id": "p8", "given": "Edna", "surname": "Baker", "sex": "female", "living": "deceased", "is": "mother",
         "of": "p1"}],
        "marriages": [{"a": "p1", "b": "p2", "date": "June 1, 1950"}]}
    found = fr.tidy(answer)
    p = {x["id"]: x for x in found["people"]}
    assert ["p4", "grandson", "p1"] in found["relatives"]
    assert ["p6", "spouse", "p5"] in found["relatives"] and p["p6"]["sex"] is None and p["p5"]["sex"] is None
    assert (p["p2"]["surname"], p["p2"]["birth_surname"]) == ("Baker", "Jones")  # "Henry married Ann Jones"
    assert ["p7", "husband", "p8"] in found["relatives"]  # his parents, a couple


def test_a_couple_told_both_ways_is_one_link():
    answer = {"kind": "obituary", "people": [
        {"id": "p1", "given": "Ann", "surname": "Baker", "sex": "female", "living": "deceased"},
        {"id": "p2", "given": "Susan", "surname": "Carter", "sex": "female", "living": "living", "is": "daughter",
         "of": "p1", "also": [{"is": "wife", "of": "p3"}]},
        {"id": "p3", "given": "David", "surname": "Carter", "sex": "male", "living": "living", "is": "husband",
         "of": "p2"}]}
    links = fr._links(fr.tidy(answer))
    assert [link for link in links if link[1] != "parent"] == [("p2", "partner", "p3")]


def test_the_answer_is_checked_against_the_text():
    text = ("Ann Baker died. She is survived by her brother Tom Baker, her daughter Jane (Rick Lee) Miller, and her "
            "dear friends Rose and Mabel. She was preceded in death by her sister Joyce Spoor.")
    answer = {"kind": "obituary", "people": [
        {"id": "p1", "given": "Ann", "surname": "Baker", "sex": "female", "living": "deceased"},
        {"id": "p2", "given": "Tom", "surname": "Baker", "sex": "male", "living": "living", "is": "brother",
         "of": "p1"},
        {"id": "p3", "given": "Jane", "surname": "Miller", "sex": "female", "living": "living", "is": "daughter",
         "of": "p1"},
        {"id": "p4", "given": "Rick", "surname": "Miller", "sex": "male", "living": "living", "is": "husband",
         "of": "p3"},
        {"id": "p5", "given": "Rose", "surname": "", "sex": "female", "living": "living", "is": "daughter",
         "of": "p1"},
        {"id": "p6", "given": "Mabel", "surname": "", "sex": "female", "living": "living", "is": "daughter",
         "of": "p1"},
        {"id": "p7", "given": "Joyce", "surname": "Spoor", "sex": "female", "living": "deceased", "is": "sister",
         "of": "p1"},
        {"id": "p8", "given": "Spoor", "surname": "", "sex": "male", "living": "deceased", "is": "husband",
         "of": "p7"}]}
    found = fr.tidy(answer, text=text)
    p = {x["id"]: x for x in found["people"]}
    assert set(p) == {"p1", "p2", "p3", "p4", "p7"}  # the friends, and the husband made of a surname, are out
    assert p["p4"]["surname"] == "Lee" and ["p4", "partner", "p3"] in found["relatives"]
    assert p["p7"]["birth_surname"] == ""  # Ann may have married into Baker: her sister's birth name isn't known


def test_a_notice_that_never_names_whom_it_is_about_keeps_them():
    """A funeral card's notice that starts "Beloved wife of Albert Baker": the AI gives the one it is about no name at
    all. They are still the one it is about, not a husband or wife made of an empty surname, and their family stays
    theirs (before 1.15.0 they were left out, and the reading pointed at no one)."""
    text = "Beloved wife of Albert Baker, predeceased 1979. Loving mother of Gerry Baker and Cheryl Miller."
    answer = {"kind": "obituary", "people": [
        {"id": "p1", "given": "", "surname": "", "sex": "female", "living": "deceased", "is": "wife", "of": "p2",
         "also": [{"is": "mother", "of": "p3"}, {"is": "mother", "of": "p4"}]},
        {"id": "p2", "given": "Albert", "surname": "Baker", "sex": "male", "living": "deceased", "is": "husband",
         "of": "p1"},
        {"id": "p3", "given": "Gerry", "surname": "Baker", "sex": "male", "living": "living", "is": "son", "of": "p1"},
        {"id": "p4", "given": "Cheryl", "surname": "Miller", "sex": "female", "living": "living", "is": "daughter",
         "of": "p1"}]}
    found = fr.tidy(answer, text=text)
    assert found["about"] == "p1" and [p["id"] for p in found["people"]] == ["p1", "p2", "p3", "p4"]
    assert ["p3", "son", "p1"] in found["relatives"] and ["p4", "daughter", "p1"] in found["relatives"]


def test_someone_named_once_but_listed_twice_is_one_person():
    """"Mark (Lisa) Miller" names Lisa once, so a second Lisa Miller listed as a granddaughter is the same Lisa, and
    the first listing's relationship stands. Two Johns written twice stay two people."""
    text = ("George and Helen Miller are the parents of Mark (Lisa) Miller and of John Miller. John Miller Jr. is "
            "their grandson.")
    answer = {"kind": "anniversary", "people": [
        {"id": "p1", "given": "George", "surname": "Miller", "sex": "male", "is": "husband", "of": "p2"},
        {"id": "p2", "given": "Helen", "surname": "Miller", "sex": "female", "is": "wife", "of": "p1"},
        {"id": "p3", "given": "Mark", "surname": "Miller", "sex": "male", "is": "son", "of": "p1"},
        {"id": "p4", "given": "Lisa", "surname": "Miller", "sex": "female", "is": "wife", "of": "p3"},
        {"id": "p5", "given": "John", "surname": "Miller", "sex": "male", "is": "son", "of": "p1"},
        {"id": "p6", "given": "Lisa", "surname": "Miller", "sex": "female", "is": "granddaughter", "of": "p1"},
        {"id": "p7", "given": "John", "surname": "Miller", "sex": "male", "is": "grandson", "of": "p1"}]}
    found = fr.tidy(answer, text=text)
    assert [p["id"] for p in found["people"]] == ["p1", "p2", "p3", "p4", "p5", "p7"]
    assert not [r for r in found["relatives"] if r[0] == "p4" and r[2] == "p1"]


def test_each_model_reads_by_the_instructions_it_was_tuned_with():
    """ministral-3, the default before 1.15.0, keeps the instructions and the answer's form it was tuned with; qwen3.5
    and any other model read by the newer ones, which make them say how everyone is related."""
    for name in ("ministral-3", "ministral-3:latest", "Ministral-3:3b", "library/ministral-3"):
        assert fr.instructions(name) == (fr.EXTRACT_SYSTEM_MINISTRAL, fr.SCHEMA_MINISTRAL)
    for name in ("qwen3.5:4b", "qwen3.5:9b", "gemma3:12b"):
        assert fr.instructions(name) == (fr.EXTRACT_SYSTEM, fr.SCHEMA)
    assert "is" in fr.SCHEMA["properties"]["people"]["items"]["required"]
    assert "is" not in fr.SCHEMA_MINISTRAL["properties"]["people"]["items"]["required"]
    for system in (fr.EXTRACT_SYSTEM, fr.EXTRACT_SYSTEM_MINISTRAL):  # each example is an answer of its own form
        assert json.loads(system.split("Answer:\n", 1)[1])["people"][0]["id"] == "p1"


def test_pallbearers_and_bridesmaids_are_not_family_unless_the_text_says_so():
    """Someone named only as a pallbearer or a bridesmaid is left out, however the AI related them (a model told to
    say how everyone is related makes pallbearers sons); a grandson who is a pallbearer is the grandson the text says."""
    text = ("Rose Baker died. Her son Tom Baker survives her. Pallbearers: Mike Baker, Steve Lenhart and her grandson "
            "Jim Baker. Bridesmaids at her wedding were Amy Jensen and Ruth Ortiz.")
    answer = {"kind": "obituary", "people": [
        {"id": "p1", "given": "Rose", "surname": "Baker", "sex": "female", "living": "deceased"},
        {"id": "p2", "given": "Tom", "surname": "Baker", "sex": "male", "living": "living", "is": "son", "of": "p1"},
        {"id": "p3", "given": "Mike", "surname": "Baker", "sex": "male", "living": "living", "is": "son", "of": "p1"},
        {"id": "p4", "given": "Steve", "surname": "Lenhart", "sex": "male", "living": "living", "is": "son-in-law",
         "of": "p1"},
        {"id": "p5", "given": "Jim", "surname": "Baker", "sex": "male", "living": "living", "is": "grandson",
         "of": "p1"},
        {"id": "p6", "given": "Amy", "surname": "Jensen", "sex": "female", "living": "living", "is": "sister",
         "of": "p1"},
        {"id": "p7", "given": "Ruth", "surname": "Ortiz", "sex": "female", "living": "living", "is": "sister",
         "of": "p1"}]}
    found = fr.tidy(answer, text=text)
    assert [p["id"] for p in found["people"]] == ["p1", "p2", "p5"]


@pytest.mark.parametrize("text, given, word", [
    ("He leaves his wife and best friend, Nora, and his son, Peter Romano.", "Nora", "wife"),
    ("He leaves his wife of 50 years and best friend Nora; and his son, Peter Romano.", "Nora", "wife"),
    ("He married his best friend, Nora Hale, in 1960. He leaves a son, Peter Romano.", "Nora", "wife"),
    ("Nora, his best friend and wife of 50 years, and his son, Peter Romano, survive him.", "Nora", "wife"),
    ("He leaves his sister, Clara, her dear friend Rose, and his son, Peter Romano.", "Clara", "sister"),
    ("He leaves his brothers and best friends, Otis and Carl; and his son, Peter Romano.", "Otis", "brother")])
def test_a_relative_called_a_friend_as_well_stays(text, given, word):
    """A friend is left out, but not a relative the text calls a friend too, nor the sister named before a friend."""
    found = fr.tidy(answered(
        named("p1", "Frank", "Romano", "male", living="deceased", died="May 9, 2016"),
        named("p2", given, "Romano", "male" if word == "brother" else "female", word, "p1"),
        named("p3", "Peter", "Romano", "male", "son", "p1")), text="Frank Romano died May 9, 2016. " + text)
    assert [p["given"] for p in found["people"]] == ["Frank", given, "Peter"] and found["left_out"] == []


@pytest.mark.parametrize("text", [
    "He leaves his son, Peter Romano, his sister and her friend Rose Hale.",
    "He leaves his son, Peter Romano, his sister Clara and her friends Rose and Mabel.",
    "He leaves his son, Peter Romano. Rose Hale, a friend of the family, read a poem.",
    "He leaves his son, Peter Romano. Rose Hale, his friend, was with him."])
def test_a_friend_the_ai_took_for_family_is_left_out_and_said_so(client, con, monkeypatch, text):
    answer = answered(named("p1", "Frank", "Romano", "male", living="deceased", died="May 9, 2016"),
                      named("p2", "Peter", "Romano", "male", "son", "p1"),
                      named("p3", "Rose", "Hale", "female", "sister", "p1"))
    monkeypatch.setattr(fr, "extract", lambda cfg_, text_: {"answer": answer, "seconds": 1.0, "tokens": [1, 1]})
    url = client.post("/api/family/read", json={"text": "Frank Romano died May 9, 2016. " + text},
                      headers=APP).json()["go"]
    found = fr.load(con, int(url.rsplit("/", 1)[1]))[1]
    assert [p["given"] for p in found["people"]] == ["Frank", "Peter"]
    page = client.get(url).text
    assert "3 people named" in page and "Named, but not added" in page
    assert 'Rose Hale <span class="hint inline">the text has them as a friend</span>' in page


def test_grandchildren_called_his_children_are_his_grandchildren():
    """A French-Canadian notice's "cherished pepere of" (grandfather, here misprinted as it was in one) lists his
    grandchildren, which models read as his children; his children, listed after "father of", stay his children."""
    for word in ("pepere", "pepeer", "pépère", "grandfather"):
        text = f"Bill Baker died. Dear father of Tom and Ann. Cherished {word} of Emma, Jake and Lily."
        answer = {"kind": "obituary", "people": [
            {"id": "p1", "given": "Bill", "surname": "Baker", "sex": "male", "living": "deceased"},
            *({"id": f"p{n}", "given": given, "surname": "", "sex": sex, "living": "living", "is": "child",
               "of": "p1"} for n, (given, sex) in enumerate([("Tom", "male"), ("Ann", "female"), ("Emma", "female"),
                                                             ("Jake", "male"), ("Lily", "female")], start=2))]}
        found = fr.tidy(answer, text=text)
        assert sorted(found["relatives"]) == [["p2", "child", "p1"], ["p3", "child", "p1"],
                                              ["p4", "granddaughter", "p1"], ["p5", "grandson", "p1"],
                                              ["p6", "granddaughter", "p1"]], word


@pytest.mark.parametrize("husband, died, living, date, note", [
    ("her husband of 40 years, Frank, who died in 1990", "1990", "deceased", "ABT 1950",
     "40 years of marriage by 1990, when Frank died"),
    ("her husband of 40 years, Frank", "", "deceased", None, None),  # when he died isn't told: no guess
    ("her husband of 40 years, Frank, who survives her", "", "living", "ABT 1976",
     "40 years of marriage by May 9, 2016"),
])
def test_years_of_marriage_are_counted_to_the_first_death(husband, died, living, date, note):
    found = fr.tidy(answered(named("p1", "Nora", "Romano", "female", living="deceased", died="May 9, 2016"),
                             named("p2", "Frank", "Romano", "male", "husband", "p1", living, died=died),
                             marriages=[{"a": "p1", "b": "p2", "years": 40}]),
                    text=f"Nora Romano, 88, died May 9, 2016. She leaves a son. She also leaves, or was preceded in "
                         f"death by, {husband}.")
    assert [(m["date"], m["note"]) for m in found["marriages"]] == [(date, note)]


def test_a_long_text_is_read_in_halves(cfg, monkeypatch):
    """An answer cut off for length: the text is read in two halves, each beginning with whom it is about, and the
    two answers made one, with someone named in both halves once."""
    text = ("Ann Baker, 90, died May 1, 2015. Her son Tom Baker was at her side. She worked as a nurse. She is "
            "survived by her son Tom Baker. Her daughter Jane Miller survives her. She was born in Lima.")
    asked = []

    def chat_json(self, system, user, schema, images=(), temperature=0.1, max_tokens=1024):
        asked.append(user)
        if len(asked) == 1:
            raise llm.CutOff("cut off")
        people = [{"id": "p1", "given": "Ann", "surname": "Baker", "sex": "female", "living": "deceased",
                   "died": "May 1, 2015" if len(asked) == 2 else "", "events": [{"kind": "worked as",
                                                                                 "what": "nurse"}]}]
        if "Tom" in user:
            people.append({"id": "p2", "given": "Tom", "surname": "Baker", "sex": "male", "living": "living",
                           "is": "son", "of": "p1"})
        if "Jane" in user:
            people.append({"id": "p3" if "Tom" in user else "p2", "given": "Jane", "surname": "Miller",
                           "sex": "female", "living": "living", "is": "daughter", "of": "p1"})
        about = {"died": "May 1, 2015" if len(asked) == 2 else "", "born_place": "" if len(asked) == 2 else "Lima"}
        return ({"kind": "obituary", "written": "", "about": about, "people": people, "marriages": []},
                llm.Usage(10, 10, 1.0))

    monkeypatch.setattr(llm.Ollama, "chat_json", chat_json)
    result = fr.extract(cfg, text)
    assert result["parts"] == 2 and len(asked) == 3
    first, second = asked[1], asked[2]
    assert first.startswith("Text:\nAnn Baker, 90, died") and second.startswith("Text:\nAnn Baker, 90, died")
    names = [(p["id"], p["given"], p.get("is")) for p in result["answer"]["people"]]
    assert names == [("p1", "Ann", None), ("p2", "Tom", "son"), ("p3", "Jane", "daughter")]
    assert result["answer"]["people"][0]["died"] == "May 1, 2015"
    assert result["answer"]["about"] == {"died": "May 1, 2015", "born_place": "Lima"}  # what either half says


def test_places_and_weddings_are_checked_against_the_text():
    text = ("Ann Baker, 80, of Lima, Ohio, died May 1, 2015 at Mercy Medical Center. She worked for Acme Industries in "
            "Lima. She was preceded in death by her husband Tom Baker in 1988. Cremation has taken place.")
    answer = {"kind": "obituary", "people": [
        {"id": "p1", "given": "Ann", "surname": "Baker", "sex": "female", "living": "deceased", "died": "May 1, 2015",
         "died_place": "Mercy Medical Center, Ohio",
         "events": [{"kind": "worked as", "what": "clerk", "place": "Acme Industries, Lima, Ohio"}]},
        {"id": "p2", "given": "Tom", "surname": "Baker", "sex": "male", "living": "deceased", "died": "1988",
         "is": "husband", "of": "p1"}],
        "marriages": [{"a": "p1", "b": "p2", "date": "1988"}]}  # the year he died, not a wedding
    found = fr.tidy(answer, text=text)
    facts = {f["tag"]: f for f in found["people"][0]["facts"]}
    assert (facts["DEAT"]["place"], facts["DEAT"]["note"]) == (None, "At Mercy Medical Center")
    assert (facts["OCCU"]["place"], facts["OCCU"]["type"]) == ("Lima, Ohio, USA", "Clerk, Acme Industries")
    assert "CREM" in facts  # the obituary's cremation is hers, though the AI left it out
    assert found["marriages"] == []


@pytest.mark.parametrize("text, cremated", [
    ("Burial will be May 12, 2016. Arrangements are by Hale Funeral Home and Cremation Services.", False),
    ("Burial will be May 12, 2016. Lakeview Funeral & Cremation Service is in charge.", False),
    ("Burial will be May 12, 2016, in care of the Cremation Society of Ohio.", False),
    ("Burial will be May 12, 2016. Hale Funeral Home and Crematory. Her husband Frank was cremated in 1990.", False),
    ("Cremation has taken place. Burial will be May 12, 2016. Hale Funeral Home and Cremation Services.", True),
    ("Cremation will follow the service.", True), ("At her wish she was cremated.", True),
    ("Services will be held after cremation.", True), ("Cremation. No services.", True)])
def test_the_funeral_homes_name_cremates_nobody(text, cremated):
    """Many funeral homes have cremation in their name: only the text saying it of whom it is about counts, and the
    burial stays."""
    found = fr.tidy(answered(named("p1", "Nora", "Romano", "female", living="deceased", died="May 9, 2016",
                                   buried="May 12, 2016" if "Burial" in text else "", cremated=False)),
                    text=f"Nora Romano, 88, died May 9, 2016. {text}")
    facts = [(f["tag"], f["date"]) for f in found["people"][0]["facts"]]
    assert facts == [("DEAT", "9 MAY 2016"), ("CREM", None) if cremated else ("BURI", "12 MAY 2016")]


def test_what_small_models_misread_is_checked_against_the_text():
    text = ("Ruth Mae (Klein) Baker, 90, died June 3, 2019. She was born to Walter and Edna (Shantz) Klein. She worked "
            "as a nurse at Mercy Hospital. She enjoyed being involved in her church, coordinating fellowship dinners, "
            "and was an avid quilter. She was a driver for the Lima School Band. She is survived by her son Tom. "
            "Services were held at Grace Church in Lima, and cremation will follow.")
    answer = {"kind": "obituary", "written": "", "about": {"died": "June 3, 2019", "buried": "June 7, 2019",
                                                          "buried_place": "Grace Church, Lima, Ohio", "age": 90},
              "people": [
                  {"id": "p1", "given": "Ruth Mae", "nickname": "Klein", "surname": "Baker", "sex": "female",
                   "living": "deceased", "events": [
                       {"kind": "worked as", "what": "nurse at Mercy Hospital"},
                       {"kind": "worked as", "what": "coordinating fellowship dinners"},
                       {"kind": "worked as", "what": "avid quilter"},
                       {"kind": "moved", "what": "Lima School Band", "place": "Lima School Band"}]},
                  {"id": "p2", "given": "Edna", "surname": "Klein", "sex": "female", "living": "deceased",
                   "born_place": "Shantz", "is": "mother", "of": "p1"},
                  {"id": "p3", "given": "Tom", "surname": "", "sex": "male", "living": "living", "is": "son",
                   "of": "p1"},
                  {"id": "p4", "given": "Tom", "surname": "Baker", "sex": "male", "living": "living", "is": "son",
                   "of": "p1"}],  # listed twice
              "marriages": []}
    found = fr.tidy(answer, text=text)
    p = {x["id"]: x for x in found["people"]}
    assert (p["p1"]["nickname"], p["p1"]["birth_surname"]) == ("", "Klein")  # a maiden name, not a nickname
    assert p["p2"]["birth_surname"] == "Shantz" and not p["p2"]["facts"][:-1]  # nor a birthplace
    facts = [(f["tag"], f["type"] or f["note"]) for f in p["p1"]["facts"]]
    assert ("DEAT", None) in facts and ("CREM", None) in facts  # from the about block, and the text
    assert not any(tag == "BURI" for tag, _ in facts)  # the church the service was at; and she was cremated
    assert [what for tag, what in facts if tag in ("OCCU", "RESI")] == ["Nurse at Mercy Hospital"]
    assert set(p) == {"p1", "p2", "p3"} and p["p3"]["surname"] == "Baker"  # Tom once


def test_relationships_the_text_states_in_so_many_words():
    """What small models leave out, put back from the text: a couple's children, "son of", a divorce, a maiden name in
    parentheses, a friend named before "a friend", and a mother born with her own surname. And what they mustn't
    become: a middle name taken for someone, a planned wedding taken for a marriage."""
    text = ("Carl Jensen married Rita Moss in 1960; they divorced in 1975. In 1978 Carl married Joan Weber. Carl and "
            "Rita had two sons, Erik and Lars. Clara Jensen, daughter of Carl and Joan, was born in 1980. Ann (Hayes) "
            "Weber and Kevin Lowe, a friend of the family, were there. Their grandson is Owen Carl Jensen.")
    p = lambda i, given, surname, sex, **more: {"id": i, "given": given, "surname": surname, "sex": sex,
                                                "living": "unknown", **more}
    answer = {"kind": "notes", "people": [
        p("p1", "Carl", "Jensen", "male"), p("p2", "Rita", "Moss", "female", **{"is": "wife", "of": "p1"}),
        p("p3", "Joan", "Weber", "female", **{"is": "wife", "of": "p1"}),
        p("p4", "Erik", "Jensen", "male", **{"is": "son", "of": "p2"}), p("p5", "Lars", "Jensen", "male"),
        p("p6", "Clara", "Jensen", "female"), p("p7", "Ann", "Weber", "female", **{"is": "mother", "of": "p3"}),
        p("p8", "Kevin", "Lowe", "male", **{"is": "other relative", "of": "p1"}),
        p("p9", "Owen", "Jensen", "male", **{"is": "grandson", "of": "p1"})],
        "marriages": [{"a": "p1", "b": "p2", "date": "1960"}, {"a": "p1", "b": "p3", "date": "1978"}]}
    found = fr.tidy(answer, text=text)
    rel = {tuple(r) for r in found["relatives"]}
    people = {x["id"]: x for x in found["people"]}
    assert {("p4", "son", "p1"), ("p5", "son", "p1"), ("p5", "son", "p2")} <= rel  # "Carl and Rita had two sons"
    assert {("p6", "daughter", "p1"), ("p6", "daughter", "p3")} <= rel  # "daughter of Carl and Joan"
    assert ("p2", "former wife", "p1") in rel and ("p3", "wife", "p1") in rel  # only Rita divorced him
    assert people["p7"]["birth_surname"] == "Hayes" and "p8" not in people
    assert not any(a == "p1" and b == "p1" for a, w, b in rel)  # "Owen Carl Jensen" names no second Carl

    engaged = {"kind": "engagement announcement", "people": [
        p("p1", "Hannah", "Lind", "female"), p("p2", "Marcus", "Okafor", "male", **{"is": "fiance", "of": "p1"})],
        "marriages": [{"a": "p1", "b": "p2", "date": ""}]}
    found = fr.tidy(engaged, text="Hannah Lind is engaged to Marcus Okafor. A June 2017 wedding is planned.")
    assert found["marriages"] == [] and found["people"][0]["surname"] == "Lind"  # not his by a wedding to come


@pytest.mark.parametrize("rest, his_alone", [
    ("their children, Peter and Julia; his granddaughter, Ivy; and his sister, Clara Hale.", False),
    ("their children, Peter of Dayton; Julia of Lima; and grandchildren Ivy and Otis.", False),
    ("their daughter, Julia, and her husband Otis; their son, Peter; and his nephew, Paul Hale.", False),
    ("their son, Peter; his daughter from an earlier marriage, Julia; and their daughter-in-law, Ivy.", True),
    ("their children Peter and Julia, and Julia's daughter Ivy.", False)])
def test_only_the_children_listed_become_the_couples(rest, his_alone):
    """"Their children" names children up to the next word for other family: the grandchildren, the brother and the
    nephew after them in the same sentence stay what the AI said they are."""
    text = f"Frank Romano, 78, died May 9, 2016. He leaves his wife, Nora; {rest}"
    word = {"Peter": "son", "Julia": "daughter", "Ivy": "granddaughter", "Otis": "grandson", "Clara": "sister",
            "Paul": "nephew"}
    if "her husband Otis" in rest:
        word["Otis"] = "son-in-law"
    if "daughter-in-law, Ivy" in rest:
        word["Ivy"] = "daughter-in-law"
    listed = [name for name in word if name in rest]
    found = fr.tidy(answered(
        named("p1", "Frank", "Romano", "male", living="deceased", died="May 9, 2016"),
        named("p2", "Nora", "Romano", "female", "wife", "p1"),
        *(named(f"p{n}", name, "", "male" if name in ("Peter", "Otis", "Paul") else "female", word[name], "p1")
          for n, name in enumerate(listed, 3))), text=text)
    assert parents_in(found) == {"Peter": {"Frank", "Nora"}, "Julia": {"Frank"} if his_alone else {"Frank", "Nora"}}


def test_the_parents_of_some_and_grandparents_of_others():
    text = ("Walter and Ruth Baker will mark 50 years of marriage on May 5. They are the parents of Mark and Susan, "
            "and the grandparents of Emma and Jake.")
    found = fr.tidy(answered(
        named("p1", "Walter", "Baker", "male"), named("p2", "Ruth", "Baker", "female", "wife", "p1"),
        named("p3", "Mark", "Baker", "male", "son", "p1"), named("p4", "Susan", "", "female", "daughter", "p1"),
        named("p5", "Emma", "", "female", "granddaughter", "p1"), named("p6", "Jake", "", "male", "grandson", "p1"),
        kind="anniversary announcement"), text=text)
    assert parents_in(found) == {"Mark": {"Walter", "Ruth"}, "Susan": {"Walter", "Ruth"}}


def test_the_name_someone_goes_by_here_makes_the_text_s_their_full_name(con):
    jack = person(con, "Jack Smith", "male", "Jack", "Smith")
    con.commit()
    answer = {"kind": "obituary", "people": [
        {"id": "p1", "given": "Henry L.", "nickname": "Jack", "surname": "Smith", "sex": "male",
         "living": "deceased"}]}
    found, choices = read(con, answer)
    assert choices["p1"]["choice"] == jack
    texts = [c.text for c in fr.propose(con, found, choices).changes]
    assert "Full name: Henry L. Smith" in texts and not any(t.startswith("Also known as") for t in texts)


@pytest.mark.parametrize("here, given, change, ticked", [
    ("Robert", "Bob L.", "Full name: Robert L. Hale", True),  # the tree's first name, with what the text has more
    ("Robert", "Bob", None, False), ("John", "Johnny", None, False), ("Bob", "Bobby", None, False),
    ("Bob", "Robert", "Full name: Robert Hale", True), ("Jack", "John Lee", "Full name: John Lee Hale", True),
    ("Robert", "Robert Lee", "Full name: Robert Lee Hale", True),
    ("Robert Edward", "Robert L. M.", "Full name: Robert L. M. Hale", False)])  # Edward would be lost
def test_a_short_first_name_is_no_fuller_one(con, here, given, change, ticked):
    robert = person(con, f"{here} Hale", "male", here, "Hale")
    found = fr.tidy(answered(named("p1", given, "Hale", "male"), kind="notes"))
    names = [c for c in fr.propose(con, found, {"p1": {"choice": robert, "how": "sure"}}).changes if c.kind == "name"]
    assert [(c.text, c.on) for c in names] == ([(change, ticked)] if change else [])


def test_names_as_the_text_has_them():
    """What the model is told is read as written, but it 'corrects' a surname (bakker to Baker) and makes each middle
    name someone of their own: the text puts both right."""
    text = ("Ellen bakker has siblings from the parents Grace bakker and walter bakker; Henry Thomas bakker, Oscar "
            "Walter bakker, Ruth Ann bakker.")
    def p(x, given, sex, word="brother"):
        return {"id": x, "given": given, "surname": "Baker", "sex": sex, "living": "unknown",
                **({"is": word, "of": "p1"} if x != "p1" else {})}
    answer = {"kind": "family record", "people": [
        p("p1", "Ellen", "female"), p("p2", "Grace", "female", "mother"), p("p3", "Walter", "male", "father"),
        p("p4", "Henry", "male"), p("p5", "Thomas", "male"), p("p6", "Oscar", "male"), p("p7", "Walter", "male"),
        p("p8", "Ruth", "female", "sister"), p("p9", "Ann", "female", "sister")]}
    found = fr.tidy(answer, text=text)
    assert [x["name"] for x in found["people"]] == [
        "Ellen Bakker", "Grace Bakker", "Walter Bakker", "Henry Thomas Bakker", "Oscar Walter Bakker",
        "Ruth Ann Bakker"]  # their father Walter stays himself
    assert {(a, w) for a, w, b in found["relatives"] if b == "p1"} == {
        ("p2", "mother"), ("p3", "father"), ("p4", "brother"), ("p6", "brother"), ("p8", "sister")}
    # two people, as the text has them: not a middle name
    two = {"kind": "obituary", "people": [p("p1", "Ellen", "female"), p("p2", "Henry", "male"),
                                          p("p3", "Thomas", "male")]}
    found = fr.tidy(two, text="Ellen Baker is survived by her brothers Henry and Thomas Baker.")
    assert [x["name"] for x in found["people"]] == ["Ellen Baker", "Henry Baker", "Thomas Baker"]


@pytest.mark.parametrize("text, names", [
    ("Notes on the family. Clara's husband was Erik. Nobody remembers Walter’s wife. The Romanos lived in Lima.",
     ["Clara Romano", "Erik Romano", "Walter Romano"]),
    ("Clara's brothers were Erik and Walter. The Romanos' farm was sold in 1950.",
     ["Clara Romano", "Erik Romano", "Walter Romano"]),
    ("Clara Romanos and her brothers, Erik and Walter Romanos. The Romanos lived in Lima.",
     ["Clara Romanos", "Erik Romanos", "Walter Romanos"])])  # their name is Romanos: put right as any other
def test_names_the_text_has_only_with_an_ending(text, names):
    """"Paul's wife" and "the Millers" spell Paul and Miller right: neither becomes "Paul's" or "Millers"."""
    found = fr.tidy(answered(
        named("p1", "Clara", "Romano", "female"), named("p2", "Erik", "Romano", "male", "brother", "p1"),
        named("p3", "Walter", "Romano", "male", "brother", "p1"), kind="notes"), text=text)
    assert [fr.shown_name(p) for p in found["people"]] == names


def test_a_birth_name_kept_without_its_surname(con):
    """A birth name can be kept whole, with no surname apart (one typed in, or from a GEDCOM without SURN): reading a
    text that spells the surname another way used to fail on it, and the page answered 500."""
    ann = person(con, "Ann Smyth", "female", "Ann", "Smyth")
    # marked married, though the birth name shows she was born Smyth: the text's Smith is then a married name
    con.execute("UPDATE person SET name_type = 'married' WHERE id = ?", (ann,))
    con.execute("INSERT INTO person_name(person_id, name, type) VALUES (?, 'Ann Smyth', 'birth')", (ann,))
    con.commit()
    answer = {"kind": "obituary", "people": [
        {"id": "p1", "given": "Ann", "surname": "Smith", "sex": "female", "living": "deceased"}]}
    found, choices = read(con, answer)
    choices["p1"]["choice"] = ann
    texts = [c.text for c in fr.propose(con, found, choices).changes]
    assert "Married name: Ann Smith" in texts


def test_dates_and_places_as_the_tree_keeps_them():
    assert fr.tidy_date("Saturday, January 30, 2021").gedcom == "30 JAN 2021"
    assert fr.tidy_date("the 5th of July, 1955").gedcom == "5 JUL 1955"
    assert fr.tidy_date("Jan. 4, 2001").gedcom == "4 JAN 2001"
    assert fr.tidy_date("many years") is None and fr.tidy_date("unknown") is None
    assert fr.tidy_date("2999") is None  # still to come: misread
    assert fr.tidy_place("Lima, OH") == "Lima, Ohio, USA"
    assert fr.tidy_place("Lima OH") == "Lima, Ohio, USA"
    assert fr.tidy_place("Lima, Mich.") == "Lima, Michigan, USA"
    assert fr.tidy_place("Lakeview", "Ohio") == "Lakeview, Ohio, USA"  # too small for the list of towns
    assert fr.tidy_place("Zanesville", "Ohio") == "Zanesville, Ohio, USA"
    # a big city named alone in an obituary from another state is that city; one in two other states, left alone
    assert fr.tidy_place("Pittsburgh", "Ohio") == "Pittsburgh, Pennsylvania, USA"
    assert fr.tidy_place("Columbus", "Pennsylvania") == "Columbus"
    assert fr.tidy_place("Toronto, Ontario, Canada") == "Toronto, Ontario, Canada"
    # a country, a part of one, or another country's big city, named alone: no town of the text's own state
    for abroad in ("Germany", "Ireland", "Korea", "the Philippines", "Korea and Vietnam", "West Germany", "Bavaria",
                   "Poland", "Lebanon", "Toronto", "Montreal", "Berlin", "Europe", "Sicily"):
        assert fr.tidy_place(abroad, "Ohio") == abroad
    assert fr.tidy_place("London", "Ohio") == "London, Ohio, USA"  # the text's own state has a town of the name
    assert fr.tidy_place("Florence", "Michigan") == "Florence, Michigan, USA"  # many small towns have such names
    assert fr.tidy_place("Ontario", "Michigan") == "Ontario" and fr.tidy_place("Georgia", "Ohio") == "Georgia, USA"
    assert fr.tidy_place("unknown") is None
    # a building given as the place of death is told from the town, whichever way it is spelled
    assert fr._town_of("Mercy Medical Center, Lima, Ohio") == ("Lima, Ohio", "Mercy Medical Center")
    assert fr._town_of("Kingston General Health Centre, Kingston, Ontario") == (
        "Kingston, Ontario", "Kingston General Health Centre")


def test_who_is_who_goes_by_the_relatives(con, tree):
    found, choices = read(con)
    chosen = {x: m["choice"] for x, m in choices.items()}
    assert chosen["p1"] == tree["peggy"]  # by her name and nickname, though the birth year differs by one
    assert chosen["p4"] == tree["tom"]  # her husband, Thomas for Tom
    assert chosen["p2"] == tree["bud"] and "only father" in choices["p2"]["why"]  # the one father the tree has
    assert chosen["p5"] == tree["susan"]  # her daughter, not the other Susan Carter
    assert chosen["p6"] == tree["david"] and chosen["p7"] == tree["james"]
    for x in ("p3", "p8", "p9", "p10", "p11", "p12"):
        assert chosen[x] is None, x


def test_a_long_notice_in_a_large_tree_is_matched_with_little_repeated(con, monkeypatch):
    """The page waits for matching after every pick. Everyone connected to someone found is gone through once for a
    relationship, not again for each other person found, and compared only when the tree has them as that relative or
    a close one; names, only with those much like them. Counted, as time depends on the computer."""
    given = [a + b + c for a in ("Ba", "De", "Fo", "Gu", "Ki", "Lo", "Me") for b in "rnst" for c in ("a", "eth", "olf")]
    ids = []
    for i, name in enumerate(given):  # each of a couple's three children is the husband of a couple of their own
        him, her = person(con, f"{name} Baker", "male", name, "Baker"), person(con, f"Wife{i} Baker", "female")
        con.execute("INSERT INTO partner(a, b, current, married) VALUES (?, ?, 1, 1)", (him, her))
        if i:
            con.executemany("INSERT INTO parent(child_id, parent_id) VALUES (?, ?)",
                            [(him, parent) for parent in ids[(i - 1) // 3]])
        ids.append((him, her))
    con.commit()
    children, grandchildren = range(4, 7), range(13, 22)
    found = fr.tidy(answered(
        named("p1", given[1], "Baker", "male", living="deceased", died="May 9, 2016"),
        *(named(f"c{i}", given[i], "Baker", "male", "son", "p1") for i in children),
        *(named(f"g{i}", given[i], "Baker", "male", "grandson", "p1") for i in grandchildren)))
    calls = Counter()
    for of, name in ((fr, "_fits"), (fr.gedcom_import, "name_score")):
        real = getattr(of, name)
        monkeypatch.setattr(of, name, lambda *a, real=real, name=name, **k: (calls.update([name]), real(*a, **k))[1])
    choices = fr.match(con, found, keep={"p1": {"choice": ids[1][0], "how": "chosen", "candidates": []}})
    assert {x: m["choice"] for x, m in choices.items()} == {
        "p1": ids[1][0], **{f"c{i}": ids[i][0] for i in children}, **{f"g{i}": ids[i][0] for i in grandchildren}}
    named_, here = len(found["people"]), 2 * len(ids)
    assert calls["name_score"] < named_ * here / 4 and calls["_fits"] < named_ * here


def test_the_changes_offered(con, tree):
    found, choices = read(con)
    prop = fr.propose(con, found, choices, SOURCE)
    by_text = {c.text: c for c in prop.changes}
    assert not by_text["Born June 2, 1930"].on  # the text and the tree differ: offered, not ticked
    assert by_text["Born June 2, 1930"].now == "the tree has 1931"
    assert by_text["Born: 1931 in Lima, Ohio, USA"].on  # the place, which the tree lacks
    assert "Nickname: Peggy" not in by_text  # she goes by it here already
    assert by_text["Birth name: Margaret Baker"].on
    assert "Add Ruth Baker (born Ruth Klein)" in by_text
    assert by_text["Peggy Miller is Ruth Baker's daughter"].needs == ["person-p3"]
    assert "Add Kim Miller" in by_text and "Kim Miller is James Miller's wife" in by_text
    # her sister: a daughter of her parents, the one in the tree and the one to add
    sister = next(c for c in prop.changes if c.who == "p12" and c.kind == "link")
    assert sister.text == "Alice Baker is Bud Baker and Ruth Baker's daughter"
    assert set(sister.needs) == {"person-p12", "person-p3"}
    # grandchildren whose parents the text doesn't name: listed, not added
    assert {u["name"] for u in prop.unplaced} == {"Emma Carter", "Jake Carter"}
    assert not any(c.who in ("p9", "p10") for c in prop.changes)
    # what the tree has already isn't offered again
    assert not any("Tom Miller is" in c.text for c in prop.changes)


def test_a_second_father_is_left_to_the_person(con):
    """Another father than the tree's (a stepfather, or a namesake's): what would add him is unticked, with why, and so
    is a birth name worked out from his; the rest of the family isn't his either."""
    ann, ed = person(con, "Ann Smith", "female", "Ann", "Smith"), person(con, "Ed Smith", "male", "Ed", "Smith")
    con.execute("INSERT INTO parent(child_id, parent_id) VALUES (?, ?)", (ann, ed))
    con.commit()
    found = fr.tidy(answered(named("p1", "Ann", "Smith", "female", living="deceased", died="2001"),
                             named("p2", "Walter", "Baker", "male", "father", "p1", "deceased"),
                             named("p3", "Ruth", "Baker", "female", "mother", "p1"),
                             named("p4", "Paul", "Baker", "male", "brother", "p1")))
    who = {"p1": {"choice": ann, "how": "sure"}}
    changes = {c.text: c for c in fr.propose(con, found, who).changes}
    link = changes["Ann Smith is Walter Baker's daughter"]
    assert not link.on and link.now == "the tree has Ed Smith as her father"
    assert not changes["Birth name: Ann Baker"].on
    assert changes["Ann Smith is Ruth Baker's daughter"].on  # the tree has no mother for her
    brother = changes["Paul Baker is Ed Smith and Ruth Baker's son"]
    assert not brother.on and brother.now == "the text gives Ann Smith Walter Baker as father"
    # Walter is Ruth's husband, and so linked to the tree through her; Paul, through nobody
    assert changes["Add Walter Baker"].on and changes["Add Ruth Baker"].on and not changes["Add Paul Baker"].on
    assert changes["Add Paul Baker"].why == f'Goes with "{brother.text}": {brother.now}'
    # a stepfather the text says adopted her is a parent as well
    found = fr.tidy(answered(named("p1", "Walter", "Baker", "male", living="deceased", died="2001"),
                             named("p2", "Ann", "Smith", "female", "adopted daughter", "p1")))
    changes = fr.propose(con, found, {"p2": {"choice": ann, "how": "sure"}}).changes
    assert next(c for c in changes if c.data.get("what") == "parent").on


@pytest.mark.parametrize("here, text, agree", [
    ("BEF 1920", "1938", "differ"), ("BEF 1940", "1938", "finer"), ("BEF 1940", "5 MAR 1940", "differ"),
    ("BEF 3 MAR 2015", "2015", "finer"), ("AFT 1950", "1938", "differ"), ("AFT 1950", "1952", "finer"),
    ("BET 1901 AND 1903", "1938", "differ"), ("BET 1901 AND 1903", "7 JUN 1903", "finer"),
    ("BET 5 MAY 1901 AND 1903", "1901", "finer"), ("ABT 1920", "1938", "differ"), ("ABT 1937", "1938", "finer"),
    ("1938", "21 JAN 1938", "finer"), ("21 JAN 1938", "1938", "coarser"), ("1931", "1938", "differ"),
    ("UNKNOWN", "1938", "finer"), ("UNKNOWN", "ABT 1938", "finer"), ("IN HER INFANCY", "BET 1937 AND 1938", "differ")])
def test_the_text_s_date_says_more_only_when_it_fits(here, text, agree):
    """What the tree has only roughly, or as words an import couldn't read, is replaced only by a date it can be."""
    d = events.parse_date(here) if here[-1].isdigit() else events.Date(here, None)
    t = events.parse_date(text)
    assert fr._dates_agree({"date": t.gedcom, "sort": t.sort}, {"date": d.gedcom, "sort_date": d.sort}) == agree


def test_a_date_that_is_only_words(client, con, tree, monkeypatch):
    """An imported birth "Unknown", and a marriage "in spring", with no sort date: the page opens, and the changes keep
    what they don't give."""
    con.execute("INSERT INTO event(person_id, tag, date, place) VALUES (?, 'BIRT', 'UNKNOWN', NULL)", (tree["james"],))
    con.execute("INSERT INTO event(person_id, tag, date) VALUES (?, 'DEAT', 'IN SPRING')", (tree["james"],))
    con.commit()
    answer = answered(named("p1", "James", "Miller", "male", living="deceased", died="May 9, 2016", age=80,
                            died_place="Lima, Ohio"))
    monkeypatch.setattr(fr, "extract", lambda cfg_, text: {"answer": answer, "seconds": 1.0, "tokens": [1, 1]})
    url = client.post("/api/family/read", json={"text": "James Miller died"}, headers=APP).json()["go"]
    assert client.get(url).status_code == 200
    changes = {c.text: c for c in fr.propose(con, *fr.load(con, int(url.rsplit("/", 1)[1]))[1:]).changes}
    assert changes["Born: between 1935 and 1936"].on and not changes["Died May 9, 2016"].on
    r = client.post(f"/api{url}/apply", json={"do": [c.key for c in changes.values() if c.on]}, headers=APP)
    assert r.json()["message"] == "2 changes made."
    assert [tuple(e) for e in con.execute("""SELECT tag, date, sort_date, place FROM event WHERE person_id = ?
                                             ORDER BY id""", (tree["james"],))] == [
        ("BIRT", "BET 1935 AND 1936", "1935", None), ("DEAT", "IN SPRING", None, "Lima, Ohio, USA")]


def test_filling_in_an_event_leaves_the_rest_of_it(con, tree):
    """A place or a date the text gives goes on the event the tree has; a long note, its "...", and a marriage's type
    stay as an import or the family left them, with the source after the note only where there is room."""
    long = "She often told us ... of the farm.\n" + "\n".join(f"Line {n} of her obituary." for n in range(120))
    for tag, date, sort, note in (("DEAT", "9 MAY 2016", "2016-05-09", long),
                                  ("BURI", None, None, "Beside Tom ... at last")):
        con.execute("INSERT INTO event(person_id, tag, date, sort_date, note) VALUES (?, ?, ?, ?, ?)",
                    (tree["peggy"], tag, date, sort, note))
    con.execute("INSERT INTO event(couple_a, couple_b, tag, type, date, sort_date, note) VALUES (?, ?, 'MARR', "
                "'Religious', '1951', '1951', ?)", (*sorted((tree["peggy"], tree["tom"])), long))
    con.commit()
    found = fr.tidy(answered(
        named("p1", "Margaret", "Miller", "female", living="deceased", died="May 9, 2016", died_place="Lima, Ohio",
              buried_place="Oak Hill Cemetery, Lima, Ohio"),
        named("p2", "Tom", "Miller", "male", "husband", "p1"),
        marriages=[{"a": "p1", "b": "p2", "date": "May 5, 1951", "place": "Lima, Ohio"}]))
    choices = {"p1": {"choice": tree["peggy"], "how": "chosen"}, "p2": {"choice": tree["tom"], "how": "chosen"}}
    prop = fr.propose(con, found, choices, "The Lima News")
    report = fr.apply(con, found, choices, {c.key for c in prop.changes if c.on}, "The Lima News")
    assert not report["skipped"]
    e = {r["tag"]: r for r in con.execute("SELECT * FROM event WHERE tag IN ('DEAT', 'BURI', 'MARR')")}
    assert (e["DEAT"]["place"], e["DEAT"]["date"], e["DEAT"]["note"]) == ("Lima, Ohio, USA", "9 MAY 2016", long)
    assert e["BURI"]["place"] == "Oak Hill Cemetery, Lima, Ohio, USA"
    assert e["BURI"]["note"] == "Beside Tom ... at last. Obituary: The Lima News."
    assert [e["MARR"][k] for k in ("type", "date", "place", "note")] == ["Religious", "5 MAY 1951", "Lima, Ohio, USA",
                                                                         long]


def test_making_the_ticked_changes(con, tree):
    found, choices = read(con)
    prop = fr.propose(con, found, choices, SOURCE)
    report = fr.apply(con, found, choices, {c.key for c in prop.changes if c.on}, SOURCE)
    assert not report["skipped"], report["skipped"]
    ruth = report["added"]["p3"]
    assert con.execute("SELECT name, sex, given_name, surname, name_type FROM person WHERE id = ?",
                       (ruth,)).fetchone()[:] == ("Ruth Baker", "female", "Ruth", "Baker", "married")
    assert con.execute("SELECT name FROM person_name WHERE person_id = ? AND type = 'birth'",
                       (ruth,)).fetchone()[0] == "Ruth Klein"
    g = family.load(con)
    assert g.parents[tree["peggy"]] == {tree["bud"], ruth}
    assert ruth in g.partners[tree["bud"]]  # her parents, a couple
    alice = report["added"]["p12"]
    assert g.parents[alice] == {tree["bud"], ruth}
    death = con.execute("SELECT date, place, note FROM event WHERE person_id = ? AND tag = 'DEAT'",
                        (tree["peggy"],)).fetchone()
    assert death[:2] == ("3 MAR 2015", "Lima, Ohio, USA") and death[2] == f"At Mercy Hospital. Obituary: {SOURCE}."
    assert con.execute("SELECT date FROM event WHERE person_id = ? AND tag = 'BIRT'",
                       (tree["peggy"],)).fetchone()[0] == "1931"  # unticked: what the tree had stays
    assert f"Obituary: {SOURCE}" in con.execute("SELECT notes FROM person WHERE id = ?", (tree["peggy"],)).fetchone()[0]
    assert f"Named in: {SOURCE}" in con.execute("SELECT notes FROM person WHERE id = ?", (ruth,)).fetchone()[0]
    marr = con.execute("SELECT date FROM event WHERE tag = 'MARR'").fetchone()
    assert marr[0] == "5 MAY 1951"
    # read again, it finds everyone, and offers only what was left unticked
    again = fr.propose(con, found, fr.match(con, found, keep=choices), SOURCE)
    assert not [c.text for c in again.changes if c.on]
    assert {c.text for c in again.changes} == {c.text for c in prop.changes if not c.on}


def test_work_and_school_are_kept_as_what_they_were(con, cfg, tree):
    """The job is the event's value, as when it is typed in, so an export gives it; one too long for that is the note
    too. Read again, neither is offered twice, nor one kept only as a note."""
    long = "ran the dairy farm his grandfather had cleared; later drove the school bus and kept the books of the grange"
    con.execute("INSERT INTO event(person_id, tag, note) VALUES (?, 'OCCU', 'Barber. Obituary: The Lima News.')",
                (tree["james"],))
    con.commit()
    found = fr.tidy(answered(named("p1", "James", "Miller", "male", events=[
        {"kind": "worked as", "what": "school cook"}, {"kind": "worked as", "what": long},
        {"kind": "studied", "what": "nursing", "place": "Lima, Ohio"}, {"kind": "worked as", "what": "barber"},
        {"kind": "moved", "what": "from Lima", "place": "Dayton, Ohio"}]), kind="notes"))
    choices = {"p1": {"choice": tree["james"], "how": "chosen"}}
    changes = fr.propose(con, found, choices, "Aunt Ruth").changes
    assert [c.text for c in changes] == [
        "Worked as: School cook", f"Worked as: R{long[1:]}", "Studied: in Lima, Ohio, USA (Nursing)",
        "Lived in: in Dayton, Ohio, USA (Moved from Lima)"]
    fr.apply(con, found, choices, {c.key for c in changes}, "Aunt Ruth")
    lines = gedcom.export(con, cfg)[0].decode().splitlines()
    assert {"1 OCCU School cook", "1 OCCU Ran the dairy farm his grandfather had cleared", f"2 NOTE R{long[1:]}. "
            "From: Aunt Ruth.", "1 EDUC Nursing", "1 RESI Dayton, Ohio, USA"} <= set(lines)
    assert not fr.propose(con, found, choices, "Aunt Ruth").changes


def test_a_change_for_someone_new_needs_them(con, tree):
    found, choices = read(con)
    prop = fr.propose(con, found, choices, SOURCE)
    link = next(c for c in prop.changes if c.text == "Kim Miller is James Miller's wife")
    report = fr.apply(con, found, choices, {link.key}, SOURCE)
    assert report["done"] == [] and "only with Add Kim Miller" in report["skipped"][0]
    assert not con.execute("SELECT 1 FROM person WHERE name = 'Kim Miller'").fetchone()


def test_a_refused_change_leaves_the_others(con, tree):
    """Each change is made on its own: one that can't be made is reported, with those that need it, and the rest are
    made."""
    found, choices = read(con)
    prop = fr.propose(con, found, choices, SOURCE)
    jo = person(con, "Jo Miller", "female")  # James's partner now, entered meanwhile
    x, y = sorted((jo, tree["james"]))
    con.execute("INSERT INTO partner(a, b, current, married) VALUES (?, ?, 1, 1)", (x, y))
    con.commit()
    report = fr.apply(con, found, choices, {c.key for c in prop.changes if c.on}, SOURCE)
    assert report["skipped"] == ["Kim Miller is James Miller's wife: James Miller's current partner is Jo Miller. "
                                 "Mark that one as former first (on James Miller's page), or add this one as an ex."]
    assert {"p3", "p8", "p12"} <= set(report["added"])  # Kim is added all the same; the rest is made
    assert not family.load(con).partners.get(report["added"]["p8"])


def test_a_change_that_fails_unexpectedly_keeps_what_was_made(con, tree, monkeypatch):
    """Something unexpected stopping the changes half way (the catalog busy for long): the people added before it
    stay with the reading as added, and its report says what was made, so nobody is offered as new a second time."""
    rid = fr.start(con, TEXT, SOURCE)
    found = fr.tidy(copy.deepcopy(ANSWER))
    con.execute("UPDATE family_reading SET state = 'ready', found = ?, choices = ? WHERE id = ?",
                (json.dumps(found), json.dumps(fr.match(con, found)), rid))
    con.commit()
    _, found, choices = fr.load(con, rid)
    prop = fr.propose(con, found, choices, SOURCE)
    real = fr._apply_one

    def busy(con_, c, who, report):
        if c.kind == "link":
            raise sqlite3.OperationalError("database is locked")
        return real(con_, c, who, report)

    monkeypatch.setattr(fr, "_apply_one", busy)
    with pytest.raises(sqlite3.OperationalError):
        fr.apply_kept(con, rid, {c.key for c in prop.changes if c.on})
    row, _, choices = fr.load(con, rid)
    report = json.loads(row["report"])
    assert report["added"] and all(choices[x]["how"] == "added" for x in report["added"])
    assert report["done"] and report["skipped"] == ["Stopped before the rest: database is locked"]
    assert all(fr.load_tree(con).g.people.get(pid) for pid in report["added"].values())


def test_choices_by_hand(con, tree):
    rid = fr.start(con, TEXT, SOURCE)
    found = fr.tidy(copy.deepcopy(ANSWER))
    con.execute("UPDATE family_reading SET state = 'ready', found = ?, choices = ? WHERE id = ?",
                (json.dumps(found), json.dumps(fr.match(con, found)), rid))
    con.commit()
    fr.set_choices(con, rid, {"p8": "skip", "p5": str(tree["other_susan"])})
    _, found, choices = fr.load(con, rid)
    assert choices["p8"]["how"] == "skip" and choices["p5"]["choice"] == tree["other_susan"]
    prop = fr.propose(con, found, choices, SOURCE)
    assert not any(c.who == "p8" for c in prop.changes)
    with pytest.raises(fr.Problem, match="Nobody in the tree is called"):
        fr.set_choices(con, rid, {"p6": "Nobody Here"})


@pytest.fixture
def client(cfg, con, tree, monkeypatch):
    """The site, with the AI's reading done at once, in the request, from the prompt's own example."""
    monkeypatch.setattr(fr, "extract", lambda cfg_, text: {"answer": copy.deepcopy(ANSWER), "seconds": 1.0,
                                                           "tokens": [100, 100]})
    monkeypatch.setattr(fr, "transcribe", lambda cfg_, photos: f"{len(photos)} photos read")
    monkeypatch.setattr(reading_routes, "_read_beside", lambda s, now, rid, photos: fr.run(
        reading_routes.db.connect(s.cfg, migrate_schema=False, check_same_thread=False), now, rid, photos))
    return TestClient(webapp.create_app(cfg), client=LAN)


def test_reading_pages(client, con, tree):
    page = client.get("/family/read")
    assert page.status_code == 200 and "Read into the family tree" in page.text
    r = client.post("/api/family/read", json={"text": TEXT, "source": SOURCE}, headers=APP)
    assert r.status_code == 200, r.text
    url = r.json()["go"]
    rid = int(url.rsplit("/", 1)[1])
    assert client.get(f"{url}/progress").text == "<span data-reload-page></span>"  # done: the page loads again
    page = client.get(url).text
    assert "Obituary of Peggy Miller" in page and "Add Ruth Baker" in page and "Emma Carter" in page
    row, found, choices = fr.load(con, rid)
    keys = [c.key for c in fr.propose(con, found, choices, SOURCE).changes if c.on]
    r = client.post(f"/api/family/read/{rid}/apply", json={"do": keys}, headers=APP)
    assert r.status_code == 200 and r.json()["message"].endswith("made.")
    assert con.execute("SELECT 1 FROM person WHERE name = 'Ruth Baker'").fetchone()
    assert "changes made" in client.get(url).text
    # who is who, picked on the page: a name typed and picked from the suggestions
    r = client.post(f"/api/family/read/{rid}/choices", json={"p8": "new", "name:p8": "Susan Carter (Ohio)",
                                                              "name:p8_id": str(tree["other_susan"])}, headers=APP)
    assert r.status_code == 200
    assert fr.load(con, rid)[2]["p8"]["choice"] == tree["other_susan"]
    assert "Read it again" in client.get(url).text
    r = client.post(f"/api/family/read/{rid}/again", json={"text": TEXT}, headers=APP)
    assert r.status_code == 200 and fr.load(con, rid)[0]["state"] == "ready"
    r = client.post(f"/api/family/read/{rid}/delete", headers=APP)
    assert r.json() == {"go": "/family/read"} and fr.load(con, rid) is None
    assert client.get(url).status_code == 404


def _ticked(con, rid):
    """The keys the page sends: the ticked changes, less those switched off for want of one not ticked (app.js)."""
    row, found, choices = fr.load(con, rid)
    changes = fr.propose(con, found, choices, SOURCE).changes
    on = {c.key for c in changes if c.on}
    return [c.key for c in changes if c.on and set(c.needs) <= on]


def test_ticks_are_kept_when_the_page_loads_again(client, con, tree):
    """Someone new unticked stays unticked when picking who someone else is loads the page again, and isn't added.
    (Before, the page loaded again with every tick as it began, and everyone was added.)"""
    url = client.post("/api/family/read", json={"text": TEXT, "source": SOURCE}, headers=APP).json()["go"]
    rid = int(url.rsplit("/", 1)[1])
    row, found, choices = fr.load(con, rid)
    changes = fr.propose(con, found, choices, SOURCE).changes
    ruth = next(c for c in changes if c.text.startswith("Add Ruth Baker"))
    page = client.get(url).text
    assert f'data-ticks="/api/family/read/{rid}/ticks?run={found["run"]}" autocomplete="off"' in page
    assert f'value="{ruth.key}" checked' in page
    ticked = {c.key: c.on for c in changes} | {ruth.key: False}
    assert client.post(f"/api/family/read/{rid}/ticks", json={"ticked": ticked}, headers=APP).status_code == 200
    assert client.post(f"/api/family/read/{rid}/choices", json={"p8": "skip"}, headers=APP).status_code == 200
    page = client.get(url).text
    assert f'value="{ruth.key}">' in page  # unticked still
    assert ruth.key not in _ticked(con, rid)
    r = client.post(f"/api/family/read/{rid}/apply", json={"do": _ticked(con, rid)}, headers=APP)
    assert r.status_code == 200
    assert not con.execute("SELECT 1 FROM person WHERE name = 'Ruth Baker'").fetchone()
    # reading it again starts the ticks over
    client.post(f"/api/family/read/{rid}/again", json={"text": TEXT}, headers=APP)
    assert "ticked" not in fr.load(con, rid)[1]
    assert client.post("/api/family/read/999/ticks", json={"ticked": {}}, headers=APP).status_code == 404


def test_once_made_only_what_changed_is_shown(client, con, tree):
    url = client.post("/api/family/read", json={"text": TEXT, "source": SOURCE}, headers=APP).json()["go"]
    rid = int(url.rsplit("/", 1)[1])
    assert "What changed" not in client.get(url).text
    assert client.post(f"/api/family/read/{rid}/apply", json={"do": _ticked(con, rid)}, headers=APP).status_code == 200
    page = client.get(url).text
    assert "What changed" in page and "Added to the family tree" in page and "Read it again" in page
    assert 'name="do[]"' not in page and "Make the ticked changes" not in page and "Left out" not in page
    report = json.loads(fr.load(con, rid)[0]["report"])
    ruth = report["added"]["p3"]
    assert all(isinstance(d, dict) and d["text"] for d in report["done"])
    assert f'<h4 class="read-made-who"><a href="/person/{ruth}">Ruth Baker</a></h4>' in page
    assert f'data-api="/api/people/{ruth}/remove"' in page  # added by mistake: taken out again here
    r = client.post(f"/api/people/{ruth}/remove", headers=APP)
    assert r.status_code == 200 and r.json()["message"] == "Ruth Baker was removed."
    assert 'Ruth Baker <span class="hint inline">removed from the tree since' in client.get(url).text
    # read again, what is still missing is listed, with a word on what was made before
    client.post(f"/api/family/read/{rid}/again", json={"text": TEXT}, headers=APP)
    page = client.get(url).text
    assert 'name="do[]"' in page and "made from an earlier reading of it" in page and "What changed" not in page


def _apply_query(client, url):
    """What a reading's page sends with its changes: which reading of the text, and who is who, it shows."""
    page = client.get(url).text
    return html.unescape(page.split(f'data-api="/api{url}/apply', 1)[1].split('"', 1)[0])


def lind(given, died):
    """A notice of one of the Linds, son of Otto and Greta."""
    return answered(named("p1", given, "Lind", "male", living="deceased", died=died),
                    named("p2", "Otto", "Lind", "male", "father", "p1", "deceased"),
                    named("p3", "Greta", "Lind", "female", "mother", "p1", "deceased"))


def ai_reads(monkeypatch, answers):
    """The AI's answer by how the text begins."""
    monkeypatch.setattr(fr, "extract", lambda cfg_, text: {
        "answer": copy.deepcopy(next(a for start, a in answers.items() if text.startswith(start))), "seconds": 1.0,
        "tokens": [1, 1]})


def test_two_notices_of_a_family_read_before_either_is_made(client, con, monkeypatch):
    """Who is who goes by the tree as it is when the page is shown: whoever the first notice added is found by the
    second, not added again beside them. A page open since before that says to load it again, and makes nothing."""
    ai_reads(monkeypatch, {"Erik": lind("Erik", "May 9, 2016"), "Lars": lind("Lars", "June 9, 2018")})
    first, second = (client.post("/api/family/read", json={"text": f"{given} Lind died."}, headers=APP).json()["go"]
                     for given in ("Erik", "Lars"))
    first_id, second_id = (int(url.rsplit("/", 1)[1]) for url in (first, second))
    before = _ticked(con, second_id)  # the second's page, opened before the first's changes are made
    shown = _apply_query(client, second)
    assert client.post(f"/api{first}/apply", json={"do": _ticked(con, first_id)}, headers=APP).status_code == 200
    for _ in range(2):  # pressing it again is no reading of the changes either
        r = client.post(f"/api{second}/apply{shown}", json={"do": before}, headers=APP)
        assert r.status_code == 409 and "has changed since this page was loaded" in r.json()["detail"]
    page = client.get(second).text
    assert "Add Lars Lind" in page and "Add Otto Lind" not in page and "(2)" not in page
    assert client.post(f"/api{second}/apply", json={"do": _ticked(con, second_id)}, headers=APP).status_code == 200
    assert sorted(r[0] for r in con.execute("SELECT name FROM person WHERE name LIKE '%Lind%'")) == [
        "Erik Lind", "Greta Lind", "Lars Lind", "Otto Lind"]
    g = family.load(con)
    ids = dict(con.execute("SELECT name, id FROM person"))
    assert g.parents[ids["Lars Lind"]] == {ids["Otto Lind"], ids["Greta Lind"]}


def test_picks_stay_when_the_tree_changes(client, con, tree):
    """Matching again leaves what was picked by hand, and changes elsewhere in the tree don't hold up the changes."""
    url = client.post("/api/family/read", json={"text": TEXT, "source": SOURCE}, headers=APP).json()["go"]
    rid = int(url.rsplit("/", 1)[1])
    client.post(f"/api{url}/choices", json={"p8": "skip", "p5": str(tree["other_susan"])}, headers=APP)
    person(con, "Someone Else", "male")
    con.commit()
    do = _ticked(con, rid)
    with pytest.MonkeyPatch.context() as patched:  # the catalog is being written to for long: the page opens anyway
        patched.setattr(fr, "_save_choices", lambda *a: (_ for _ in ()).throw(sqlite3.OperationalError("locked")))
        assert client.get(url).status_code == 200
    client.get(url)
    choices = fr.load(con, rid)[2]
    assert choices["p8"]["how"] == "skip" and choices["p5"]["choice"] == tree["other_susan"]
    person(con, "Another One", "male")
    con.commit()
    assert client.post(f"/api{url}/apply", json={"do": do}, headers=APP).status_code == 200


def test_a_reading_gets_only_its_own_answer(client, con, monkeypatch):
    """The AI's answer goes to the run that asked for it: not to the next reading, which gets the number of one deleted
    while the AI was at it, nor to the same one read again after it was given up as stopped."""
    monkeypatch.setattr(reading_routes, "_read_beside", READ_BESIDE)
    answers = {"Erik": lind("Erik", "May 9, 2016"), "Nora": answered(named("p1", "Nora", "Romano", "female")),
               "Lars": lind("Lars", "June 9, 2018")}
    go = {given: threading.Event() for given in answers}

    def extract(cfg_, text):
        given = text.split()[0]
        assert go[given].wait(20)
        return {"answer": answers[given], "seconds": 1.0, "tokens": [1, 1]}

    def answer(given):
        thread = threads.pop(given)
        go[given].set()
        thread.join(20)

    def begun(given, url=None):
        before = set(threading.enumerate())
        url = client.post(f"/api{url}/again" if url else "/api/family/read", json={"text": f"{given} died."},
                          headers=APP).json()["go"]
        threads[given] = next(t for t in set(threading.enumerate()) - before if t.name.startswith("family reading"))
        return url

    threads = {}
    monkeypatch.setattr(fr, "extract", extract)
    url = begun("Erik")
    client.post(f"/api{url}/delete", headers=APP)
    assert begun("Nora") == url  # the number of the one deleted
    rid = int(url.rsplit("/", 1)[1])
    answer("Erik")
    assert fr.load(con, rid)[0]["state"] == "reading"
    con.execute("UPDATE family_reading SET created_at = '2020-01-01T00:00:00'")  # long ago: given up as stopped
    con.commit()
    begun("Lars", url)
    answer("Nora")
    assert fr.load(con, rid)[0]["state"] == "reading"
    answer("Lars")
    row, found, _ = fr.load(con, rid)
    assert row["state"] == "ready" and row["title"] == "Obituary of Lars Lind" and found["people"][0]["given"] == "Lars"


def test_a_page_of_an_earlier_reading_changes_nothing(client, con):
    """Read again, a text's people have new numbers: what an open page of the reading before sends isn't taken for
    them."""
    url = client.post("/api/family/read", json={"text": TEXT, "source": SOURCE}, headers=APP).json()["go"]
    rid = int(url.rsplit("/", 1)[1])
    old = fr.load(con, rid)[1]["run"]
    do = _ticked(con, rid)
    client.post(f"/api{url}/again", json={"text": TEXT}, headers=APP)
    for what, body in (("choices", {"p8": "skip"}), ("ticks", {"ticked": {do[0]: False}}), ("apply", {"do": do})):
        r = client.post(f"/api{url}/{what}?run={old}", json=body, headers=APP)
        assert r.status_code == 409 and "read again since" in r.json()["detail"], what
    now = fr.load(con, rid)[1]["run"]
    assert f'data-api="/api{url}/apply?run={now}&amp;who=' in client.get(url).text
    assert client.post(f"/api{url}/apply?run={now}", json={"do": do}, headers=APP).status_code == 200


def test_changes_are_for_who_the_page_showed(client, con, tree):
    """Someone picked in another tab: the changes ticked on this page were listed for someone else."""
    url = client.post("/api/family/read", json={"text": TEXT, "source": SOURCE}, headers=APP).json()["go"]
    do, shown = _ticked(con, int(url.rsplit("/", 1)[1])), _apply_query(client, url)
    client.post(f"/api{url}/choices", json={"p5": str(tree["other_susan"])}, headers=APP)
    r = client.post(f"/api{url}/apply{shown}", json={"do": do}, headers=APP)
    assert r.status_code == 409 and "has changed since this page was loaded" in r.json()["detail"]
    r = client.post(f"/api{url}/apply{_apply_query(client, url)}", json={"do": do}, headers=APP)
    assert r.status_code == 200


def test_changes_made_twice_at_once_are_made_once(client, con, tree, monkeypatch):
    """The button pressed in two tabs at the same moment: the second waits for the first, and adds nobody again."""
    url = client.post("/api/family/read", json={"text": TEXT, "source": SOURCE}, headers=APP).json()["go"]
    do = _ticked(con, int(url.rsplit("/", 1)[1]))
    press = lambda: answers.append(client.post(f"/api{url}/apply", json={"do": do}, headers=APP).status_code)
    answers, make = [], fr.apply

    def apply(*args, **kwargs):  # while the first is at it, the second is pressed
        monkeypatch.setattr(fr, "apply", make)
        other.start()
        other.join(0.5)
        return make(*args, **kwargs)

    other = threading.Thread(target=press)
    monkeypatch.setattr(fr, "apply", apply)
    press()
    other.join(20)
    assert sorted(answers) == [200, 409]
    assert not con.execute("SELECT name FROM person WHERE name LIKE '%(2)'").fetchall()


def test_changes_made_once_and_after_reading_again(client, con, tree):
    """Pressed again from an old page, the button makes nothing and what was made stays shown; made after reading the
    text again, more is added to it."""
    url = client.post("/api/family/read", json={"text": TEXT, "source": SOURCE}, headers=APP).json()["go"]
    rid = int(url.rsplit("/", 1)[1])
    report = lambda: json.loads(fr.load(con, rid)[0]["report"])
    changes = fr.propose(con, *fr.load(con, rid)[1:], SOURCE).changes
    ruth, kim = (next(c.key for c in changes if c.text.startswith(f"Add {name}")) for name in ("Ruth", "Kim"))
    client.post(f"/api{url}/apply", json={"do": [ruth]}, headers=APP)
    first = report()
    r = client.post(f"/api{url}/apply", json={"do": [ruth, kim]}, headers=APP)
    assert r.status_code == 409 and "made already" in r.json()["detail"] and report() == first
    client.post(f"/api{url}/again", json={"text": TEXT}, headers=APP)
    # none of the ticked ones could be made this time: what was made before is still said, and the rest listed
    changes = fr.propose(con, *fr.load(con, rid)[1:], SOURCE).changes
    alice = next(c for c in changes if c.text.startswith("Add Alice"))
    link = next(c for c in changes if alice.key in c.needs)
    r = client.post(f"/api{url}/apply", json={"do": [link.key]}, headers=APP)
    assert r.json()["message"] == "0 changes made, 1 not."
    page = client.get(url).text
    assert "made from an earlier reading of it" in page and "Not made then:" in page and "What changed" not in page
    client.post(f"/api{url}/apply", json={"do": [alice.key]}, headers=APP)
    assert [d["text"][:9] for d in report()["done"]] == ["Add Ruth ", "Add Alice"]
    page = client.get(url).text
    assert "2 changes made" in page and "2 people added" in page
    client.post(f"/api/people/{first['added']['p3']}/remove", headers=APP)
    assert 'Ruth Baker <span class="hint inline">removed from the tree since' in client.get(url).text


def test_while_the_ai_reads_its_page_says_so(client, con, monkeypatch):
    monkeypatch.setattr(reading_routes, "_read_beside", lambda s, now, rid, photos: None)  # the AI never answers
    url = client.post("/api/family/read", json={"text": "<b>Some</b> notes"}, headers=APP).json()["go"]
    page = client.get(url).text
    assert 'class="hourglass"' in page and "The AI is reading it" in page and "so far." in page
    assert 'data-live="' + url + '/progress" data-every="3"' in page
    part = client.get(f"{url}/progress").text
    assert "so far." in part and "<html" not in part and "Make the ticked changes" not in part


def test_reading_photos(client, con):
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(out, "PNG")
    photo = "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()
    r = client.post("/api/family/read", json={"text": "", "photos": [photo, photo]}, headers=APP)
    rid = int(r.json()["go"].rsplit("/", 1)[1])
    assert fr.load(con, rid)[0]["text"] == "1 photos read\n\n1 photos read"  # one asked at a time
    bad = "data:image/png;base64," + base64.b64encode(b"not a photo").decode()
    r = client.post("/api/family/read", json={"photos": [bad]}, headers=APP)
    assert r.status_code == 400 and "can't be opened" in r.json()["detail"]
    r = client.post("/api/family/read", json={"text": ""}, headers=APP)
    assert r.status_code == 400


def test_photos_wait_for_an_ai_that_is_asleep(client, con, cfg, monkeypatch):
    """The AI stops answering at the second of three photos: the first one's text is kept, and reading it again goes on
    with the two left. Nothing is kept of the photos once they are read, or when the reading is deleted."""
    def photo(width):
        out = io.BytesIO()
        Image.new("RGB", (width, 30), "white").save(out, "PNG")
        return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()

    answering = [1]  # how many photos the AI reads before it falls asleep

    def transcribe(cfg_, photos):
        if not answering[0]:
            raise fr.Problem("The AI isn't answering (ConnectError). Is the computer it runs on switched on?")
        answering[0] -= 1
        return f"A page {Image.open(io.BytesIO(photos[0])).width} wide."

    monkeypatch.setattr(fr, "transcribe", transcribe)
    url = client.post("/api/family/read", json={"text": "Typed.", "photos": [photo(40), photo(50), photo(60)]},
                      headers=APP).json()["go"]
    rid = int(url.rsplit("/", 1)[1])
    page = client.get(url).text
    assert "answering (ConnectError)" in page and "The 2 photos whose text isn't copied out yet are kept" in page
    assert fr.load(con, rid)[0]["text"] == "Typed.\n\nA page 40 wide."
    answering[0] = 2
    assert client.post(f"/api{url}/again", json={"text": ""}, headers=APP).status_code == 200
    row = fr.load(con, rid)[0]
    assert row["state"] == "ready" and row["text"] == "Typed.\n\nA page 40 wide.\n\nA page 50 wide.\n\nA page 60 wide."
    assert not fr.photos_left(cfg, rid)
    # nothing typed, and nothing copied out: the photos are enough to read it again
    answering[0] = 0
    url = client.post("/api/family/read", json={"photos": [photo(40)]}, headers=APP).json()["go"]
    assert "The photo whose text isn't copied out yet is kept" in client.get(url).text
    assert client.post(f"/api{url}/again", json={"text": ""}, headers=APP).status_code == 200
    client.post(f"/api{url}/delete", headers=APP)
    assert not list((cfg.data_dir / fr.PHOTOS).iterdir())


def test_a_reading_that_fails_says_why(client, con, monkeypatch):
    def broken(cfg_, text):
        raise fr.Problem("The AI isn't answering (ConnectError). Is the computer it runs on switched on?")

    monkeypatch.setattr(fr, "extract", broken)
    r = client.post("/api/family/read", json={"text": TEXT}, headers=APP)
    page = client.get(r.json()["go"]).text
    assert "answering (ConnectError)" in page and "Read it again" in page


def test_reading_needs_the_ai_on(client, con):
    con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('describe_enabled', 'false')")
    con.commit()
    r = client.post("/api/family/read", json={"text": TEXT}, headers=APP)
    assert r.status_code == 400 and "turned off" in r.json()["detail"]
