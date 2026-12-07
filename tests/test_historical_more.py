"""Historical papers, phases 2 and 3: searching their words (paper_search.py), the AI's card and the people it names
(paper_cards.py), introductions to the family's history (introductions.py), New for you's new documents, and the
papers by person, each person's hung as a museum would (historical.by_person, galleries, timeline)."""
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from lineagebox import (access, accounts, documents, family, historical, introductions, llm, outbox, paper_cards,
                        paper_search, search, settings)
from lineagebox.web import app as webapp
from tests.conftest import LAN
from tests.test_face_checks import photo

APP = {"X-Requested-With": "lineagebox"}


def paper(con, n, title, text, kind="Letter", written=None, folder=1):
    image_id = photo(con, n, "2026-11-25T10:00:00", "filename", folder=folder, path=f"f{folder}/scan{n:03d}.jpg")
    historical.make(con, image_id, kind, title, text=text)
    if written:
        historical.set_details(con, image_id, historical.Details(kind, title, written))
    return image_id


def person(con, name, born=None, died=None):
    pid = con.execute("INSERT INTO person(name, birth_date) VALUES (?, ?)", (name, born)).lastrowid
    if died:
        con.execute("INSERT INTO event(person_id, tag, date, sort_date) VALUES (?, 'DEAT', ?, ?)", (pid, died, died))
    return pid


def indexed(con):
    search.index_new(con)
    con.commit()


# ---- search ----------------------------------------------------------------------------------------------------------

def test_searching_the_words_of_papers(con):
    deed = paper(con, 1, "Deed to the farm", "The farm on Mill Road\nsold to Ben <Baker>")
    letter = paper(con, 2, "Letter to Ada", "Dear Ada,\nthe apple trees bloom.")
    historical.add_pages(con, letter, [photo(con, 3, None, path="f1/scan003.jpg")])
    historical.set_text(con, letter, 2, "Ben sold the farm last week.")
    plain = photo(con, 4, "2015-01-01T10:00:00", path="f1/farm.jpg")  # a photo of a farm, described as one
    con.execute("""INSERT INTO analysis(image_id, model, prompt_version, created_at, caption, raw_json)
                   VALUES (?, 'm', 1, '2026-01-01', 'A farm in winter', '{"caption": "A farm in winter"}')""",
                (plain,))
    con.commit()
    indexed(con)
    found = paper_search.query(con, "farm")
    assert [p["id"] for p in found] == [deed, letter]  # the title says farm too: it comes first
    assert found[1]["hits"][0]["n"] == 2 and "<mark>farm</mark>" in found[1]["hits"][0]["snippet"]
    assert "&lt;Baker&gt;" in found[0]["hits"][0]["snippet"]  # a paper's words are escaped
    assert [r["id"] for r in search.query(con, "farm")] == [plain]  # the photo search leaves papers out
    assert [p["id"] for p in paper_search.query(con, "apple")] == [letter]
    assert paper_search.query(con, "apple", year_from=1990) == []
    ada = person(con, "Ada Miller")
    paper_cards.confirm(con, letter, ada, True)
    indexed(con)
    assert [p["id"] for p in paper_search.query(con, "miller")] == [letter]  # by who is in it
    assert [p["id"] for p in paper_search.query(con, "trees", people=(ada,))] == [letter]
    assert paper_search.query(con, "farm", people=(ada,))[0]["id"] == letter
    historical.not_a_paper(con, deed)
    con.commit()
    indexed(con)
    assert [p["id"] for p in paper_search.query(con, "farm")] == [letter]


# ---- the AI's card ---------------------------------------------------------------------------------------------------

class Summer:
    """The AI summing up a paper: its answer, and what it was asked."""
    model = "summer"

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def chat_json(self, system, user, schema, images=(), temperature=0.1, max_tokens=1024, logprobs=0):
        self.asked.append(user)
        return self.answer, llm.Usage(0, 0, 0.0)


