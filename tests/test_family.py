import random
import re
from collections import defaultdict

import pytest
from fastapi.testclient import TestClient

from lineagebox import catalog, db, family, family_check, gedcom, people, settings
from lineagebox.web import app as webapp
from tests.conftest import LAN


@pytest.fixture
def fam(con):
    """Daniel (me) and his brother Mike and sister Linda, their parents, partners, children and a friend."""
    ids = {name: people.person_id(con, name) for name in (
        "Grandpa", "Grandma", "Daniel", "Mike", "Linda", "Katherine", "Ana", "Leo", "Owen", "Lucas", "Diane", "Kyle",
        "Rosa", "Ava", "Emma", "Finn", "Nora", "Jake")}
    link = lambda who, word, other, **kw: family.link(con, ids[who], word, ids[other], **kw)
    link("Daniel", "father", "Grandpa")
    link("Daniel", "mother", "Grandma")
    link("Daniel", "brother", "Mike")  # Mike's parents come from Daniel's
    link("Grandma", "daughter", "Linda", with_parent=ids["Grandpa"])
    link("Daniel", "wife", "Katherine")
    link("Katherine", "sister", "Ana")
    link("Ana", "son", "Leo")
    link("Daniel", "son", "Owen", with_parent=ids["Katherine"])
    link("Katherine", "son", "Lucas", with_parent=ids["Daniel"])
    link("Mike", "ex-wife", "Diane")
    link("Mike", "son", "Kyle", with_parent=ids["Diane"])
    link("Mike", "wife", "Rosa")
    link("Rosa", "daughter", "Ava")
    link("Linda", "daughter", "Emma")
    link("Emma", "son", "Finn")
    link("Owen", "wife", "Nora")
    link("Owen", "friend", "Jake")
    settings.put(con, "me", ids["Daniel"])
    return ids


def test_what_everyone_is_to_me(con, fam):
    g = family.load(con)
    kin = {g.name(pid): k.label for pid, k in family.relations_to(g, fam["Daniel"]).items()}
    assert kin == {
        "Daniel": "you", "Grandpa": "father", "Grandma": "mother", "Mike": "brother", "Linda": "sister",
        "Katherine": "wife", "Ana": "sister-in-law", "Leo": "nephew", "Owen": "son", "Lucas": "son",
        "Diane": "former sister-in-law", "Kyle": "nephew", "Rosa": "sister-in-law", "Ava": "step-niece",
        "Emma": "niece", "Finn": "great-nephew", "Nora": "daughter-in-law"}  # Jake is a friend, not family
    # the same people from others' point of view: a child links to the right parents
    from_kyle = family.relations_to(g, fam["Kyle"])
    assert from_kyle[fam["Diane"]].label == "mother" and from_kyle[fam["Rosa"]].label == "stepmother"
    assert from_kyle[fam["Ava"]].label == "stepsister" and from_kyle[fam["Owen"]].label == "cousin"
    assert family.relations_to(g, fam["Rosa"])[fam["Kyle"]].label == "stepson"
    assert family.relations_to(g, fam["Diane"])[fam["Mike"]].label == "ex-husband"
    # whoever has no sex set gets the neutral word
    con.execute("UPDATE person SET sex = NULL WHERE id = ?", (fam["Emma"],))
    assert family.relations_to(family.load(con), fam["Daniel"])[fam["Emma"]].label == "niece or nephew"


def test_everyones_own_family_without_me(con, fam):
    """Each person's page works out their family from their own point of view, whoever is marked as "me"."""
    con.execute("DELETE FROM settings WHERE key = 'me'")
    g = family.load(con)
    theirs = lambda who: {group: {g.name(p): label for p, label in people}
                          for group, people in family.worked_out(g, fam[who])}
    assert theirs("Owen")["grandparents"] == {"Grandpa": "grandfather", "Grandma": "grandmother"}
    assert theirs("Owen")["aunts and uncles"] == {"Mike": "uncle", "Linda": "aunt", "Ana": "aunt",
                                                  "Rosa": "aunt"}  # uncle Mike's wife
    # a current partner's children from another relationship are step-family, both ways
    assert theirs("Mike")["step-family"] == {"Ava": "stepdaughter"}
    assert theirs("Ava")["step-family"] == {"Mike": "stepfather", "Kyle": "stepbrother"}
    assert theirs("Kyle")["step-family"] == {"Rosa": "stepmother", "Ava": "stepsister"}
    assert "step-family" not in theirs("Diane")  # Mike's former wife: Ava is not her stepdaughter
    assert theirs("Diane")["extended family"]["Ava"] == "ex-husband's wife's daughter"
    family.set_current(con, fam["Mike"], fam["Rosa"], False)  # divorced: no longer step-family
    g = family.load(con)
    assert "step-family" not in theirs("Kyle")


def test_a_page_shows_two_generations_each_way_and_the_rest_when_asked(con, cfg, fam):
    """The family worked out for someone is hundreds in a tree read from a family book: their page lists the
    grandparents and grandchildren (with the parents and children above, two generations each way), and the rest
    under a button that loads them, each kind under its own heading."""
    g = family.load(con)
    names = lambda groups: {group: [g.name(p) for p, _ in kin] for group, kin in groups}  # noqa: E731
    near, rest = family.direct_line(family.worked_out(g, fam["Finn"]))
    assert names(near) == {"grandparents": ["Linda"]}
    assert set(names(rest)["great-grandparents"]) == {"Grandpa", "Grandma"}
    near, rest = family.direct_line(family.worked_out(g, fam["Grandpa"]))
    assert set(names(near)["grandchildren"]) == {"Owen", "Lucas", "Kyle", "Emma"}
    assert names(rest)["great-grandchildren"] == ["Finn"] and "grandparents" not in names(near)
    client = TestClient(webapp.create_app(cfg), client=LAN)
    owen = client.get(f"/person/{fam['Owen']}").text
    assert "Also in the family" in owen and ">Grandpa</a>" in owen and "grandfather" in owen
    assert ">Mike</a>" not in owen  # his uncle: one of the rest
    assert "The rest of the family: " in owen and "aunts and uncles, cousins" in owen
    assert f'data-on-open="/person/{fam["Owen"]}/relatives"' in owen
    others = client.get(f"/person/{fam['Owen']}/relatives").text
    assert "<h4>Aunts and uncles <small>4</small></h4>" in others and ">Mike</a>" in others and "uncle" in others
    assert ">Grandpa</a>" not in others  # shown on the page already
    assert client.get("/person/99999/relatives").status_code == 404
    # someone with nobody worked out has neither
    jake = client.get(f"/person/{fam['Jake']}").text
    assert "Also in the family" not in jake and "The rest of the family" not in jake


def test_a_partner_is_a_partner_before_a_cousin(con):
    """A wife who is a second cousin too is his wife, on every page and in search, where the cousin's words find her
    as well. An ex-wife who is a cousin stays one, found by either."""
    p = _people(con, Old="male", A="male", B="female", A2="male", B2="male", Him="male", Her="female", Cy="male",
                Flo="female")
    for child, parent in (("A", "Old"), ("B", "Old"), ("A2", "A"), ("B2", "B"), ("Him", "A2"), ("Her", "B2"),
                          ("Cy", "A2"), ("Flo", "B2")):
        family.link(con, p[child], "parent", p[parent])
    family.link(con, p["Him"], "wife", p["Her"])
    family.link(con, p["Cy"], "ex-wife", p["Flo"])
    g = family.load(con)
    her, flo = family.relations_to(g, p["Him"])[p["Her"]], family.relations_to(g, p["Cy"])[p["Flo"]]
    assert (her.label, her.group) == ("wife", "partner") and {"wife", "secondcousin"} <= her.words
    assert (flo.label, flo.group) == ("second cousin", "cousins") and {"exwife", "secondcousin"} <= flo.words
    assert family.relations_to(g, p["Him"])[p["B2"]].label == "cousin once removed"


