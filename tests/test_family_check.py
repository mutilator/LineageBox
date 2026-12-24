"""Cleanup → Family tree: what looks wrong or unfinished in the family tree, and putting it right."""
import re

from fastapi.testclient import TestClient

from lineagebox import events, family, family_check, people
from lineagebox.web import app as webapp
from tests.conftest import LAN
from tests.test_access_web import signed_in, site  # noqa: F401 - site is a fixture

APP = {"X-Requested-With": "lineagebox"}


def test_family_tree_problems(con, cfg):
    pid = lambda name: people.person_id(con, name)
    paul, linda, gina, nadia = pid("Paul Bishop"), pid("Linda Bishop"), pid("Gina Bishop"), pid("Nadia Bishop")
    family.link(con, paul, "wife", linda)
    family.link(con, gina, "father", paul)  # entered before her mother was: Paul's wife is offered
    family.link(con, nadia, "father", paul)
    cara, joel = pid("Cara Elliott"), pid("Joel Conway")
    family.link(con, cara, "brother", joel)  # siblings, no parents for either
    lyle, lena = pid("Lyle Hart"), pid("Lena Hart")
    family.link(con, lyle, "parent", lena)  # a parent with no sex, and one parent
    teddy, erin, ted = pid("Teddy Carver"), pid("Erin Moss"), pid("Ted Carver")
    family.link(con, teddy, "mother", erin)
    family.link(con, teddy, "father", ted)  # parents never entered as partners
    sam, sam_jr = pid("Sam"), pid("Sam Smith")
    family.link(con, sam_jr, "father", sam)  # the same first name, but father and son
    wendy, wendy_quist = pid("Wendy"), pid("Wendy Quist")  # maybe one person
    events.save(con, None, tag="BIRT", person_id=paul, date_text="1985")
    events.save(con, None, tag="BIRT", person_id=gina, date_text="1980")  # before her father
    con.commit()

    found = {}
    for i in family_check.check(con):
        found.setdefault(i.kind, []).append(i)
    text = lambda kind: [i.text for i in found.get(kind, [])]
    assert text("one_parent") == ["Gina Bishop: only Paul Bishop is entered", "Lyle Hart: only Lena Hart is entered",
                                  "Nadia Bishop: only Paul Bishop is entered", "Sam Smith: only Sam is entered"]
    assert found["one_parent"][0].choices == [linda]
    assert text("no_parents") == ["Cara Elliott and Joel Conway"]
    assert text("dates") == ["Gina Bishop: born in 1980, when Paul Bishop (born 1985) was not yet born"]
    assert text("twice") == ["Wendy and Wendy Quist"]  # not Sam and his son Sam Smith
    assert text("no_sex") == ["Lena Hart, parent of Lyle Hart"]  # Sam was entered as a father
    assert text("not_partners") == ["Erin Moss and Ted Carver, parents of Teddy Carver"]

    client = TestClient(webapp.create_app(cfg), client=LAN)
    assert 'href="/cleanup/family"' in client.get("/cleanup").text
    page = client.get("/cleanup/family").text
    assert "Only one parent" in page and "Linda Bishop is the other parent" in page and "Maybe one person" in page
    # the other parent, in one click from here or from the parent's page
    assert client.post("/api/family/link", json={"a": gina, "what": "parent", "b": linda}).status_code == 403
    assert client.post("/api/family/link", json={"a": gina, "what": "parent", "b": 9999}, headers=APP).status_code == 404
    assert client.post("/api/family/link", json={"a": gina, "what": "parent", "b": linda}, headers=APP).status_code == 200
    assert family.load(con).parents[gina] == {paul, linda}
    pauls = client.get(f"/person/{paul}").text
    assert f'data-body=\'{{"a": {nadia}, "b": {linda}, "what": "parent"}}\'' in pauls
    assert "Linda Bishop is the other parent" in pauls
    assert f'data-body=\'{{"a": {gina}, "b": {linda}, "what": "parent"}}\'' not in pauls  # she has both now
    # someone with one parent entered has an empty box for the other, which opens the form to add them
    assert 'class="fcard ghost"' in client.get(f"/person/{lyle}").text
    assert 'class="fcard ghost"' not in client.get(f"/person/{gina}").text
    assert client.post(f"/api/people/{lyle}/link", json={"name": "Ray Hart", "word": "father"}, headers=APP).status_code == 200

    # right as it is: not listed again
    key = found["twice"][0].key
    assert client.post("/api/family/checks/ok", json={"key": key}, headers=APP).status_code == 200
    left = {i.key for i in family_check.check(con)}
    assert key not in left and f"one_parent:{gina}" not in left and f"one_parent:{lyle}" not in left


def _texts(con, kind="dates"):
    return [i.text for i in family_check.check(con) if i.kind == kind]