def test_the_card_and_the_people_it_names(con):
    ada = person(con, "Ada Mae Miller", born="1900", died="1980")
    con.execute("INSERT INTO person_name(person_id, name, type) VALUES (?, 'Ada Baker', 'married')", (ada,))
    ben1, ben2 = person(con, "Ben Baker"), person(con, "Ben Baker")  # two of the same name
    young = person(con, "Cora Miller", born="1950")
    letter = paper(con, 1, "scan001", "Dear Ben, I am well. Ada")
    con.commit()
    assert paper_cards.waiting(con) == [letter]
    ai = Summer({"kind": "Letter", "title": "Ada's letter to Ben", "written": "June 3, 1931", "sender": "Ada Baker",
                 "recipient": "Ben Baker", "summary": "Ada writes that she is well.",
                 "people": [{"name": "Ada Baker", "role": "wrote"}, {"name": "Ben Baker", "role": "received"},
                            {"name": "Cora Miller", "role": "named"}, {"name": "Ada", "role": "named"}],
                 "places": ["Mill Road", "Mill Road"], "language": "English"})
    assert paper_cards.make_waiting(con, ai) == 1 and "Dear Ben" in ai.asked[0]
    p = historical.get(con, letter)
    assert (p["kind"], p["title"], p["written_from"], p["sender"], p["summary"]) == \
           ("Letter", "Ada's letter to Ben", "1931-06-03", "Ada Baker", "Ada writes that she is well.")
    assert p["places"] == '["Mill Road"]' and p["card_version"] == paper_cards.VERSION
    named = {x["person_id"]: (x["role"], x["state"]) for x in paper_cards.people(con, letter)}
    # Ada by her married name, at once; a Ben Baker of two only suggested; Cora not born yet; "Ada" alone: anyone
    assert named == {ada: ("wrote", "auto"), ben1: ("received", "suggested"), ben2: ("received", "suggested")}
    assert young not in named
    assert paper_cards.waiting(con) == []
    # a person's word stays when the card is made again; words they correct make it again
    paper_cards.confirm(con, letter, ben1, True, "received")
    paper_cards.confirm(con, letter, ada, False)
    historical.set_text(con, letter, 1, "Dear Ben, I am well. Love, Ada")
    con.commit()
    assert paper_cards.waiting(con) == [letter]
    paper_cards.make_waiting(con, ai)
    named = {x["person_id"]: x["state"] for x in paper_cards.people(con, letter)}
    assert named == {ben1: "user"}  # Ada said it isn't her; the other Ben isn't asked about once one is confirmed
    # a person's own details are never written over
    historical.set_details(con, letter, historical.Details("Card or note", "From Ada", "1931", summary="A note"))
    con.execute("UPDATE document SET card_at = NULL WHERE image_id = ?", (letter,))
    paper_cards.make_waiting(con, ai)
    p = historical.get(con, letter)
    assert (p["kind"], p["title"], p["summary"]) == ("Card or note", "From Ada", "A note")


@pytest.mark.parametrize("said, kind", [
    ("Letter", "Letter"), ("money or tax paper", "Money or tax paper"),  # one of the list, in any case
    ("Receipt", "Money or tax paper"), ("Sams Club Receipt", "Money or tax paper"),  # once forced to "Recipe"
    ("Employment verification letter", "Work record"),  # once "Email"
    ("Dental records release form", "Medical record"),  # once "Diploma"
    ("Report card", "School record"), ("Health insurance card", "Medical record"), ("Invitation", "Card or note"),
    ("Driver license", "Passport or ID"), ("Last will", "Will or legal paper"),
    ("Bowling scorecard", "Other"), ("Homework", "Other"), ("Billboard", "Other"), ("", "Other"),
])
def test_the_kind_in_the_ais_own_words(said, kind):
    assert documents.kind_from(said) == kind


def test_cards_held_to_the_list_of_kinds_are_made_again(con):
    """The kind was once forced into the list's words (a receipt became "Recipe"): those cards are made again, with
    the kind in the AI's words, but never a card the family wrote."""
    receipt = paper(con, 1, "scan001", "SAMS CLUB 09/24/17 MILK 2.99 TOTAL 2.99", kind="Recipe")
    theirs = paper(con, 2, "scan002", "Dear Ben, I am well.")
    con.execute("UPDATE document SET card_at = '2026-11-26T20:13:00', card_version = 1, card_model = 'ministral-3' "
                "WHERE image_id = ?", (receipt,))
    con.execute("UPDATE document SET card_at = '2026-11-26T20:13:00', card_version = 1, card_model = 'family' "
                "WHERE image_id = ?", (theirs,))
    con.commit()
    assert paper_cards.waiting(con) == [receipt]
    assert paper_cards.SCHEMA["properties"]["kind"] == {"type": "string"} and "Money or tax paper" in paper_cards.SYSTEM
    paper_cards.make_waiting(con, Summer({"kind": "Receipt", "title": "Sams Club receipt", "summary": "Milk.",
                                          "people": [], "places": []}))
    assert historical.get(con, receipt)["kind"] == "Money or tax paper" and paper_cards.waiting(con) == []


def test_matching_names():
    import sqlite3
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE person(id INTEGER PRIMARY KEY, name TEXT, birth_date TEXT)")
    con.execute("CREATE TABLE person_name(person_id INTEGER, name TEXT)")
    con.execute("CREATE TABLE event(person_id INTEGER, tag TEXT, sort_date TEXT)")
    con.execute("INSERT INTO event VALUES (2, 'DEAT', '1920')")
    con.executemany("INSERT INTO person VALUES (?, ?, ?)", [(1, "Ada Mae Miller", "1900"), (2, "Zoë Baker", None)])
    assert paper_cards.match_name(con, "Mrs. Ada Miller") == [(1, 0.85)]
    assert paper_cards.match_name(con, "ada mae miller") == [(1, 0.95)]
    assert paper_cards.match_name(con, "A. Miller") == [(1, 0.6)]
    assert paper_cards.match_name(con, "Zoe Baker")[0][0] == 2
    assert paper_cards.match_name(con, "Zoe Baker", 1950)[0][1] < 0.9  # dead thirty years by then
    assert paper_cards.match_name(con, "Ada Miller", 1890) == []  # not born yet
    assert paper_cards.match_name(con, "Ada") == []