def test_a_tie_that_holds_comes_before_one_that_ended(con):
    """Two brothers married two sisters, and one couple divorced: his brother's wife is his sister-in-law still, not
    a former one, as he is her brother-in-law."""
    p = _people(con, Pa="male", Ma="female", Max="male", Bob="male", Fay="female", Liv="female", Gil="male")
    for child, parent in (("Max", "Pa"), ("Bob", "Pa"), ("Fay", "Ma"), ("Liv", "Ma"), ("Gil", "Ma")):
        family.link(con, p[child], "parent", p[parent])
    family.link(con, p["Max"], "ex-wife", p["Liv"])
    family.link(con, p["Bob"], "wife", p["Fay"])
    g = family.load(con)
    seen = {g.name(q): (k.label, k.group) for q, k in family.relations_to(g, p["Max"]).items()}
    assert seen["Fay"] == ("sister-in-law", "in-laws") and seen["Liv"] == ("ex-wife", "former family")
    assert seen["Gil"] == ("former brother-in-law", "former family")  # only through his ex-wife
    assert family.relations_to(g, p["Fay"])[p["Max"]].label == "brother-in-law"


def test_one_current_partner_and_no_loops(con, fam):
    with pytest.raises(family.Problem, match="current partner is Rosa"):
        family.link(con, fam["Mike"], "wife", fam["Diane"])
    family.set_current(con, fam["Mike"], fam["Rosa"], False)
    family.link(con, fam["Mike"], "wife", fam["Diane"])  # remarried
    g = family.load(con)
    assert family.relations_to(g, fam["Daniel"])[fam["Rosa"]].label == "former sister-in-law"
    with pytest.raises(family.Problem, match="ancestor"):
        family.link(con, fam["Kyle"], "son", fam["Grandpa"])
    with pytest.raises(family.Problem, match="two parents"):
        family.link(con, fam["Kyle"], "father", fam["Jake"])
    a, b, pa = (con.execute("INSERT INTO person(name) VALUES (?)", (n,)).lastrowid for n in ("Ann", "Bob", "Pa"))
    family.link(con, a, "father", pa)
    family.link(con, a, "brother", b)  # Bob, with no parents entered, has his sister's
    with pytest.raises(family.Problem, match="Pa is already Bob's ancestor"):
        family.link(con, pa, "father", b)


def test_a_brother_is_never_a_parent_too(con):
    """Siblings share their parents (Graph), so someone entered as both a brother and a father, either way round, or
    as a sibling of a grandparent's, would be their own ancestor: refused, and the tree stays without loops."""
    ann, bob, cy, gran = (con.execute("INSERT INTO person(name) VALUES (?)", (n,)).lastrowid
                          for n in ("Ann", "Bob", "Cy", "Gran"))
    family.link(con, ann, "brother", bob)
    with pytest.raises(family.Problem, match="Bob is entered as Ann's brother or sister"):
        family.link(con, ann, "father", bob)
    with pytest.raises(family.Problem, match="Bob is entered as Ann's brother or sister"):
        family.link(con, bob, "daughter", ann)
    family.link(con, cy, "father", bob)  # Bob is Cy's father: Cy can't be Ann's brother as well
    with pytest.raises(family.Problem, match="can't be brothers or sisters"):
        family.link(con, ann, "brother", cy)
    with pytest.raises(family.Problem, match="A brother or sister of Ann is already Cy's ancestor"):
        family.link(con, ann, "father", cy)  # Bob's son as his sister's father
    family.link(con, gran, "son", bob)  # Bob's mother is Ann's too: she can't be her daughter
    with pytest.raises(family.Problem, match="Gran is already Ann's ancestor"):
        family.link(con, ann, "daughter", gran)
    family.unlink(con, "sibling", ann, bob)
    family.link(con, ann, "father", bob)
    with pytest.raises(family.Problem, match="Bob is already Ann's ancestor"):
        family.link(con, ann, "brother", bob)
    g = family.load(con)
    assert all(p not in g.ancestors[p] or g.ancestors[p][p] == 0 for p in g.people)
    assert all(p not in g.effective_parents.get(p, ()) for p in g.people)


def _people(con, **sexes):
    """People by name with their sex ("male", "female" or None): name -> id."""
    ids = {n: con.execute("INSERT INTO person(name, sex) VALUES (?, ?)", (n, sex)).lastrowid for n, sex in sexes.items()}
    con.commit()
    return ids


def test_a_parent_entered_for_one_sibling_is_everyones(con, cfg):
    """Emma's brother Jake is entered, then his father Dan, then her mother Sue: all four are one family, whichever of
    the two each parent was entered for."""
    emma = _people(con, Emma="female")["Emma"]
    client = TestClient(webapp.create_app(cfg), client=LAN, headers={"X-Requested-With": "lineagebox"})
    named = lambda name: con.execute("SELECT id FROM person WHERE name = ?", (name,)).fetchone()[0]  # noqa: E731
    link = lambda pid, word, name: client.post(f"/api/people/{pid}/link", json={"word": word, "name": name})  # noqa: E731
    assert link(emma, "brother", "Jake").status_code == 200
    jake = named("Jake")
    assert link(jake, "father", "Dan").status_code == 200
    page = client.get(f"/person/{emma}").text
    assert re.search(r'<span class="name">Dan</span><span class="kin">through a sibling</span>', page)
    assert 'data-word="mother"' in page and 'data-word="father"' not in page  # the one still missing is asked for
    assert link(emma, "mother", "Sue").status_code == 200
    dan, sue = named("Dan"), named("Sue")
    g = family.load(con)
    assert g.effective_parents[emma] == g.effective_parents[jake] == {dan, sue}
    assert g.effective_children[dan] == g.effective_children[sue] == {emma, jake}
    labels = {g.name(p): k.label for p, k in family.relations_to(g, jake).items()}
    assert labels == {"Jake": "you", "Emma": "sister", "Dan": "father", "Sue": "mother"}
    (sister,) = family.links(g, jake)["siblings"]
    assert (sister["id"], sister["half"], sister["foster"]) == (emma, False, False)
    page = client.get(f"/person/{emma}").text
    assert '<span class="name">Jake</span><span class="kin">brother</span>' in page
    assert re.search(r'<span class="name">Dan</span><span class="kin">through a sibling</span>', page)
    # neither is a child with only one parent; and no loop gets in by the parent a sibling brought
    assert not [i for i in family_check.check(con) if i.kind == "one_parent"]
    with pytest.raises(family.Problem, match="ancestor"):
        family.link(con, emma, "son", dan)