def test_a_date_known_as_before_or_after_is_not_that_very_year(con):
    """Someone who died "after 1910" was alive in 1910, and born "before 1900" may be long before: only what can't be
    right whatever the dates mean is a problem."""
    pa, kid = people.person_id(con, "Pa Miller"), people.person_id(con, "Kid Miller")
    family.link(con, kid, "father", pa)
    say = lambda pid, tag, when, **more: events.save(con, None, tag=tag, person_id=pid, date_text=when, **more)  # noqa: E731
    say(pa, "BIRT", "before 1900")
    say(pa, "DEAT", "after 1910")
    say(pa, "RESI", "1920", place="Salem, Oregon")
    say(kid, "BIRT", "1905")
    assert _texts(con) == []
    # what can't be right however they are read still is
    say(pa, "BIRT", "after 1899")
    say(pa, "DEAT", "between 1908 and 1912")
    say(kid, "BIRT", "about 1908")
    assert _texts(con) == [
        "Kid Miller: born about 1908, when Pa Miller (born after 1899) was at most 11",
        "Pa Miller: lived in Salem in 1920, after dying between 1908 and 1912"]
    say(pa, "BIRT", "before 1830")
    assert _texts(con)[0] == "Kid Miller: born about 1908, when Pa Miller was at least 76"


def test_the_events_of_a_wrong_date_are_said_in_words(con):
    """"graduated in 1969", never the file's code for it; a memorial (an "other event") may come after a death."""
    ed, flo = people.person_id(con, "Ed Miller"), people.person_id(con, "Flo Miller")
    family.link(con, ed, "wife", flo)
    for tag, when in (("BIRT", "1947"), ("DEAT", "1890"), ("GRAD", "1969"), ("RESI", "1899"), ("CENS", "1950"),
                      ("OCCU", "1970")):
        events.save(con, None, tag=tag, person_id=ed, date_text=when)
    events.save(con, None, tag="EVEN", person_id=ed, date_text="1991", kind="Memorial service")
    events.save(con, None, tag="MARL", couple=(ed, flo), date_text="1968")
    after = ", after dying in 1890"
    assert _texts(con) == ["Ed Miller: died in 1890, before being born in 1947", *(
        f"Ed Miller: {what}{after}" for what in ("born in 1947", "graduated in 1969", "had a home in 1899",
                                                 "in a census in 1950", "worked in 1970", "marriage license in 1968"))]


def test_a_child_adopted_by_a_stepparent_lacks_nobody(con):
    pid = lambda name: people.person_id(con, name)  # noqa: E731
    kid, mom, dad, steve, orphan = pid("Kid"), pid("Mom"), pid("Dad"), pid("Steve"), pid("Orla")
    for word, who in (("mother", mom), ("father", dad), ("adoptive father", steve)):
        family.link(con, kid, word, who)
    family.link(con, steve, "wife", mom)
    family.link(con, dad, "ex-wife", mom)
    family.link(con, orphan, "adoptive father", steve)  # nobody says who else adopted her
    assert _texts(con, "one_parent") == ["Orla: only Steve is entered as an adoptive parent"]


def test_what_a_merge_leaves_twice_is_listed(con, cfg):
    """Two entries of one person merged, each with parents and a partner of their own: more than two parents by birth,
    two partners at once. Neither can be entered, so both are listed, to put right."""
    pid = lambda name: people.person_id(con, name)  # noqa: E731
    kid, kid2 = pid("Kit Miller"), pid("Kitty Miller")
    for child, word, name in ((kid, "father", "Al Miller"), (kid, "mother", "Bea Miller"), (kid2, "father", "Alan M"),
                              (kid2, "mother", "Beatrice M"), (kid, "husband", "Cal Baker"),
                              (kid2, "husband", "Dan Porter")):
        family.link(con, child, word, pid(name))
    people.merge(con, kid2, kid)
    con.commit()
    assert _texts(con, "more_parents") == ["Kit Miller: Al Miller, Alan M, Bea Miller and Beatrice M are all entered"]
    assert _texts(con, "two_partners") == ["Kit Miller: Cal Baker and Dan Porter"]
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/cleanup/family").text
    assert "More than two parents" in page and "Dan Porter is a former partner" in page
    body = {"a": kid, "b": pid("Dan Porter"), "what": "former"}
    assert client.post("/api/family/current", json=body, headers=APP).status_code == 200
    assert _texts(con, "two_partners") == []
    events.set_deceased(con, pid("Cal Baker"), True)  # a widow's new husband is no problem
    family.set_current(con, kid, pid("Dan Porter"), True)
    assert _texts(con, "two_partners") == []