# ---- introductions ---------------------------------------------------------------------------------------------------

def family_tree(con):
    """Emma, her mother Ruth, her grandfather Ben, Ruth's sister Joan (Emma's aunt), Joan's son Max (her cousin)."""
    ids = {n: person(con, n) for n in ("Emma Miller", "Ruth Miller", "Ben Baker", "Joan Baker", "Max Baker",
                                        "Ollie Stranger")}
    for name, sex in (("Emma Miller", "female"), ("Ruth Miller", "female"), ("Ben Baker", "male"),
                      ("Joan Baker", "female"), ("Max Baker", "male")):
        con.execute("UPDATE person SET sex = ? WHERE id = ?", (sex, ids[name]))
    family.add_parent(con, ids["Emma Miller"], ids["Ruth Miller"])
    family.add_parent(con, ids["Ruth Miller"], ids["Ben Baker"])
    family.add_parent(con, ids["Joan Baker"], ids["Ben Baker"])
    family.add_parent(con, ids["Max Baker"], ids["Joan Baker"])
    return ids


def about(con, paper_id, pid):
    paper_cards.confirm(con, paper_id, pid, True, "about")


def test_introductions_closest_family_first(con):
    ids = family_tree(con)
    papers = {
        "cousin": paper(con, 1, "Max's report card", "Max did well", "School record"),
        "deed": paper(con, 2, "Ben's deed", "The farm", "Property record"),
        "grandpa": paper(con, 3, "Ben's letter", "Dear Ruth", "Letter"),
        "mother": paper(con, 4, "Ruth's diploma", "Ruth Miller", "Diploma"),
        "nobody": paper(con, 5, "A recipe", "Two cups of flour", "Recipe"),
        "stranger": paper(con, 6, "Ollie's letter", "Hello", "Letter"),
        "private": paper(con, 7, "Ben's pay stub", "Employee 123-45-6789", "Letter"),
        "blank": paper(con, 8, "An empty scan", "", "Letter"),
    }
    for key, who in (("cousin", "Max Baker"), ("deed", "Ben Baker"), ("grandpa", "Ben Baker"),
                     ("mother", "Ruth Miller"), ("stranger", "Ollie Stranger"), ("private", "Ben Baker")):
        about(con, papers[key], ids[who])
    con.commit()
    emma = access.Viewer(account={"id": 5, "person_id": ids["Emma Miller"], "role": "admin"}, admin=True)
    order = [p["id"] for p in introductions.ranked(con, con, emma, date(2026, 11, 26))]
    by_id = {v: k for k, v in papers.items()}
    # her mother, then her grandfather (his letter before his deed), her cousin, then those not of her family
    assert [by_id[i] for i in order] == ["mother", "grandpa", "deed", "cousin", "stranger", "nobody"]
    first = introductions.offer(con, con, con, emma, date(2026, 11, 26))
    assert first["id"] == papers["mother"] and first["about"][0]["kin"] == "mother"
    assert introductions.offer(con, con, con, emma)["id"] == papers["mother"]  # the same, until opened or skipped
    introductions.mark_seen(con, emma, papers["mother"])
    second = introductions.offer(con, con, con, emma)
    assert second["id"] == papers["grandpa"] and second["about"][0]["kin"] == "grandfather"
    introductions.skip(con, emma, papers["grandpa"])
    con.commit()
    assert introductions.offer(con, con, con, emma)["id"] == papers["deed"]  # Show me another: behind the rest
    # a letter written on this day in an earlier year comes first that day
    historical.set_details(con, papers["cousin"], historical.Details("School record", "Max's report card",
                                                                     "November 26, 1990"))
    con.commit()
    assert introductions.ranked(con, con, emma, date(2026, 11, 26))[0]["id"] == papers["cousin"]