def test_siblings_with_different_parents_are_half_siblings(con):
    """Brothers and sisters entered as such share the parents entered while those can be one couple. A third parent, or
    a second father, says they aren't all the same: each keeps their own, with only what follows (two with different
    fathers have the same mother), and they are half-brothers and half-sisters."""
    p = _people(con, Emma="female", Jake="male", Tom="male", Dan="male", Rob="male", Sue="female", Eve="female",
                Kid="male")
    family.link(con, p["Emma"], "brother", p["Jake"])
    family.link(con, p["Jake"], "son", p["Kid"])
    family.link(con, p["Jake"], "father", p["Dan"])
    family.link(con, p["Emma"], "father", p["Rob"])  # not Dan, whom she had through Jake
    g = family.load(con)
    real = lambda who: {q for q in g.effective_parents[p[who]] if q > 0}  # noqa: E731
    assert real("Emma") == {p["Rob"]} and real("Jake") == {p["Dan"]}
    labels = {g.name(q): k.label for q, k in family.relations_to(g, p["Emma"]).items()}
    assert labels["Jake"] == "half-brother" and labels["Kid"] == "nephew"
    assert family.relations_to(g, p["Jake"])[p["Emma"]].label == "half-sister"
    assert [(s["half"], s["foster"]) for s in family.links(g, p["Emma"])["siblings"]] == [(True, False)]
    # their mother is one: entered for Emma, she is Jake's too; Emma's brother Tom has her parents, and has only their
    # mother once he is entered as Jake's brother too
    family.link(con, p["Emma"], "mother", p["Sue"])
    family.link(con, p["Emma"], "brother", p["Tom"])
    g = family.load(con)
    assert real("Emma") == real("Tom") == {p["Rob"], p["Sue"]} and real("Jake") == {p["Dan"], p["Sue"]}
    assert min(q for ps in g.effective_parents.values() for q in ps) > 0  # no stand-in: Sue is the parent they share
    assert family.relations_to(g, p["Jake"])[p["Emma"]].label == "half-sister"
    assert family.relations_to(g, p["Tom"])[p["Emma"]].label == "sister"
    family.link(con, p["Jake"], "brother", p["Tom"])
    g = family.load(con)
    assert real("Tom") == {p["Sue"]}
    assert family.relations_to(g, p["Tom"])[p["Emma"]].label == "sister"  # only one parent known: not said to be half
    # two with both parents entered, none the same: still brother and sister, by half at most
    q = _people(con, Ann="female", Ben="male", Pa="male", Ma="female", Al="male", Bea="female")
    family.link(con, q["Ann"], "father", q["Pa"])
    family.link(con, q["Ann"], "mother", q["Ma"])
    family.link(con, q["Ben"], "father", q["Al"])
    family.link(con, q["Ben"], "mother", q["Bea"])
    family.link(con, q["Ann"], "brother", q["Ben"])
    g = family.load(con)
    assert {x for x in g.effective_parents[q["Ann"]] if x > 0} == {q["Pa"], q["Ma"]}
    assert family.relations_to(g, q["Ann"])[q["Ben"]].label == "half-brother"
    # a father and his daughter are no couple, whomever they were entered for
    r = _people(con, Una="female", Vic="male", Old="male", Young="female")
    family.link(con, r["Young"], "father", r["Old"])
    family.link(con, r["Una"], "brother", r["Vic"])
    family.link(con, r["Una"], "mother", r["Young"])
    family.link(con, r["Vic"], "father", r["Old"])
    g = family.load(con)
    assert r["Old"] not in g.effective_parents[r["Una"]] and r["Young"] not in g.effective_parents[r["Vic"]]


def test_a_half_brothers_father_takes_nobody_elses_parents(con):
    """Emma, Jake, Tom and Lia are entered as brothers and sisters, Dan and Sue as Emma's parents, so everyone's. Then
    Jake turns out to have another father, Rob: he has Sue still, and the others still have both."""
    p = _people(con, Emma="female", Jake="male", Tom="male", Lia="female", Dan="male", Sue="female", Rob="male")
    for who in ("Jake", "Tom", "Lia"):
        family.link(con, p["Emma"], "sibling", p[who])
    family.link(con, p["Emma"], "father", p["Dan"])
    family.link(con, p["Emma"], "mother", p["Sue"])
    parents = lambda: {who: {g.name(q) for q in g.effective_parents[p[who]]} for who in ("Emma", "Jake", "Tom", "Lia")}  # noqa: E731
    g = family.load(con)
    assert parents() == dict.fromkeys(("Emma", "Jake", "Tom", "Lia"), {"Dan", "Sue"})
    family.link(con, p["Jake"], "father", p["Rob"])
    g = family.load(con)
    assert parents() == {"Emma": {"Dan", "Sue"}, "Jake": {"Rob", "Sue"}, "Tom": {"Dan", "Sue"}, "Lia": {"Dan", "Sue"}}
    labels = {g.name(q): k.label for q, k in family.relations_to(g, p["Lia"]).items()}
    assert labels == {"Lia": "you", "Dan": "father", "Sue": "mother", "Emma": "sister", "Tom": "brother",
                      "Jake": "half-brother", "Rob": "half-brother's father"}
    # the same with the father known only: two mothers entered for two of them leave him everyone's
    q = _people(con, Una="female", Vic="male", Wes="male", Pa="male", Ma="female", Eve="female")
    for who in ("Vic", "Wes"):
        family.link(con, q["Una"], "brother", q[who])
    family.link(con, q["Una"], "father", q["Pa"])
    family.link(con, q["Vic"], "mother", q["Ma"])
    family.link(con, q["Wes"], "mother", q["Eve"])
    g = family.load(con)
    assert g.effective_parents[q["Vic"]] == {q["Pa"], q["Ma"]} and g.effective_parents[q["Wes"]] == {q["Pa"], q["Eve"]}
    assert g.effective_parents[q["Una"]] == {q["Pa"]}  # whose daughter she is of the two isn't said


def test_a_brothers_brother_may_be_no_kin(con, cfg):
    """Ben is the son of Dan and Sue; Al is Dan's from before, Cy Sue's. Each is entered as Ben's brother, and is his
    half-brother; Al and Cy are stepbrothers, with no made-up parent between them. So are two entered as brothers whose
    parents are known, and married to each other."""
    p = _people(con, Al="male", Ben="male", Cy="male", Dan="male", Kay="female", Sue="female", Rob="male", Ed="male")
    for child, father, mother in (("Al", "Dan", "Kay"), ("Ben", "Dan", "Sue"), ("Cy", "Rob", "Sue")):
        family.link(con, p[child], "father", p[father])
        family.link(con, p[child], "mother", p[mother])
    family.link(con, p["Dan"], "wife", p["Sue"])
    family.link(con, p["Ben"], "brother", p["Al"])
    family.link(con, p["Ben"], "brother", p["Cy"])
    said = lambda who: {g.name(q): k.label for q, k in family.relations_to(g, p[who]).items()  # noqa: E731
                        if g.name(q) in ("Al", "Ben", "Cy")}
    g = family.load(con)
    assert min(q for ps in g.effective_parents.values() for q in ps) > 0
    assert said("Al") == {"Al": "you", "Ben": "half-brother", "Cy": "stepbrother"}
    family.link(con, p["Al"], "brother", p["Cy"])
    g = family.load(con)
    assert min(q for ps in g.effective_parents.values() for q in ps) > 0
    assert said("Cy") == {"Cy": "you", "Ben": "half-brother", "Al": "stepbrother"}
    page = TestClient(webapp.create_app(cfg), client=LAN).get(f"/person/{p['Al']}").text
    assert '<span class="name">Cy</span><span class="kin">stepbrother</span>' in page
    assert '<span class="name">Ben</span><span class="kin">half-brother</span>' in page


def test_an_adopted_childs_family_gets_none_of_the_other_ones_parents(con):
    """Ada was born to Eve and Rob, and adopted by Ann. Entered beside Ann's own children, she brings them neither, nor
    is she their father's; and Cal, who has no parents entered, is his sister Bea's brother by birth, not Ada's."""
    p = _people(con, Ada="female", Bea="female", Cal="male", Ann="female", Dan="male", Eve="female", Rob="male")
    family.link(con, p["Ada"], "mother", p["Eve"])
    family.link(con, p["Ada"], "father", p["Rob"])
    family.link(con, p["Ada"], "adoptive mother", p["Ann"])
    for a, b in (("Bea", "Ada"), ("Bea", "Cal"), ("Cal", "Ada")):
        family.link(con, p[a], "sibling", p[b])
    family.link(con, p["Bea"], "father", p["Dan"])
    parents = lambda who: {(g.name(q), g.how(p[who], q)) for q in g.effective_parents[p[who]] if q > 0}  # noqa: E731
    g = family.load(con)
    assert parents("Bea") == parents("Cal") == {("Dan", "birth")}
    family.link(con, p["Bea"], "mother", p["Ann"])
    g = family.load(con)
    assert parents("Bea") == parents("Cal") == {("Dan", "birth"), ("Ann", "birth")}
    assert parents("Ada") == {("Eve", "birth"), ("Rob", "birth"), ("Ann", "adopted")}
    assert min(q for ps in g.effective_parents.values() for q in ps) > 0  # Ann is the parent they share
    assert family.relations_to(g, p["Cal"])[p["Ada"]].label == "sister"


