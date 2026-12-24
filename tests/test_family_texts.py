"""The family reader's checks of an answer against its text (family_reader.tidy), over a kept set of made-up texts
(family_texts.py): a right answer comes out of them as it went in, and the mistakes small models make are put right."""
import pytest

from lineagebox import family_reader as fr
from tests.family_texts import TEXTS, answer_of


def called(people: list[dict]) -> dict[str, str]:
    """Each person's id: their first name, with the surname when two have it, "?" for none."""
    first = {p["id"]: (p["given"].split() or ["?"])[0] for p in people}
    return {p["id"]: name if list(first.values()).count(name) == 1 else f"{name} {p['surname']}"
            for p in people for name in [first[p["id"]]]}


def others(ties, name: dict[str, str]) -> list[str]:
    """The relationships that make no link in the tree: "Emma is Tom's niece"."""
    return sorted(f"{name[a]} is {name[b]}'s {word}" for a, word, b in ties
                  if fr._KEYS[fr.KIN[word][0]][2] in (None, "child-in-law"))


def said(found: dict) -> dict:
    """What a reading says, in the words of family_texts: who, their links and other relationships, their life events
    and their marriages."""
    name = called(found["people"])
    links, parents = [], {}
    for a, kind, b in fr._links(found):
        if kind == "parent":
            parents.setdefault(name[b], []).append(name[a])
        else:
            links.append({"partner": " = ", "inlaw": " = ", "former": " x ", "sibling": " ~ "}[kind].join(
                sorted((name[a], name[b]))))
    links += [f"{child}: {', '.join(sorted(two))}" for child, two in parents.items()]

    def words(f: dict) -> str:
        return " ".join(filter(None, [f["date"], f["place"] and f"in {f['place']}",
                                      (f["type"] or f["note"]) and f"({f['type'] or f['note']})"]))

    return {"names": [fr.shown_name(p) for p in found["people"]], "links": "; ".join(sorted(links)),
            "others": others(found["relatives"], name),
            "facts": {name[p["id"]]: [f"{f['tag']} {words(f)}".strip() for f in p["facts"]]
                      for p in found["people"] if p["facts"]},
            "wed": [f"{name[m['a']]} and {name[m['b']]} {words(m)}".strip() for m in found["marriages"]]}


@pytest.mark.parametrize("t", TEXTS, ids=lambda t: t.about)
def test_a_right_answer_is_left_as_it_is(t):
    answer = answer_of(t)
    found = fr.tidy(answer, text=t.text)
    assert not found["left_out"] and [p["id"] for p in found["people"]] == [p["id"] for p in answer["people"]]
    of = said(found)
    as_read = [fr.shown_name({"name": "?", **p}) for p in answer["people"]]
    assert [name for name, read in zip(of["names"], as_read) if name != read] == t.names
    ties = [(p["id"], tie["is"], tie["of"]) for p in answer["people"] for tie in (p, *p["also"]) if tie["is"]]
    assert of["others"] == others(ties, called(answer["people"]))
    assert (of["links"], of["facts"], of["wed"]) == (t.links, t.facts, t.wed)


@pytest.mark.parametrize("t, slip", [pytest.param(t, slip, id=f"{t.about}: {slip}") for t in TEXTS for slip in t.slips])
def test_a_mistake_in_the_answer_is_put_right(t, slip):
    found = fr.tidy(answer_of(t, slip), text=t.text)
    assert said(found) == said(fr.tidy(answer_of(t), text=t.text))