def test_who_gets_introductions(con, cfg):
    ids = family_tree(con)
    letter = paper(con, 1, "Ben's letter", "Dear Ruth")
    about(con, letter, ids["Ben Baker"])
    con.commit()
    house = access.Viewer()  # no family accounts: by the person marked as "me"
    assert introductions.ranked(con, con, house) == []
    settings.put(con, "me", ids["Emma Miller"])
    assert [p["id"] for p in introductions.ranked(con, con, house)] == [letter]
    # a friend's account (someone in the tree with no family there): none, unless a line was shared with it
    friend_id = accounts.add(con, "friend@example.com", ids["Ollie Stranger"])
    con.commit()
    friend = access.compute(con, dict(accounts.get(con, friend_id)))
    assert introductions.who_for(con, friend) == (None, [])
    con.execute("INSERT INTO access_rule(account_id, person_id, show, branch) VALUES (?, ?, 1, 1)",
                (friend_id, ids["Ruth Miller"]))
    con.commit()
    friend = access.compute(con, dict(accounts.get(con, friend_id)))
    scoped = access.scope(con, friend)
    found = introductions.ranked(scoped, con, friend)
    assert [p["id"] for p in found] == [letter]
    assert introductions.about_line(con, friend, found[0])[0]["kin"] is None  # named, not "your grandfather"


def test_the_mark_in_the_menu(con):
    letter = paper(con, 1, "A letter", "Dear Ruth")
    con.commit()
    house = access.Viewer()
    morning = datetime(2026, 11, 26, 9, 0)
    assert introductions.waiting_mark(con, house, "day", morning)
    assert not introductions.waiting_mark(con, house, "never", morning)
    con.execute("INSERT INTO paper_offer(account_id, paper_id, offered_at) VALUES (0, ?, '2026-11-26T08:00:00')",
                (letter,))
    assert not introductions.waiting_mark(con, house, "day", morning)  # offered today already
    assert introductions.waiting_mark(con, house, "day", datetime(2026, 11, 27, 9, 0))
    assert not introductions.waiting_mark(con, house, "week", datetime(2026, 11, 27, 9, 0))  # the same week
    introductions.mark_seen(con, house, letter)
    assert not introductions.waiting_mark(con, house, "day", datetime(2026, 11, 28, 9, 0))  # nothing left to meet


# ---- the pages ---------------------------------------------------------------------------------------------------------

def test_the_pages_of_phases_two_and_three(con, cfg):
    ids = family_tree(con)
    settings.put(con, "me", ids["Emma Miller"])
    letter = paper(con, 1, "Ben's letter", "Dear Ruth, the farm is sold.")
    note = paper(con, 2, "A note", "The farm is ours again.")
    about(con, letter, ids["Ben Baker"])
    con.execute("INSERT INTO paper_person(paper_id, person_id, role, name, state, at) "
                "VALUES (?, ?, 'named', 'Ruth', 'suggested', '2026-11-26')", (letter, ids["Ruth Miller"]))
    con.commit()
    indexed(con)
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/historical").text
    assert "From your family" in page and "your grandfather Ben Baker" in page
    assert f"/api/historical/introduction/{letter}/skip" in page
    assert 'class="side-waiting"' not in page  # offered just now: no mark
    found = client.get("/historical?q=farm").text
    assert "<mark>farm</mark>" in found and "Ben" in found and "From your family" not in found
    part = client.get("/search/papers?q=farm").text
    assert "Historical" in part and f"/historical/{letter}#page-1" in part
    assert 'data-later="/search/papers?q=farm"' in client.get("/search?q=farm").text
    assert client.get("/search/papers?q=nothingatall").text.strip() == ""
    one = client.get(f"/historical/{letter}").text  # opened: marked seen, never offered again
    assert "Is “Ruth” Ruth Miller?" in one and "In it:" in one
    assert con.execute("SELECT count(*) FROM paper_seen WHERE paper_id = ?", (letter,)).fetchone()[0] == 1
    assert f"/historical/{note}" in client.get("/historical").text.split("</section>")[0]  # the next one offered
    r = client.post(f"/api/historical/{letter}/people/{ids['Ruth Miller']}", json={"yes": True}, headers=APP)
    assert r.status_code == 200 and "Is “Ruth”" not in client.get(f"/historical/{letter}").text
    papers_part = client.get(f"/person/{ids['Ben Baker']}/papers").text
    assert "Ben&#39;s letter" in papers_part and "about them" in papers_part
    assert client.get(f"/person/{ids['Max Baker']}/papers").text.strip() == ""
    assert client.post(f"/api/historical/introduction/{note}/skip", headers=APP).status_code == 200
    assert client.post("/api/settings", json={"introduce_every": "week"}, headers=APP).status_code == 200
    assert settings.current(con, cfg).introduce_every == "week"
    assert client.post("/api/settings", json={"introduce_every": "hourly"}, headers=APP).status_code == 400