def test_two_mothers_who_are_a_couple_are_everyones(con):
    """One had Ann, the other Ben, who are brother and sister: both are both's, as any couple is."""
    p = _people(con, Ann="female", Ben="male", Fay="female", Gwen="female")
    family.link(con, p["Fay"], "wife", p["Gwen"])
    family.link(con, p["Ann"], "brother", p["Ben"])
    family.link(con, p["Ann"], "mother", p["Fay"])
    family.link(con, p["Ben"], "mother", p["Gwen"])
    g = family.load(con)
    assert g.effective_parents[p["Ann"]] == g.effective_parents[p["Ben"]] == {p["Fay"], p["Gwen"]}
    assert family.relations_to(g, p["Ann"])[p["Ben"]].label == "brother"


@pytest.mark.parametrize("how, mother, daughter", [("foster", "foster mother", "foster daughter"),
                                                   ("adopted", "adoptive mother", "adopted daughter")])
def test_a_foster_childs_sister_is_not_the_foster_mothers(con, cfg, how, mother, daughter):
    """Amy lives with Fran; her own sister Beth doesn't. Beth is no daughter of Fran's, and the two are sisters, not
    foster sisters. The mother by birth, once entered, is both's."""
    p = _people(con, Fran="female", Amy="female", Beth="female", Eve="female", Dot="female")
    family.add_parent(con, child=p["Amy"], parent=p["Fran"], pedi=how)
    family.add_sibling(con, p["Amy"], p["Beth"])
    con.commit()
    g = family.load(con)
    labels = lambda who: {g.name(q): k.label for q, k in family.relations_to(g, p[who]).items() if q > 0}  # noqa: E731
    assert labels("Amy") == {"Amy": "you", "Fran": mother, "Beth": "sister"}
    assert labels("Fran") == {"Fran": "you", "Amy": daughter, "Beth": f"{daughter}'s sister"}
    assert labels("Beth") == {"Beth": "you", "Amy": "sister", "Fran": f"sister's {mother}"}
    assert [c["id"] for c in family.links(g, p["Fran"])["children"]] == [p["Amy"]]
    assert [(s["id"], s["foster"]) for s in family.links(g, p["Amy"])["siblings"]] == [(p["Beth"], False)]
    # Fran's own line has Amy alone, with no made-up partner of hers; the export gives her Amy alone too
    (union,) = family.tree(g, p["Fran"])["unions"]
    assert (union["partner"], [c["id"] for c in union["children"]]) == (None, [p["Amy"]])
    text = gedcom.export(con, cfg)[0].decode()
    fams = [r for r in text.split("\r\n0 ") if " FAM\r\n" in r]
    frans = next(f for f in fams if f"@I{p['Fran']}@" in f)
    assert f"@I{p['Amy']}@" in frans and f"@I{p['Beth']}@" not in frans
    # Fran's own daughter Dot, entered as Amy's sister, is that through Fran, and brings Amy no father
    family.link(con, p["Dot"], "mother", p["Fran"])
    pa = _people(con, Pa="male")["Pa"]
    family.link(con, p["Dot"], "father", pa)
    family.link(con, p["Amy"], "sister", p["Dot"])
    family.link(con, p["Amy"], "mother", p["Eve"])
    g = family.load(con)
    assert {q: g.how(p["Amy"], q) for q in g.effective_parents[p["Amy"]]} == {p["Fran"]: how, p["Eve"]: "birth"}
    assert g.effective_parents[p["Beth"]] == {p["Eve"]} and g.effective_parents[p["Dot"]] == {p["Fran"], pa}
    # said to be born to Fran instead: Fran is then a birth parent like any other
    family.unlink(con, "parent", p["Amy"], p["Eve"])
    family.unlink(con, "sibling", p["Amy"], p["Dot"])
    family.set_pedi(con, p["Amy"], p["Fran"], "birth")
    assert family.load(con).effective_parents[p["Beth"]] == {p["Fran"]}


def test_a_link_changed_to_by_birth_makes_no_loop(con):
    """Amy's foster mother Fran is no mother of her sister Beth's, so Beth's daughter Cass can be Fran's mother; not
    once Fran is said to be Amy's mother by birth, and so Beth's."""
    p = _people(con, Fran="female", Amy="female", Beth="female", Cass="female")
    family.add_parent(con, child=p["Amy"], parent=p["Fran"], pedi="foster")
    family.link(con, p["Amy"], "sister", p["Beth"])
    family.link(con, p["Beth"], "daughter", p["Cass"])
    family.link(con, p["Fran"], "mother", p["Cass"])
    with pytest.raises(family.Problem, match="A brother or sister of Amy is already Fran's ancestor"):
        family.set_pedi(con, p["Amy"], p["Fran"], "birth")


def test_the_checks_go_up_the_same_parents_as_the_tree(con):
    """The checks before a link is written ask the catalog for someone's parents (_parents_of); the tree works them out
    for everyone at once (Graph). In a hundred made-up families they agree, and nobody has three parents by birth."""
    rnd = random.Random(7)
    ids = [con.execute("INSERT INTO person(name, sex) VALUES (?, ?)", (f"P{n}", rnd.choice(("male", "female", None))))
           .lastrowid for n in range(12)]
    for _ in range(100):
        con.execute("DELETE FROM parent")
        con.execute("DELETE FROM sibling")
        for _ in range(rnd.randint(3, 14)):
            a, b = rnd.sample(ids, 2)
            try:
                if rnd.random() < 0.5:
                    family.add_sibling(con, a, b)
                else:
                    family.add_parent(con, child=max(a, b), parent=min(a, b),
                                      pedi=rnd.choice(("birth", "birth", "birth", "adopted", "foster")))
            except family.Problem:
                pass
        g = family.load(con)
        for p in ids:
            assert {q for q in g.effective_parents[p] if q > 0} == family._parents_of(con, p)
            assert len(g.birth_parents(p)) <= 2
            assert all(s in family.relations_to(g, p) for s in g.siblings.get(p, ()))
            assert not any(p in g.ancestors.get(q, {}) for q in g.effective_parents[p])  # no loops


def test_a_member_is_not_shown_a_parent_who_isnt(con):
    """Emma's father Rob is outside a member's part of the family. Her brother Jake's father Dan isn't hers instead,
    though on what the member sees he could be. They stay brother and sister, whichever of their parents show."""
    p = _people(con, Emma="female", Jake="male", Sue="female", Dan="male", Rob="male")
    family.link(con, p["Emma"], "brother", p["Jake"])
    family.link(con, p["Emma"], "mother", p["Sue"])
    family.link(con, p["Emma"], "father", p["Rob"])
    family.link(con, p["Jake"], "father", p["Dan"])
    con.execute("CREATE TEMP VIEW person AS SELECT * FROM main.person WHERE name != 'Rob'")  # as access.scope does
    con.execute("""CREATE TEMP VIEW parent AS SELECT * FROM main.parent WHERE child_id IN (SELECT id FROM temp.person)
                   AND parent_id IN (SELECT id FROM temp.person)""")
    g = family.load(con)
    assert p["Rob"] not in g.people
    assert g.effective_parents[p["Emma"]] == {p["Sue"]} and g.effective_parents[p["Jake"]] == {p["Dan"], p["Sue"]}
    con.execute("DELETE FROM main.parent WHERE parent_id = ?", (p["Sue"],))  # now each has only a father
    g = family.load(con)
    assert {q for q in g.effective_parents[p["Emma"]] if q > 0} == set()
    assert {q for q in g.effective_parents[p["Jake"]] if q > 0} == {p["Dan"]}
    assert family.relations_to(g, p["Jake"])[p["Emma"]].label == "sister"


def test_a_member_is_not_told_an_adopted_sister_is_a_stepsister(con):
    """Ada and Bea are sisters by their father, who adopted Ada. A member who doesn't see him sees two sisters."""
    p = _people(con, Ada="female", Bea="female", Dan="male")
    family.link(con, p["Ada"], "adoptive father", p["Dan"])
    family.link(con, p["Bea"], "father", p["Dan"])
    family.link(con, p["Ada"], "sister", p["Bea"])
    con.execute("CREATE TEMP VIEW person AS SELECT * FROM main.person WHERE name != 'Dan'")  # as access.scope does
    con.execute("""CREATE TEMP VIEW parent AS SELECT * FROM main.parent WHERE child_id IN (SELECT id FROM temp.person)
                   AND parent_id IN (SELECT id FROM temp.person)""")
    g = family.load(con)
    (bea,) = family.links(g, p["Ada"])["siblings"]
    assert (bea["id"], bea["step"], bea["half"], bea["foster"]) == (p["Bea"], False, False, False)
    assert family.relations_to(g, p["Ada"])[p["Bea"]].label == "sister"


