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
    assert tuple(sorted((jacob, jacob2))) in twice  # both Mary Elizabeth Kohn's husband: one man entered twice
    # given names no source gives are never compared: two "(unknown) Gossler" children, a wife whose married name is so
    u1, u2, wife = pid("(unknown) Gossler"), pid("(unknown) Gossler"), pid("(unknown) Snell")
    con.execute("INSERT INTO person_name(person_id, name, type) VALUES (?, '(unknown) Gossler', 'married')", (wife,))
    con.commit()
    twice = {tuple(sorted(i.people)) for i in family_check.check(con) if i.kind == "twice"}
    assert not any({u1, u2, wife} & set(pair) for pair in twice)