def test_new_documents_on_new_for_you(con):
    assert outbox.new_papers(con) == 0  # the first time: nothing told, it is all new
    con.execute("UPDATE settings SET value = '\"2020-01-01T00:00:00\"' WHERE key = ?", (outbox.PAPERS_TOLD,))
    letter = paper(con, 1, "A letter", "Dear Ruth")
    unread = photo(con, 2, None, path="f1/two.jpg")
    historical.mark(con, unread, "Letter", "Not read yet")
    con.commit()
    assert outbox.new_papers(con) == 1  # the one read; the other waits until it is
    events = [e for e in outbox.for_viewer(con, access.Viewer()) if e["kind"] == "new_papers"]
    assert len(events) == 1 and events[0]["text"] == "A new document in Historical"
    assert events[0]["href"] == f"/historical/{letter}"
    assert settings.get(con, outbox.PAPERS_WAITING) == [unread]


# ---- by person -------------------------------------------------------------------------------------------------------

def people_and_papers(con):
    """Emma's family's papers: Ben's letter (about him) and the deed to his farm (a record of him), Ruth's award (the
    card names her), Joan's clipping (she was added to it by hand; the card named her too), and a recipe no one is
    linked to."""
    ids = family_tree(con)
    con.execute("UPDATE person SET birth_date = '1900-03-01' WHERE id = ?", (ids["Ben Baker"],))
    con.execute("INSERT INTO event(person_id, tag, date, sort_date) VALUES (?, 'DEAT', '1980', '1980-06-01')",
                (ids["Ben Baker"],))
    settings.put(con, "me", ids["Emma Miller"])
    p = {"letter": paper(con, 1, "Ben's letter", "Dear Ruth, the farm is sold.", written="June 3, 1931"),
         "deed": paper(con, 2, "Deed to the farm", "Sold to Ben Baker.", kind="Property record", written="1950"),
         "award": paper(con, 3, "Ruth's prize", "First prize to Ruth Miller.", kind="Award or certificate"),
         "clipping": paper(con, 4, "The fair", "Joan Baker won.", kind="Newspaper clipping", written="1935"),
         "recipe": paper(con, 5, "Apple pie", "Six apples.", kind="Recipe")}
    about(con, p["letter"], ids["Ben Baker"])
    con.execute("INSERT INTO citation(image_id, person_id) VALUES (?, ?)", (p["deed"], ids["Ben Baker"]))
    for paper_id, pid, name in ((p["award"], ids["Ruth Miller"], "Ruth"), (p["clipping"], ids["Joan Baker"], "Joan")):
        con.execute("INSERT INTO paper_person(paper_id, person_id, role, name, state, at) "
                    "VALUES (?, ?, 'named', ?, 'auto', '2026-11-26')", (paper_id, pid, name))
    con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-11-26')",
                (p["clipping"], ids["Joan Baker"]))
    con.commit()
    return ids, p


def test_the_papers_by_person(con):
    ids, p = people_and_papers(con)
    found = historical.by_person(con)
    assert [x["name"] for x in found["people"]] == ["Ben Baker", "Joan Baker", "Ruth Miller"]  # the most papers first
    ben = found["people"][0]
    assert ben["count"] == 2 and ben["years"] == "1900–1980"
    assert [s["id"] for s in ben["sample"]] == [p["letter"], p["deed"]]  # about him, then a record of him
    assert ben["kinds"] == [("Letter", 1), ("Property record", 1)]
    assert [x["id"] for x in found["nobody"]] == [p["recipe"]]
    # added to it by hand comes before named in it
    assert historical.for_person(con, ids["Joan Baker"])[0]["how"] == "shown"
    # hung by part of a life, in the galleries' order, every kind in one
    papers_of_ben = historical.for_person(con, ids["Ben Baker"])
    assert [(key, [x["id"] for x in items]) for key, items in historical.galleries(papers_of_ben)] == [
        ("letters", [p["letter"]]), ("home", [p["deed"]])]
    assert {kind for _, kinds in historical.GALLERIES for kind in kinds} == set(documents.KINDS)
    assert historical.galleries([dict(papers_of_ben[0], kind="Something new")])[0][0] == "other"
    # his life's line: from his birth to his death, a dot for each year a paper was written
    line = historical.timeline(papers_of_ben, "1900-03-01", "1980-06-01")
    assert (line["first"], line["last"]) == (1900, 1980) and line["born"] == {"year": 1900, "at": 0}
    assert [(x["year"], x["at"]) for x in line["points"]] == [(1931, 38.75), (1950, 62.5)]
    assert [m["year"] for m in line["marks"]] == [1900, 1920, 1940, 1960, 1980]
    assert historical.timeline(papers_of_ben, None, None)["marks"][0]["year"] == 1931  # papers alone
    assert historical.timeline(historical.for_person(con, ids["Ruth Miller"]), None, None) is None  # no date
    assert historical.timeline([papers_of_ben[0]], None, None) is None  # one year in all