def test_a_couple_who_never_married(con, cfg, fam):
    """A boyfriend or a girlfriend is a couple in the tree like any other, so their children and photos are the
    family's; but nobody married in, so there are no in-laws and no step-family."""
    linda = fam["Linda"]
    pete, pam, sean = (people.person_id(con, n) for n in ("Pete", "Pam", "Sean"))
    family.link(con, linda, "boyfriend", pete)
    family.link(con, pete, "mother", pam)
    family.link(con, pete, "son", sean)
    g = family.load(con)
    assert g.sex(pete) == "male" and g.partners[linda][pete] == (True, "dating")  # the word says which
    (couple,) = family.links(g, linda)["partners"]
    assert (couple["id"], couple["bond"], couple["word"], couple["current"]) == (pete, "dating", "boyfriend", True)
    hers = {g.name(p): k.label for p, k in family.relations_to(g, linda).items()}
    assert hers["Pete"] == "boyfriend"
    assert (hers["Pam"], hers["Sean"]) == ("boyfriend's mother", "boyfriend's son")  # no mother-in-law, no stepson
    assert family.relations_to(g, fam["Daniel"])[pete].label == "sister's boyfriend"  # and no brother-in-law
    assert family.relations_to(g, pete)[fam["Emma"]].label == "girlfriend's daughter"
    # a child of theirs belongs to them both, and is family on both sides
    tim = people.person_id(con, "Tim")
    family.link(con, linda, "son", tim, with_parent=pete)
    g = family.load(con)
    assert {g.name(p) for p in g.effective_parents[tim]} == {"Linda", "Pete"}
    assert family.relations_to(g, fam["Daniel"])[tim].label == "nephew"
    assert family.relations_to(g, pam)[tim].label == "grandson"
    # the word finds them in search, and the person's page says it
    settings.put(con, "me", linda)
    assert {g.name(i) for i in family.word_index(con)["boyfriend"]} == {"Pete"}
    known = set(family.word_index(con))
    assert family.search_terms("my girlfriends 2024", known) == [("girlfriend", "girlfriends"), ("2024", "2024")]
    page = TestClient(webapp.create_app(cfg), client=LAN).get(f"/person/{linda}").text
    assert re.search(r'<span class="name">Pete</span><span class="kin">boyfriend</span>', page)
    assert '<option value="girlfriend">' in page and '<option value="ex-girlfriend">' in page


def test_a_couple_who_never_married_can_be_former(con, fam):
    linda = fam["Linda"]
    pete, rob = (people.person_id(con, n) for n in ("Pete", "Rob"))
    family.link(con, linda, "boyfriend", pete)
    with pytest.raises(family.Problem, match="current partner is Pete"):
        family.link(con, linda, "boyfriend", rob)  # one current partner at a time, married or not
    family.set_current(con, linda, pete, False)
    family.link(con, linda, "ex boyfriend", rob)  # typed by hand, without the hyphen the page offers
    g = family.load(con)
    assert {g.name(q): (cur, bond) for q, (cur, bond) in g.partners[linda].items()} == {
        "Pete": (False, "dating"), "Rob": (False, "dating")}
    kin = family.relations_to(g, linda)
    assert kin[pete].label == "ex-boyfriend" and kin[pete].group == "former family"
    assert kin[rob].label == "ex-boyfriend"
    assert [q["word"] for q in family.links(g, linda)["partners"]] == ["boyfriend", "boyfriend"]  # ", former" is shown
    # someone the family entered as a girlfriend before there was an option for it (migration 038)
    dating = db._module(db.MIGRATIONS_DIR / "038_dating.py")
    sue, ann = (people.person_id(con, n) for n in ("Sue", "Ann"))
    con.execute("INSERT INTO relation(person_id, of_id, kind) VALUES (?, ?, 'girlfriend')", (sue, fam["Jake"]))
    con.execute("INSERT INTO relation(person_id, of_id, kind) VALUES (?, ?, 'Ex-Girlfriend')", (ann, fam["Jake"]))
    con.execute("INSERT INTO relation(person_id, of_id, kind) VALUES (?, ?, 'girlfriend')",
                (people.person_id(con, "Zoe"), fam["Daniel"]))  # Daniel has a wife: left to be sorted out by hand
    dating.couples_from_labels(con)
    g = family.load(con)
    assert g.partners[fam["Jake"]] == {sue: (True, "dating"), ann: (False, "dating")}
    assert g.sex(sue) == "female" and not g.partners.get(fam["Daniel"], {}).get(people.person_id(con, "Zoe"))
    assert [r[0] for r in con.execute("SELECT kind FROM relation WHERE of_id = ?", (fam["Jake"],))] == []
    assert con.execute("SELECT count(*) FROM relation WHERE kind = 'girlfriend'").fetchone()[0] == 1


def test_merging_never_makes_someone_their_own_ancestor(con):
    ids = {n: con.execute("INSERT INTO person(name) VALUES (?)", (n,)).lastrowid
           for n in ("John Smith", "John Smith Jr", "John Smith III")}
    family.link(con, ids["John Smith Jr"], "father", ids["John Smith"])
    family.link(con, ids["John Smith III"], "father", ids["John Smith Jr"])
    third = ids["John Smith III"]
    assert people.rename(con, third, "John Smith") == third  # his grandfather's name: someone else, kept apart
    con.commit()
    assert catalog.person(con, third)["name"] == "John Smith" and catalog.person(con, ids["John Smith"])
    with pytest.raises(people.Problem, match="can't be one person"):
        people.merge(con, third, ids["John Smith"])
    con.rollback()
    assert catalog.person(con, third) is not None  # nothing of the merge was kept
    con.execute("INSERT INTO parent(child_id, parent_id) VALUES (?, ?)", (ids["John Smith"], third))  # an old loop
    con.commit()
    loops = [i for i in family_check.check(con) if i.kind == "loop"]
    assert len(loops) == 1 and set(loops[0].people) == set(ids.values())
    con.rollback()
    # nor a brother or sister, who has their parents: Ann's brother Ben has a grandson Cal, another Ann's father
    p = _people(con, Ann="female", Ben="male", Dot="female", Cal="male", Annie="female")
    for who, word, other in (("Ann", "brother", "Ben"), ("Ben", "daughter", "Dot"), ("Dot", "son", "Cal"),
                             ("Annie", "father", "Cal")):
        family.link(con, p[who], word, p[other])
    with pytest.raises(people.Problem, match="a brother or sister of one is an ancestor"):
        people.merge(con, p["Annie"], p["Ann"])


def test_search_words(con, fam):
    index = family.word_index(con)
    name = lambda ids: {family.load(con).name(i) for i in ids}
    assert name(index["nephew"]) == {"Kyle", "Leo"}
    assert name(index["brother"]) == {"Mike"}
    assert name(index["inlaw"]) == {"Ana", "Rosa", "Nora"}
    assert name(index["former"]) == {"Diane"} and name(index["friend"]) == {"Jake"}
    known = set(index)
    assert family.search_terms("my brothers-in-law 2024", known) == [("brotherinlaw", "brothers in law"),
                                                                     ("2024", "2024")]
    assert family.search_terms("great view", known) == [("great", "great"), ("view", "view")]
    assert family.search_terms("Owen's friends", known) == [("owen", "owen"), ("friend", "friends")]
    assert [k for k, _ in family.search_terms("ex-wife former family the in-laws", known)] == ["exwife", "former",
                                                                                              "inlaw"]