def test_a_member_is_shown_what_the_whole_tree_has(site, cfg, con):
    """A member's part of the tree leaves out the links to people outside it. Cora sees Jake, the son of her brother
    Sam's wife Tina, but not Jake's father Ed, Tina's former husband: Jake isn't a child with one parent for her, nor
    is Sam offered as his other parent. Hal, whom an admin shows her on his own, isn't "not placed yet": he has a
    brother she doesn't see. What the whole tree has wrong is listed to her as she sees it (the photos she sees), and
    an admin's fine as it is covers a photo problem even when she sees fewer of its photos."""
    p, ph, who = site["people"], site["photos"], site["who"]
    wes = people.person_id(con, "Wes Lane")  # linked to nobody at all
    for pid in (p["Hal"], wes):
        con.execute("INSERT INTO access_rule(account_id, person_id, show, branch) VALUES (?, ?, 1, 0)",
                    (who["Cora"]["id"], pid))
    events.save(con, None, tag="BIRT", person_id=p["Bart"], date_text="2015")  # cora_bart.jpg is from 2010
    con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-01-01')",
                (ph["hidden.jpg"], p["Bart"]))  # and a photo from 2011 an admin hid from the family
    con.execute("UPDATE image SET taken_at = '2011-05-01T10:00:00', taken_at_source = 'exif' WHERE id = ?",
                (ph["hidden.jpg"],))
    con.commit()
    whole = {i.key: i for i in family_check.check(con)}
    assert f"one_parent:{p['Jake']}" not in whole and f"one_parent:{p['Cal']}" in whole
    assert whole[f"photos:{p['Bart']}:before:2"].text.startswith("Bart: in 2 photos")

    cora = signed_in(cfg, con, who["Cora"])
    page = cora.get("/cleanup/family").text
    assert "Cal: only Al is entered" in page  # the whole tree has it too
    assert "Jake: only Tina" not in page and "Sam is the other parent" not in page
    assert "Bart: in a photo from 2010, before being born in 2015" in page and "2 photos" not in page
    listed = len(re.findall(r'<li id="issue-', page))
    assert f'<span class="num">{listed}</span>' in cora.get("/cleanup/counts/family").text
    family_check.mark_ok(con, f"photos:{p['Bart']}:before:2")  # by an admin, who sees both photos
    con.commit()
    assert "Bart: in a photo" not in cora.get("/cleanup/family").text
    # brothers with no parents, both of whom Tina sees: listed to her as to an admin
    assert "Hal and Hank" in signed_in(cfg, con, who["Tina"]).get("/cleanup/family").text

    family_page = cora.get("/family").text
    unplaced = family_page.split("Not placed yet")[1]
    assert f'/person/{wes}"' in unplaced and f'/person/{p["Hal"]}"' not in unplaced


def test_namesakes_are_not_one_person_twice(con):
    """A family history names cousins after one grandparent: two of a name born years apart, one dead before the other
    was born, or with different parents, are two people. A wife known by her first name alone is paired only with
    someone of her family's surname, and Anna Mary is not Anna Sofia; but two of one name with the same husband are
    still asked about."""
    pid = lambda name: con.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid  # noqa: E731
    born = lambda p, year, tag="BIRT": events.save(con, None, tag=tag, person_id=p, date_text=year)  # noqa: E731
    a1, a2, a3 = pid("Anna Maria Wittmeyer"), pid("Anna Maria Wittmeyer"), pid("Anna Maria Wittmeyer")
    born(a1, "1807")
    born(a2, "1826")
    simon, john = pid("Simon Wittmeyer"), pid("John Wittmeyer")
    born(simon, "1770")
    born(simon, "1806", "DEAT")
    family.link(con, a1, "father", simon)
    family.link(con, a3, "father", john)  # a3: no dates, but other parents than a1
    barbara, barbara_r, barbara_p = pid("Barbara"), pid("Barbara Ruppert"), pid("Barbara Powell")
    family.link(con, simon, "wife", barbara)
    family.link(con, john, "wife", barbara_r)
    mary, sofia = pid("Anna Mary Gossler"), pid("Anna Sofia Gossler")
    jacob = pid("Jacob Noffsinger")
    kohn, jacob2 = pid("Mary Elizabeth Kohn"), pid("Jacob Noffsinger")
    family.link(con, kohn, "husband", jacob)
    family.link(con, jacob2, "ex-wife", kohn)
    con.commit()
    twice = {tuple(sorted(i.people)) for i in family_check.check(con) if i.kind == "twice"}
    assert (a1, a2) not in twice and (a1, a3) not in twice  # born 19 years apart; other fathers
    assert (barbara, barbara_r) not in twice and (barbara, barbara_p) not in twice  # Simon's Barbara: a Wittmeyer
    assert (mary, sofia) not in twice
    # "after 1800" may be any year from then on, "before 1807" none after it
    late, early = pid("Anna Maria Wittmeyer"), pid("Anna Maria Wittmeyer")
    born(late, "after 1800")
    born(early, "before 1807", "DEAT")
    fits = {tuple(sorted(i.people)) for i in family_check.check(con) if i.kind == "twice"}
    assert (a2, late) in fits and (a1, late) in fits and (a2, early) not in fits
    assert tuple(sorted((jacob, jacob2))) in twice  # both Mary Elizabeth Kohn's husband: one man entered twice
    # given names no source gives are never compared: two "(unknown) Gossler" children, a wife whose married name is so
    u1, u2, wife = pid("(unknown) Gossler"), pid("(unknown) Gossler"), pid("(unknown) Snell")
    con.execute("INSERT INTO person_name(person_id, name, type) VALUES (?, '(unknown) Gossler', 'married')", (wife,))
    con.commit()
    twice = {tuple(sorted(i.people)) for i in family_check.check(con) if i.kind == "twice"}
    assert not any({u1, u2, wife} & set(pair) for pair in twice)