def test_the_historical_pages_by_person(con, cfg):
    ids, p = people_and_papers(con)
    ben = ids["Ben Baker"]
    con.execute("INSERT INTO paper_person(paper_id, person_id, role, name, state, at) "
                "VALUES (?, ?, 'named', 'B. Baker', 'suggested', '2026-11-26')", (p["recipe"], ben))
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/historical").text
    # the people closest to Emma first (her mother before her aunt), with what they are to her
    assert 'class="near-people"' in page and page.index(f'"/historical/person/{ids["Ruth Miller"]}"') < \
           page.index(f'"/historical/person/{ids["Joan Baker"]}"')
    assert "your grandfather" in page and "2 documents" in page and 'href="/historical/people"' in page
    assert 'href="/historical?nobody=1"' in page and "1 document not linked to anyone yet" in page
    assert 'href="/historical" aria-current="page"' in page and "historical-facets" not in page
    everyone = client.get("/historical/people").text  # everyone, A to Z by surname: the Bakers before Ruth Miller
    assert everyone.index(f'"/historical/person/{ben}"') < everyone.index(f'"/historical/person/{ids["Ruth Miller"]}"')
    assert 'id="letter-B"' in everyone and "your grandfather" in everyone
    joan = client.get("/historical/people?q=joan").text
    assert "Joan Baker" in joan and "Ben Baker" not in joan and "1 of 3 people" in joan
    every = client.get("/historical?all=1").text
    assert 'href="/historical?all=1" aria-current="page"' in every and "history-people" not in every
    assert all(title in every for title in ("Ben&#39;s letter", "Deed to the farm", "Apple pie"))
    assert 'href="?all=1&amp;kind=Recipe"' in every or "kind=Recipe" in every  # its filters keep the list
    assert 'href="?all=1&amp;nobody=1"' in every  # the papers no one is linked to, as a filter
    alone = client.get("/historical?nobody=1").text
    assert "Apple pie" in alone and "Deed to the farm" not in alone and "Not linked to anyone" in alone
    exhibit = client.get(f"/historical/person/{ben}").text
    assert "<h1>Ben Baker</h1>" in exhibit and "1900–1980 · your grandfather" in exhibit
    assert exhibit.index('id="gallery-letters"') < exhibit.index('id="gallery-home"')
    assert "Letters and cards" in exhibit and "Home and money" in exhibit and "School and honors" not in exhibit
    assert f'href="/historical/{p["letter"]}"' in exhibit and "about them" in exhibit
    assert "written from 1931 to 1950" in exhibit and "born 1900" in exhibit and "died 1980" in exhibit
    assert f'href="#paper-{p["letter"]}" style="left: 38.75%"' in exhibit
    assert 'id="exhibit-suggested-h"' in exhibit and "Is “B. Baker” Ben Baker?" in exhibit
    r = client.post(f"/api/historical/{p['recipe']}/people/{ben}", json={"yes": True}, headers=APP)
    assert r.status_code == 200
    exhibit = client.get(f"/historical/person/{ben}").text  # a Yes hangs it with the rest
    assert 'id="gallery-writings"' in exhibit and 'id="exhibit-suggested-h"' not in exhibit
    assert "not linked to anyone yet" not in client.get("/historical").text
    nothing = client.get(f"/historical/person/{ids['Max Baker']}")
    assert nothing.status_code == 200 and "No document is linked to them yet" in nothing.text
    assert client.get("/historical/person/99999").status_code == 404
    assert f'href="/historical/person/{ben}"' in client.get(f"/person/{ben}/papers").text


# ---- the pages people are on -----------------------------------------------------------------------------------------