def test_tree_groups_children_by_their_parents(con, fam):
    g = family.load(con)
    assert family.tree_root(g, fam["Kyle"]) == fam["Grandpa"]
    t = family.tree(g, fam["Grandpa"])
    (union,) = t["unions"]
    assert union["partner"] == fam["Grandma"]
    mike = next(c for c in union["children"] if c["id"] == fam["Mike"])
    assert [(u["partner"], u["current"], [c["id"] for c in u["children"]], [c["id"] for c in u["step"]])
            for u in mike["unions"]] == [(fam["Rosa"], True, [], [fam["Ava"]]),  # Rosa's daughter, Mike's step
                                         (fam["Diane"], False, [fam["Kyle"]], [])]
    assert family.tops(g)[0] == (fam["Grandpa"], 8)  # 3 children, 4 grandchildren, a great-grandchild
    # siblings entered without their parents still share a tree, under stand-in parents
    assert family.tree_root(g, fam["Leo"]) < 0
    assert {c["id"] for c in family.tree(g, family.tree_root(g, fam["Ana"]))["unions"][0]["children"]} == {
        fam["Katherine"], fam["Ana"]}


def test_the_whole_line_goes_down_to_its_last_generation(con, cfg):
    line = list(_people(con, **{f"Gen {n}": None for n in range(1, 15)}).values())
    for parent, child in zip(line, line[1:]):
        family.link(con, child, "parent", parent)
    page = TestClient(webapp.create_app(cfg), client=LAN).get(f"/family/tree?person={line[-1]}").text
    assert all(f'data-id="{pid}"' in page for pid in line)


def test_a_girlfriends_child_is_no_stepchild_on_the_tree(con):
    p = _people(con, Dan="male", Gina="female", Kid=None)
    family.link(con, p["Dan"], "girlfriend", p["Gina"])
    family.link(con, p["Kid"], "mother", p["Gina"])
    (union,) = family.tree(family.load(con), p["Dan"])["unions"]
    assert (union["partner"], union["step"]) == (p["Gina"], [])
    family.link(con, p["Dan"], "wife", p["Gina"])
    (union,) = family.tree(family.load(con), p["Dan"])["unions"]
    assert [k["id"] for k in union["step"]] == [p["Kid"]]


def test_everyone_connected_on_one_chart(con, fam):
    """The classic tree can show everyone linked by parents, children and partners at once, each person once: a row a
    generation, partners side by side, children a row under their parents, no card over another, a line between
    partners (dashed for a former one) and down from them to each child."""
    g = family.load(con)
    c = family.chart(g, fam["Daniel"])
    at = {n["id"]: (n["x"], n["y"]) for n in c["nodes"]}
    # all but the friend: the married-in wife's sister and her son too, through their parents (not entered)
    assert {g.name(p) for p in at if p > 0} == set(fam) - {"Jake"} and c["people"] == len(fam) - 1
    assert sum(1 for p in at if p < 0) == 1
    row = lambda name: at[fam[name]][1]
    assert row("Daniel") == row("Katherine") == row("Ana") == row("Mike") == row("Diane") == row("Rosa")
    assert row("Grandpa") == row("Grandma") == row("Daniel") - family.ROW
    assert row("Owen") == row("Nora") == row("Leo") == row("Daniel") + family.ROW == row("Finn") - family.ROW
    beside = family.CARD_W + family.PARTNER_GAP
    assert abs(at[fam["Daniel"]][0] - at[fam["Katherine"]][0]) == beside
    assert abs(at[fam["Mike"]][0] - at[fam["Diane"]][0]) == beside == abs(at[fam["Mike"]][0] - at[fam["Rosa"]][0])
    for a, (ax, ay) in at.items():
        for b, (bx, by) in at.items():
            assert a == b or ay != by or abs(ax - bx) >= family.CARD_W + family.PARTNER_GAP, (g.name(a), g.name(b))
    lines = c["lines"]
    couple = lambda a, b, dashed: {"x": min(at[fam[a]][0], at[fam[b]][0]) + family.CARD_W,
                                   "y": at[fam[a]][1] + family.COUPLE_Y, "w": family.PARTNER_GAP, "h": 0,
                                   "dashed": dashed, "faint": False}  # Mike is Daniel's blood
    assert couple("Mike", "Diane", True) in lines and couple("Mike", "Rosa", False) in lines
    for p, (x, y) in at.items():  # a line comes down to every child, to the middle of the top of its card
        if any(q in at for q in g.effective_parents.get(p, ())):
            assert any(l["w"] == 0 and l["x"] == round(x + family.CARD_W / 2) and l["y"] + l["h"] == y for l in lines)
    # from anyone in it, the same chart; one for the whole family, the friend apart (no family of his own)
    assert {n["id"] for n in family.chart(g, fam["Finn"])["nodes"]} == set(at)
    assert [n for _, _, n in family.charts(g)] == [len(fam) - 1]
    # bold: Daniel's own blood; those who married in, and the in-laws' side, plain
    direct = {g.name(n["id"]) for n in c["nodes"] if n["direct"] and n["id"] > 0}
    assert {"Grandpa", "Daniel", "Linda", "Emma", "Finn", "Kyle", "Owen"} <= direct
    assert not direct & {"Katherine", "Ana", "Leo", "Diane", "Rosa", "Nora"}
    # the lines of a family his blood isn't in (Katherine's sister Ana and her son) are drawn lighter
    leo = at[fam["Leo"]]
    assert any(l["faint"] and l["w"] == 0 and l["x"] == round(leo[0] + family.CARD_W / 2) and l["y"] + l["h"] == leo[1]
               for l in lines)


def test_a_parent_stands_above_their_child_wherever_the_chart_starts(con):
    """Two brothers married an aunt and her niece: the niece's row is below her mother's, whoever the chart is from,
    and her husband goes down with her."""
    p = _people(con, Pa="male", Tom="male", Tim="male", Gran="female", Aunt="female", Sis="female", Niece="female",
                Kid="male", Bea="female")
    for child, parent in (("Tom", "Pa"), ("Tim", "Pa"), ("Aunt", "Gran"), ("Sis", "Gran"), ("Niece", "Sis"),
                          ("Kid", "Niece"), ("Kid", "Tim")):
        family.link(con, p[child], "parent", p[parent])
    family.link(con, p["Tom"], "wife", p["Aunt"])
    family.link(con, p["Tim"], "wife", p["Niece"])
    g = family.load(con)
    for start in g.people:
        row = {n["id"]: n["y"] for n in family.chart(g, start)["nodes"]}
        assert all(row[q] < row[c] for c in row for q in g.effective_parents.get(c, ())), g.name(start)
        if start == p["Tom"]:
            assert row[p["Tom"]] == row[p["Aunt"]] and row[p["Tim"]] == row[p["Niece"]] == row[p["Tom"]] + family.ROW
    # Kid's former wife married his grandfather: she can't stand beside both, but every parent is still above
    family.link(con, p["Kid"], "ex-wife", p["Bea"])
    family.link(con, p["Pa"], "wife", p["Bea"])
    g = family.load(con)
    for start in g.people:
        row = {n["id"]: n["y"] for n in family.chart(g, start)["nodes"]}
        assert all(row[q] < row[c] for c in row for q in g.effective_parents.get(c, ())), g.name(start)


def test_the_chart_looks_at_each_family_a_few_times(monkeypatch):
    """Counted, rather than timed: a few passes over all the families, not one for each couple in every pass that
    places them, which took seconds for a tree of 2,000 people."""
    looked = 0

    class Counting(defaultdict):
        def items(self):
            nonlocal looked
            for kv in super().items():
                looked += 1
                yield kv

    who, parents, children, partners = {}, defaultdict(set), defaultdict(set), defaultdict(dict)

    def couple(a=None):
        pair = [a] if a else []
        while len(pair) < 2:
            pair.append(len(who) + 1)
            who[pair[-1]] = {"id": pair[-1], "name": f"P{pair[-1]}", "sex": None, "deceased": 0, "birth_date": None}
        a, b = pair
        partners[a][b] = partners[b][a] = (True, "married")
        return a, b

    row = [couple()]
    for _ in range(5):  # 63 couples, 31 of them with two children
        kids = []
        for a, b in row:
            for k in (couple(), couple()):
                parents[k[0]] |= {a, b}
                children[a].add(k[0])
                children[b].add(k[0])
                kids.append(k)
        row = kids
    g = family.Graph(who, dict(parents), dict(children), {}, dict(partners), [])
    monkeypatch.setattr(family, "defaultdict", Counting)
    assert family.chart(g, 1)["people"] == len(who) == 126
    assert looked < 100 * 31