def test_the_pages_people_are_on(con, cfg):
    """A family history's chapter names many people, each on a page or two: their links to it remember those pages,
    which open it there and follow the pages when they move, leave, or come in (paper_person.pages)."""
    assert historical.page_ranges([9, 3, 4, 5, 4]) == "3-5, 9" and historical.page_ranges([]) == ""
    assert historical.page_list("[3, 1, 1]") == [1, 3]
    assert historical.page_list("nonsense") == historical.page_list('{"a": 1}') == historical.page_list(None) == []
    chapter = paper(con, 1, "Second Generation", "John Gossler was born in 1751.", kind="Book or booklet")
    historical.add_pages(con, chapter, [photo(con, 2, None, path="f1/scan002.jpg"),
                                        photo(con, 3, None, path="f1/scan003.jpg")])
    historical.set_text(con, chapter, 2, "Ada Baker married in 1780.")
    historical.set_text(con, chapter, 3, "John GOSSLER died in 1820.")
    john, ada = person(con, "John Gossler"), person(con, "Ada Miller")
    assert historical.pages_naming(con, chapter, ["John  Gossler", ""]) == [1, 3]  # whole words, any case
    assert historical.pages_naming(con, chapter, ["Gossle"]) == []
    for pid, pages in ((john, "[1, 3]"), (ada, "[2]")):
        con.execute("INSERT INTO paper_person(paper_id, person_id, role, name, state, at, pages) "
                    "VALUES (?, ?, 'about', NULL, 'user', '2026-11-28', ?)", (chapter, pid, pages))
    con.commit()
    mine = historical.for_person(con, ada)[0]
    assert (mine["at"], mine["label"], mine["cover"]) == ([2], "2", f"{2:064x}")  # her page, not the first
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get(f"/historical/{chapter}").text
    assert f'href="#page-1">pages 1, 3</a>' in page  # on John's name
    on_two = page[page.index('id="page-2"'):page.index('id="page-3"')]
    assert "On this page:" in on_two and f'href="/historical/person/{ada}"' in on_two and "John Gossler" not in on_two
    exhibit = client.get(f"/historical/person/{john}").text
    assert f'href="/historical/{chapter}#page-1"' in exhibit and "on pages 1, 3 of 3" in exhibit
    assert f'href="/historical/{chapter}#page-2"' in client.get(f"/person/{ada}/papers").text
    # pages that move take the people on them along
    historical.move_page(con, chapter, 3, 2)
    assert historical.people_on_pages(con, chapter) == {john: [1, 2], ada: [3]}
    # a page taken out is a paper of its own, with the people on it
    alone = historical.take_out(con, chapter, 3)
    assert historical.people_on_pages(con, chapter) == {john: [1, 2]}
    assert [(x["person_id"], x["state"], x["pages"]) for x in paper_cards.people(con, alone)] == [(ada, "user", None)]
    # and put back in, they are on it again, at its new place
    historical.add_pages(con, chapter, [alone])
    assert historical.people_on_pages(con, chapter) == {john: [1, 2], ada: [3]}
    # the AI's card links the people it names on the pages that name them
    con.execute("DELETE FROM paper_person WHERE paper_id = ?", (chapter,))
    con.execute("UPDATE document SET card_at = NULL WHERE image_id = ?", (chapter,))
    con.commit()
    ai = Summer({"kind": "Book or booklet", "title": "Second Generation", "summary": "John's family.",
                 "people": [{"name": "John Gossler", "role": "about"}, {"name": "Ada Miller", "role": "named"}]})
    paper_cards.make_waiting(con, ai)
    assert historical.people_on_pages(con, chapter) == {john: [1, 2]}  # Ada isn't on a page by that name
    assert {x["person_id"] for x in paper_cards.people(con, chapter)} == {john, ada}


# ---- moments from the family history ------------------------------------------------------------------------------