def test_the_everyone_connected_page(con, cfg, fam):
    client = TestClient(webapp.create_app(cfg), client=LAN)
    one = client.get(f"/family/tree?person={fam['Owen']}").text
    assert '<a href="/family/tree?root=' in one and 'aria-current="page" title="Everyone descended' in one
    page = client.get(f"/family/tree?person={fam['Owen']}&everyone=1").text
    assert 'class="tree-sheet all"' in page and 'aria-current="page" title="Every family' in page
    root = re.search(r'data-root="(-?\d+)"', page)[1]
    for name, pid in fam.items():  # a card for each, its click gliding onto them in this chart
        assert (f'href="/family/tree?root={root}&amp;person={pid}&amp;everyone=1" data-id="{pid}" '
                f'data-line="{root}"' in page) == (name != "Jake"), name
    assert f'data-person="{fam["Owen"]}" data-mode="everyone"' in page and "17 people" in page
    assert '<input type="hidden" name="everyone" value="1">' in page and "· 17 people</option>" in page


def test_bloodline(con, cfg, fam):
    """One person's blood relatives: their ancestors and everyone descended from those, with their partners, but not
    the partners' own parents and families."""
    ned = people.person_id(con, "Ned")
    family.link(con, fam["Nora"], "father", ned)
    con.commit()
    g = family.load(con)
    names = lambda ids: {g.name(p) for p in ids if p > 0}
    married_in = {"Katherine", "Diane", "Rosa", "Nora"}  # wives and an ex-wife, with or without children
    assert names(family.bloodline(g, fam["Daniel"])) == {
        "Grandpa", "Grandma", "Daniel", "Mike", "Linda", "Owen", "Lucas", "Kyle", "Emma", "Finn"} | married_in
    # not Rosa's daughter, Nora's father or Katherine's sister: their blood, not Daniel's. From his son's, his
    # mother's side is blood too
    assert names(family.bloodline(g, fam["Owen"])) == {
        "Owen", "Lucas", "Daniel", "Katherine", "Grandpa", "Grandma", "Mike", "Linda", "Kyle", "Emma", "Finn", "Ana",
        "Leo"} | married_in
    # a stepfather is there as the mother's husband, but not his family: Ava is Rosa's daughter, Mike Rosa's husband
    assert names(family.bloodline(g, fam["Ava"])) == {"Ava", "Rosa", "Mike"}

    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get(f"/family/tree?person={fam['Daniel']}&bloodline=1").text
    assert "<h1>Bloodline of Daniel</h1>" in page and f'data-root="{fam["Daniel"]}"' in page
    assert 'data-mode="bloodline"' in page and f'data-id="{ned}"' not in page and f'data-id="{fam["Ava"]}"' not in page
    for name in ("Katherine", "Owen", "Emma"):  # a click shows their own bloodline
        pid = fam[name]
        assert (f'href="/family/tree?root={pid}&amp;person={pid}&amp;bloodline=1" data-id="{pid}" '
                f'data-line="{pid}"') in page
    assert f'data-id="{ned}"' in client.get(f"/family/tree?person={fam['Daniel']}&everyone=1").text
    owen = client.get(f"/family/tree?root={fam['Owen']}&person={fam['Owen']}&bloodline=1").text
    assert "<h1>Bloodline of Owen</h1>" in owen


def test_family_pages_and_api(con, cfg, fam):
    client = TestClient(webapp.create_app(cfg), client=LAN)
    app = {"X-Requested-With": "lineagebox"}
    page = client.get("/family").text
    assert "Relationships as seen from" in page and "former sister-in-law" in page
    assert "Owen&#39;s friend" in page  # Jake
    tree = client.get("/family/tree").text  # the whole line down from one ancestor: a page of its own
    assert 'class="tree"' in tree and "Grandpa &amp; Grandma" in tree
    person = client.get(f"/person/{fam['Kyle']}").text
    assert "your nephew" in person
    assert re.search(rf'class="fcard[^"]*" href="/person/{fam["Diane"]}">.*?<span class="name">Diane</span>', person)
    for pid in fam.values():  # every kind of link renders
        assert client.get(f"/person/{pid}").status_code == 200
    # a child is added with no other parent unless one is picked, even for someone with partners
    mike = client.get(f"/person/{fam['Mike']}").text
    assert re.search(r'<select name="with_parent"[^>]*>\s*<option value="" selected>', mike)
    assert "Friend of" in client.get(f"/person/{fam['Jake']}").text
    # several pets: one entry, on the person's page and on the Family page
    for pet in ("Rex", "Biscuit", "Pepper"):
        family.link(con, fam["Daniel"], "pet", people.person_id(con, pet))
    daniel = client.get(f"/person/{fam['Daniel']}").text
    row = '<span class="kin-row-label">Pets</span>'
    assert daniel.count(row) == 1 and '<span class="kin-row-label">Pet</span>' not in daniel
    pets = daniel.split(row)[1].split('class="kin-row-label"')[0].split("family-more")[0].split('id="add-relative"')[0]
    assert re.findall(r'<span class="name">([^<]+)</span>', pets) == ["Biscuit", "Pepper", "Rex"]
    assert "Daniel&#39;s pets" in client.get("/family").text
    # worked-out words are not taken as other relationships
    for word in ("grandmother", "step-brother", "sister-in-law", "cousin"):
        bad = client.post(f"/api/people/{fam['Daniel']}/link", json={"word": word, "name": "Jake"}, headers=app)
        assert bad.status_code == 400 and "worked out" in bad.json()["detail"]
    owen = client.get(f"/person/{fam['Owen']}").text
    assert "Also in the family" in owen and "grandfather" in owen
    assert 'class="step-tag">step</span>' in tree  # Ava, under Mike and Rosa
    assert 'class="fcard step' not in tree and 'class="fcard direct stepkid"' in tree  # .step is the viewer's arrows
    # the family line has bold frames; partners married in do not
    assert re.search(rf'class="fcard direct" href="[^"]*" data-id="{fam["Mike"]}"', tree)
    assert re.search(rf'class="fcard" href="[^"]*" data-id="{fam["Rosa"]}"', tree)
    assert re.search(r'/static/app\.js\?v=[0-9a-f]{10}"', page)  # a new script is fetched after each update
    # Mike has had two wives: each is a branch with her own children under her
    branches = {seg.split('data-id="')[1].split('"')[0]: seg for seg in tree.split('<li class="union')[1:]}
    assert f'data-id="{fam["Kyle"]}"' in branches[str(fam["Diane"])] and "former partner" in branches[str(fam["Diane"])]
    assert f'data-id="{fam["Ava"]}"' in branches[str(fam["Rosa"])]
    assert f'data-id="{fam["Kyle"]}"' not in branches[str(fam["Rosa"])]
    stand_in = family.tree_root(family.load(con), fam["Ana"])
    assert "Parents of Ana and Katherine" in client.get(f"/family/tree?root={stand_in}").text

    # adding someone new: they join the catalog and the family
    r = client.post(f"/api/people/{fam['Kyle']}/link", json={"word": "daughter", "name": "Zoe", "with_parent": ""},
                    headers=app)
    assert r.status_code == 200
    zoe = con.execute("SELECT id, sex FROM person WHERE name = 'Zoe'").fetchone()
    assert zoe["sex"] == "female" and family.load(con).parents[zoe["id"]] == {fam["Kyle"]}
    assert "great-niece" in client.get(f"/person/{zoe['id']}").text
    bad = client.post(f"/api/people/{fam['Mike']}/link", json={"word": "wife", "name": "Diane"}, headers=app)
    assert bad.status_code == 400 and "current partner is Rosa" in bad.json()["detail"]
    client.post("/api/family/unlink", json={"kind": "parent", "a": zoe["id"], "b": fam["Kyle"]}, headers=app)
    assert zoe["id"] not in family.load(con).parents
    client.post("/api/family/me", json={"person_id": fam["Kyle"]}, headers=app)
    assert "your father" in client.get(f"/person/{fam['Mike']}").text


def test_everyday_and_misspelled_family_words_make_the_family_link(con, cfg, fam):
    """"mom" links a mother; "daugther" is asked about before it is kept as a label like coworker, which the family
    tree wouldn't know of; and a word worked out says which way round to enter them instead."""
    client, app = TestClient(webapp.create_app(cfg), client=LAN), {"X-Requested-With": "lineagebox"}
    link = lambda who, word, name, **more: client.post(f"/api/people/{fam[who]}/link",  # noqa: E731
                                                       json={"word": word, "name": name, **more}, headers=app)
    named = lambda name: con.execute("SELECT id FROM person WHERE name = ?", (name,)).fetchone()  # noqa: E731
    labels = "SELECT kind FROM relation WHERE of_id = ?"
    for who, word, kin in (("Nora", "Mom", "Greta"), ("Nora", "birth dad", "Hal"), ("Daniel", "kid", "Lou")):
        assert link(who, word, kin).json() == {}
        child, parent = (named(kin)[0], fam[who]) if word == "kid" else (fam[who], named(kin)[0])
        assert parent in family.load(con).parents[child]
        assert not con.execute(labels, (fam[who],)).fetchall()

    ask = link("Nora", "Daugther", "Tess").json()["choose"]
    assert (ask["title"], ask["value"], ask["keep"]) == ("Did you mean daughter?", "daughter", "Daugther")
    assert named("Tess") is None  # nobody is added until it is answered
    for word, name in ((ask["value"], "Tess"), (ask["keep"], "Una")):  # the word offered, or the one typed after all
        assert link("Nora", word, name, **ask["again"]).json() == {}
    assert family.load(con).parents[named("Tess")[0]] == {fam["Nora"]}
    assert [r["kind"] for r in con.execute(labels, (fam["Nora"],))] == ["daugther"]
    with pytest.raises(family.Problem, match="Did you mean sister"):  # an app that can't be asked is told
        family.link(con, fam["Nora"], "sistr", named("Una")[0])
    for word, near in (("twin brother", "brother"), ("my mom", "mother"), ("late husband", "husband"),
                       ("big sis", "sister"), ("adopted dauhter", "adopted daughter"), ("former wfie", "ex-wife"),
                       ("second wife", "wife"), ("real father", "father")):
        assert family.near_word(word) == near
    for word in ("coworker", "godmother", "babysitter", "business partner", "fiancé", "neighbour", "ex wife", "dad",
                 "stepdaughter", "half-brother", "foster brother", "bio dad", "friends", "my friend", "former friend",
                 "law partner", "den mother", "second cousin", "first friend", "other", "ex-", ""):
        assert family.near_word(word) is None

    for word, whose in (("granddaughter", "child of the son or daughter"), ("granny", "parent of the mother or father"),
                        ("grandnephew", "child of the niece or nephew"), ("great-grandson", "child of the grandchild"),
                        ("great-grandfather", "parent of the grandparent"),
                        ("great-aunt", "brother or sister of the grandparent")):
        r = link("Nora", word, "Ned")
        assert r.status_code == 400 and f"add them as the {whose} instead" in r.json()["detail"]
    assert "enter the ones who fostered the child" in link("Nora", "Foster brother", "Ned").json()["detail"]
    assert named("Ned") is None


def test_a_family_link_changed_says_which_and_can_be_undone(con, cfg, fam):
    """One click on a card's menu cuts a link: the answer names both and brings Undo, and so does the change log."""
    client, app = TestClient(webapp.create_app(cfg), client=LAN), {"X-Requested-With": "lineagebox"}
    dan, mike, owen, kat, jake = (fam[n] for n in ("Daniel", "Mike", "Owen", "Katherine", "Jake"))
    link = {"parent": "SELECT count(*) FROM parent WHERE child_id = ? AND parent_id = ?",
            "sibling": "SELECT count(*) FROM sibling WHERE min(a, b) = min(?1, ?2) AND max(a, b) = max(?1, ?2)",
            "partner": "SELECT total(current) FROM partner WHERE min(a, b) = min(?1, ?2) AND max(a, b) = max(?1, ?2)",
            "relation": "SELECT count(*) FROM relation WHERE person_id = ? AND of_id = ?"}
    for url, body, said in (
            ("unlink", {"kind": "parent", "a": owen, "b": dan}, "Took off Daniel as Owen's parent"),
            ("unlink", {"kind": "sibling", "a": dan, "b": mike}, "Took off Daniel and Mike as brother or sister"),
            ("unlink", {"kind": "partner", "a": dan, "b": kat}, "Took off Daniel and Katherine as a couple"),
            ("unlink", {"kind": "relation", "a": jake, "b": owen, "what": "friend"}, "Took off Jake as Owen's friend"),
            ("current", {"a": dan, "b": kat, "what": "former"}, "Said Daniel and Katherine are former partners")):
        there = link[body.get("kind", "partner")]
        assert con.execute(there, (body["a"], body["b"])).fetchone()[0] == 1
        r = client.post(f"/api/family/{url}", json=body, headers=app).json()
        assert con.execute(there, (body["a"], body["b"])).fetchone()[0] == 0
        assert r["message"] == f"{said}."
        assert con.execute("SELECT summary FROM change_log WHERE id = ?", (r["undo"],)).fetchone()[0] == said
        assert client.post(f"/api/changes/{r['undo']}/undo", headers=app).status_code == 200
        assert con.execute(there, (body["a"], body["b"])).fetchone()[0] == 1
    r = client.post("/api/family/link", json={"a": fam["Leo"], "b": jake, "what": "father"}, headers=app).json()
    assert r["message"] == "Linked Jake as Leo's father." and r["undo"]


def test_people_with_no_photos_are_shown_and_can_be_tidied_up(con, cfg, fam):
    """Someone no photo shows was left off the People page and off Not placed yet, so there was no way to open them:
    a name typed by mistake could never be edited or taken out again (the user's ask)."""
    client = TestClient(webapp.create_app(cfg), client=LAN)
    app = {"X-Requested-With": "lineagebox"}
    stray = people.person_id(con, "g")  # a name typed by mistake: no photos, no family, no group
    con.commit()

    page = client.get("/people").text
    assert f'href="/person/{stray}"' in page and f'href="/person/{fam["Jake"]}"' in page
    # All / With photos / No photos above the list picks them out of it, by each card's kind
    assert 'data-segment="#people-filter" data-value="none"' in page and 'data-segment="#people-filter" data-value=""' in page
    assert page.count('data-kind="none"') >= 1 and 'data-clear="#people-filter"' in page

    shown = client.get("/family").text
    unplaced = shown.split("Not placed yet")[1]
    assert f'/person/{stray}"' in unplaced and "no photos" in unplaced
    assert f'data-api="/api/people/{stray}/remove"' in unplaced  # × for an admin: nothing else refers to them
    assert f'data-api="/api/people/{fam["Jake"]}/remove"' not in shown  # Jake is a friend of Owen's: placed

    r = client.post(f"/api/people/{stray}/remove", headers=app)
    assert r.status_code == 200 and r.json()["undo"]
    assert con.execute("SELECT count(*) FROM person WHERE name = 'g'").fetchone()[0] == 0
    assert "Not placed yet" not in client.get("/family").text


def test_merging_people_keeps_their_family(con, fam):
    family.merge(con, fam["Kyle"], fam["Jake"])  # say Kyle and Jake were one person named twice
    con.execute("DELETE FROM person WHERE id = ?", (fam["Kyle"],))
    g = family.load(con)
    assert g.parents[fam["Jake"]] == {fam["Mike"], fam["Diane"]}