def test_moments_from_the_family_history(con, cfg):
    """The tree's events that make a story, by theme: crossing to a new country, service (and the war it was likely
    in), offices, land, honors, and the weddings of the viewer's parents' and grandparents' generations; each leading
    to the page of the paper that tells it, and found by a search of the papers."""
    from lineagebox import events, moments
    ids, p = people_and_papers(con)  # Emma is "me": Ruth her mother, Ben her grandfather, Joan her aunt, Max a cousin
    emma, ruth, ben, joan, max_ = (ids[n] for n in ("Emma Miller", "Ruth Miller", "Ben Baker", "Joan Baker",
                                                     "Max Baker"))
    chapter = paper(con, 10, "The Bakers", "Ben Baker came over in 1910.", kind="Family record")
    historical.add_pages(con, chapter, [photo(con, 11, None, path="f1/scan011.jpg")])
    historical.set_text(con, chapter, 2, "Ben Baker was elected mayor.")
    con.execute("INSERT INTO paper_person(paper_id, person_id, role, state, at, pages) "
                "VALUES (?, ?, 'about', 'user', '2026-11-28', '[2]')", (chapter, ben))

    def event(pid, tag, when="", note="", kind="", place=""):
        return events.save(con, None, tag=tag, person_id=pid, date_text=when, note=note, kind=kind, place=place)

    event(ben, "IMMI", "1910", "came over on the Lusitania", place="New York")
    event(ben, "MILI", "1917", "Private, 70th Engineers")
    mayor = event(ben, "EVEN", "1931", "elected mayor of Fairview", kind="Office")
    event(ruth, "EVEN", "1950", "bought the farm on Mill Road, 80 acres", kind="Land")
    event(joan, "OCCU", "", "", kind="bought a store, which she sold")  # a store isn't land
    event(max_, "GRAD", "1960", "valedictorian of Fairview High School")
    event(ruth, "BIRT", "1925")  # a birth is no moment
    con.execute("INSERT INTO citation(image_id, event_id) VALUES (?, ?)", (chapter, mayor))
    tom, ann, sam = person(con, "Tom Miller"), person(con, "Ann Baker"), person(con, "Sam Stranger")
    for a, b, when in ((ruth, tom, "June 1948"), (ben, ann, "1922"), (max_, sam, "1985")):
        family.add_partner(con, a, b, True, "married")
        events.save(con, None, tag="MARR", couple=(a, b), date_text=when)
    con.commit()

    found = moments.collect(con)
    themes = {t.key: [m["what"] or m["label"] for m in found["by_theme"][t.key]] for t in moments.THEMES}
    assert themes["immigration"] == ["came over on the Lusitania"]
    assert themes["service"] == ["Private, 70th Engineers"]
    assert themes["office"] == ["elected mayor of Fairview"]
    assert themes["land"] == ["bought the farm on Mill Road, 80 acres"]
    assert themes["honors"] == ["valedictorian of Fairview High School"]
    weddings = found["by_theme"]["weddings"]  # her mother's, then her grandfather's (closest first); not her cousin's
    assert [m["year"] for m in weddings] == [1948, 1922]
    assert weddings[0]["kin"] == "mother" and weddings[1]["kin"] == "grandfather"
    service = found["by_theme"]["service"][0]
    assert service["war"] == "World War I" and service["kin"] == "grandfather" and service["line"]
    assert found["by_theme"]["office"][0]["paper"] == {"id": chapter, "title": "The Bakers", "page": 2}
    # the timeline: oldest first, by century and decade; Emma's own line leaves her aunt and cousin out
    eras = moments.timeline(found)
    assert [e["century"] for e in eras] == [19] and eras[0]["decades"][0]["decade"] == 1910
    line = [m["names"][0] for e in moments.timeline(found, whose=emma, direct=True) for d in e["decades"]
            for m in d["moments"]]
    assert "Max Baker" not in line and "Ben Baker" in line
    # a search names a theme, a war, or words
    assert moments.search(found, "immigration")[0] == ["immigration"]
    asked, war = moments.search(found, "World War I")
    assert asked == ["service"] and [m["what"] for m in war] == ["Private, 70th Engineers"]
    assert [m["what"] for m in moments.search(found, "mill road")[1]] == ["bought the farm on Mill Road, 80 acres"]
    assert moments.short_kin("great-great-great-grandfather") == "3× great-grandfather"

    # whose family: Emma's own first (her blood relatives, her cousin too); her husband Luke's, his father's crossing
    # and his parents' wedding; or everyone's
    luke, carl, rose = person(con, "Luke Fisher"), person(con, "Carl Fisher"), person(con, "Rose Fisher")
    family.add_partner(con, emma, luke, True, "married")
    family.add_parent(con, luke, carl)
    family.add_parent(con, luke, rose)
    family.add_partner(con, carl, rose, True, "married")
    events.save(con, None, tag="MARR", couple=(carl, rose), date_text="1928")
    event(carl, "IMMI", "1905", "came over from Bremen")
    con.commit()
    found = moments.collect(con)
    assert [(r["id"], r["kind"]) for r in found["lines"]] == [(emma, "you"), (luke, "partner")]
    assert moments.default_line(found) == emma

    def names(**how):
        return {n for e in moments.timeline(found, **how) for d in e["decades"] for m in d["moments"] for n in m["names"]}

    assert "Max Baker" in names(whose=emma) and "Carl Fisher" not in names(whose=emma)
    assert {"Carl Fisher", "Rose Fisher"} <= names(whose=luke) and "Ben Baker" not in names(whose=luke)
    assert {"Carl Fisher", "Ben Baker", "Max Baker"} <= names()

    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/historical").text
    assert "Moments from the family history" in page and "came over on the Lusitania" in page
    assert f'href="/historical/{chapter}#page-2"' in page  # the mayor's moment leads to his page of the chapter
    assert "Told in The Bakers" in page and "your grandfather" in page and "World War I" in page
    assert 'class="timeline-teaser"' in page and "1910–1960" in page
    one = client.get("/historical/moments/office").text
    assert "elected mayor of Fairview" in one and 'aria-current="true">Public service' in one
    assert client.get("/historical/moments/nothing").status_code == 404
    timeline = client.get("/historical/timeline").text
    assert "The 1900s" in timeline and "1910s" in timeline and "came over on the Lusitania" in timeline
    assert "came over from Bremen" not in timeline  # her own family first
    assert f'href="/historical/timeline?whose={emma}" aria-current="true"' in timeline
    assert ">Luke's family</a>" in timeline and "Direct line only" in timeline
    theirs = client.get(f"/historical/timeline?whose={luke}").text
    assert "came over from Bremen" in theirs and "Lusitania" not in theirs
    everyone = client.get("/historical/timeline?whose=all").text
    assert "came over from Bremen" in everyone and "Lusitania" in everyone and "direct=1" not in everyone
    assert "valedictorian" not in client.get("/historical/timeline?line=1").text  # the old address: her direct line
    assert "came over from Bremen" not in client.get("/historical/timeline?whose=99999").text  # not one of hers
    narrowed = client.get("/historical/timeline?theme=land").text
    assert "bought the farm on Mill Road" in narrowed and "Lusitania" not in narrowed
    searched = client.get("/historical?q=immigration").text
    assert 'id="searched-h">Immigration' in searched and "came over on the Lusitania" in searched
