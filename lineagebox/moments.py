"""Moments from the family's history, for the Historical page: the life events in the tree that make a story to start
from, by theme: crossing to a new country, serving in a war, holding an office, the land and farms, honors, and the
weddings of the viewer's parents' and grandparents' generations. Each moment says who it was (and what they are to the
viewer), when and where, in a line, and leads to the page of the paper that tells it when one is cited for it. A family
with a thousand people in its papers is too much to read through; a few moments of each kind are a way in.

Everything is worked out from the viewer's connection (a member's holds only their part of the family), from the
tree's events (a GEDCOM import brings most of them) and the papers cited for them (citation), so it works from any
catalog: the themes go by GEDCOM tags, the kinds of event a family tree program types (EVEN TYPE "Land"), and a few
words in what the event says ("elected", "enlisted", "naturalized")."""
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

from lineagebox import events, family, historical


@dataclass(frozen=True)
class Theme:
    key: str
    title: str
    caption: str
    tags: frozenset = field(default_factory=frozenset)   # the GEDCOM tags that are this theme
    types: frozenset = field(default_factory=frozenset)  # an EVEN's type (in lower case) that is this theme
    words: str = ""                                      # what an event says that makes it this theme
    search: str = ""                                     # what a search for this theme says


THEMES = (
    Theme("immigration", "Immigration", "Crossing to a new country, and becoming its citizens",
          frozenset({"IMMI", "EMIG", "NATU"}), frozenset({"immigration", "emigration", "naturalization", "arrival"}),
          r"\b(immigra\w*|emigra\w*|naturali[sz]\w*|citizenship|oath of allegiance|passenger list|steerage)\b",
          r"immigra|emigra|naturali|citizen|came to america|came over|arriv|ship|passeng|journey"),
    Theme("service", "Military service", "Wars, the draft and service in uniform",
          frozenset({"MILI"}), frozenset({"military", "military service", "war"}),
          r"\b(army|navy|marines?|air force|coast guard|national guard|enlisted|drafted|regiment|infantry|"
          r"artillery|cavalry|militia|soldier|sailor|veteran|honorably discharged)\b",
          r"\bwars?\b|army|navy|militar|soldier|veteran|enlist|draft|marine|air force|uniform|service"),
    Theme("weddings", "Weddings", "Your parents' and grandparents' generations",
          search=r"wedding|marri|bride|groom"),
    Theme("office", "Public service", "Offices they were elected or appointed to, and ran for",
          frozenset(), frozenset({"office", "public office", "election", "political office"}),
          r"\b(elected|appointed|mayor|council(?:man|men|or)?|justice of the peace|postmaster|commissioners?|"
          r"legislat\w*|senator|congress\w*|judge|sheriff|constable|trustee|school board|township clerk|"
          r"treasurer of|assessor|candidate)\b",
          r"office|elect|appoint|mayor|council|politic|justice|postmaster|commission|legislat|senat|congress|judge|"
          r"sheriff|constable|public service"),
    Theme("land", "Land and farms", "Farms and land bought and sold, homesteads and deeds",
          frozenset({"PROP"}), frozenset({"land", "property", "purchase", "homestead", "deed"}),
          r"\b(acres?|homestead\w*|deed(?:ed|s)?|land patent|land warrant|(?:bought|sold|purchased)\b[^.;]{0,60}"
          r"\b(?:farm|land|lots?|acres?|property|tract|house|home|homestead|quarter section))\b",
          r"\bland|farm|deed|acre|homestead|propert|bought|sold"),
    Theme("honors", "Honors", "Medals, awards and prizes",
          frozenset(), frozenset({"honor", "award", "medal"}),
          r"\b(medals?|award(?:ed)?|silver star|bronze star|purple heart|distinguished|valedictorian|"
          r"salutatorian|prizes?|honor roll|cum laude|decorated)\b",
          r"honou?r|award|medal|prize|valedictor|decorat"),
)
BY_KEY = {t.key: t for t in THEMES}
TOLD = {"EVEN", "OCCU", "MILI", "IMMI", "EMIG", "NATU", "GRAD", "EDUC", "RETI", "PROP", "TITL"}  # whose words say a theme
STRIP = 4  # moments of each theme on the Historical page
WEDDING_GENERATIONS = (1, 2)  # the viewer's parents' and grandparents' generations
# The wars a family's service most often falls in, by their years: a search for "the Civil War" finds service then,
# and a moment of service in those years says which war it was likely in
WARS = (("Revolutionary War", 1775, 1783, r"revolution"), ("War of 1812", 1812, 1815, r"\b1812\b"),
        ("Mexican War", 1846, 1848, r"mexican(?:\W+american)?"),
        ("Civil War", 1861, 1865, r"civil war|union army|confedera"),
        ("Spanish-American War", 1898, 1898, r"spanish"),
        ("World War I", 1914, 1918, r"world war (?:i|1|one)\b|\bww ?(?:1|i)\b|great war|first world war"),
        ("World War II", 1939, 1945, r"world war (?:ii|2|two)\b|\bww ?(?:2|ii)\b|second world war"),
        ("Korean War", 1950, 1953, r"korea"), ("Vietnam War", 1955, 1975, r"vietnam"),
        ("Gulf War", 1990, 1991, r"gulf war|desert storm"))
LINK = re.compile(r"(?:\b(?:Obituary|Source|See):\s*)?https?://\S+", re.I)


def _words(text: str | None) -> str:
    """What an event says, without the addresses a family reader keeps in it."""
    return " ".join(LINK.sub("", text or "").split()).strip(" .;,")


def _short(text: str, most: int = 180) -> str:
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0].rstrip(",;") + "…"


def _year(sort: str | None) -> int | None:
    return int(sort[:4]) if sort and sort[:4].isdecimal() else None


def war_of(year: int | None, said: str = "") -> str:
    """The war a moment of service was likely in: the one it names, or the one its year falls in."""
    for name, start, end, words in WARS:
        if re.search(words, said, re.I):
            return name
    for name, start, end, _ in WARS:
        if year is not None and start <= year <= end:
            return name
    return ""


def short_kin(label: str) -> str:
    """'great-great-great-great-grandfather' as '4× great-grandfather'."""
    m = re.match(r"((?:great-){3,})(.*)$", label)
    return f"{len(m[1]) // 6}× great-{m[2]}" if m else label


def themes_of(tag: str, kind: str | None, said: str) -> list[str]:
    """The themes a person's event is a moment of (weddings are a couple's: not here)."""
    out = []
    for t in THEMES:
        if tag in t.tags or (tag == "EVEN" and (kind or "").strip().lower() in t.types) or \
                (t.words and tag in TOLD and re.search(t.words, said, re.I)):
            out.append(t.key)
    return out


def collect(con: sqlite3.Connection) -> dict:
    """Every moment the connection sees: {'by_theme': {key: [moment, ...] best first}, 'all': [moment, ...] oldest
    first, 'ego': the viewer's person or None}. A moment: {'theme', 'themes', 'event', 'people' (ids, the one it is
    about first), 'names', 'kin' (what that one is to the viewer), 'line' (one of the viewer's direct ancestors),
    'distance', 'label' (what kind of event), 'what' (what it says, short), 'date', 'sort', 'year', 'place',
    'paper' ({'id', 'title', 'page'} of a paper cited for it) or None, 'bloods' and 'directs' (the lines_of roots
    whose blood relatives, or whose own direct line, it is about)}; and 'lines', the roots with any moment."""
    g = family.load(con)
    ego = family.me(con)
    roots = lines_of(g, ego)
    blood = {r["id"]: blood_of(g, r["id"]) for r in roots}
    direct = {r["id"]: set(g.ancestors.get(r["id"], {r["id"]: 0})) for r in roots}
    rel = family.relations_to(g, ego) if ego is not None else {}
    up = {}  # person -> generations above the viewer, for their blood relatives
    if ego is not None:
        for x in g.people:
            if (ab := g.blood(ego, x)) is not None:
                up[x] = ab[0] - ab[1]
    ancestors = {x for x in g.people if ego is not None and (ab := g.blood(ego, x)) and ab[1] == 0 and ab[0] > 0}
    seen_papers = {p["id"]: p for p in historical.listing(con)}
    cited = defaultdict(list)
    for event_id, paper_id in con.execute("SELECT event_id, image_id FROM citation WHERE event_id IS NOT NULL"):
        if paper_id in seen_papers:
            cited[event_id].append(paper_id)
    pages = {(paper_id, pid): historical.page_list(p) for paper_id, pid, p in con.execute(
        "SELECT paper_id, person_id, pages FROM paper_person WHERE state IN ('auto', 'user')")}

    def who(pids: list[int]) -> dict:
        """The one of them closest to the viewer first, with what they are to them."""
        pids = sorted(pids, key=lambda p: (p not in ancestors, rel[p].distance if p in rel else 99, p))
        first = pids[0]
        return {"people": pids, "names": [g.name(p) for p in pids],
                "kin": rel[first].label if first in rel and first != ego else ("you" if first == ego else ""),
                "line": first in ancestors, "distance": rel[first].distance if first in rel else 99}

    def paper_of(event_id: int, pids: list[int]) -> dict | None:
        """The paper cited for it, at the first page one of them is on in it."""
        for paper_id in cited.get(event_id, ()):
            at = next((pages[(paper_id, p)][0] for p in pids if pages.get((paper_id, p))), None)
            return {"id": paper_id, "title": seen_papers[paper_id]["title"], "page": at}
        return None

    found = []
    for e in con.execute("""SELECT id, person_id, couple_a, couple_b, tag, type, date, sort_date, place, note
                            FROM event ORDER BY sort_date IS NULL, sort_date, id"""):
        said = _words(" ".join(x for x in (e["type"], e["note"]) if x))
        if e["person_id"] is not None:
            if e["person_id"] not in g.people:
                continue
            keys = themes_of(e["tag"], e["type"], said)
            pids = [e["person_id"]]
        elif e["tag"] == "MARR" and e["couple_a"] in g.people and e["couple_b"] in g.people:
            pids = [e["couple_a"], e["couple_b"]]
            near = any(up.get(p) in WEDDING_GENERATIONS for p in pids) if ego is not None else bool(cited.get(e["id"]))
            keys = ["weddings"] if near else []
        else:
            continue
        directs = [r for r, line in direct.items() if any(p in line for p in pids)]
        if not keys and not (directs and e["tag"] == "MARR"):  # older weddings of each line: the timeline's
            continue
        label = (events.PERSON_EVENTS if e["person_id"] is not None else events.COUPLE_EVENTS).get(e["tag"], e["tag"])
        if e["tag"] == "EVEN" and e["type"]:
            label = e["type"]
        what = _words(e["note"]) if e["tag"] not in events.ATTRIBUTES else said
        m = {"themes": keys, "event": e["id"], "label": label,
             "what": _short(what) if what and what.lower() != label.lower() else "",
             "date": events.show_date(e["date"]), "sort": e["sort_date"], "year": _year(e["sort_date"]),
             "place": e["place"] or "", "wedding": e["tag"] == "MARR", "directs": directs,
             "bloods": [r for r, kin in blood.items() if any(p in kin for p in pids)], **who(pids)}
        m["theme"] = keys[0] if keys else "weddings"
        m["war"] = war_of(m["year"], said) if "service" in keys else ""
        m["kin"] = short_kin(m["kin"])
        m["paper"] = paper_of(e["id"], m["people"])
        found.append(m)
    by_theme = {t.key: sorted((m for m in found if t.key in m["themes"]), key=_best_first) for t in THEMES}
    return {"by_theme": by_theme, "all": found, "ego": ego, "lines": _with_moments(roots, found)}


def lines_of(g: family.Graph, ego: int | None) -> list[dict]:
    """Whose family the timeline can show, each a bloodline (someone's ancestors and everyone descended from them):
    the viewer's own; each current partner's, so that a wife who married into the family sees her husband's line as
    well as her own; and, when both their parents are in the tree, each parent's side. [{'id', 'kind' ('you',
    'partner', 'father', 'mother' or 'parent'), 'name'}], the viewer's own first."""
    if ego is None or ego not in g.people:
        return []
    out = [{"id": ego, "kind": "you", "name": g.name(ego)}]
    for q, (current, _) in sorted(g.partners.get(ego, {}).items()):
        if current and q in g.people:
            out.append({"id": q, "kind": "partner", "name": g.name(q)})
    parents = sorted(p for p in g.parents.get(ego, ()) if p in g.people)
    if len(parents) == 2:
        for p in sorted(parents, key=lambda p: g.sex(p) != "male"):
            kind = {"male": "father", "female": "mother"}.get(g.sex(p), "parent")
            out.append({"id": p, "kind": kind, "name": g.name(p)})
    return out


def blood_of(g: family.Graph, root: int) -> set[int]:
    """root's blood relatives: everyone who shares an ancestor with them (root and their descendants too)."""
    theirs = set(g.ancestors.get(root, {root: 0}))
    return {p for p in g.people if not theirs.isdisjoint(g.ancestors.get(p, {p: 0}))}


def _with_moments(roots: list[dict], found: list[dict]) -> list[dict]:
    """The lines worth offering, each with how many dated moments it has: those with any, and a parent's side only
    when it leaves something of the viewer's family out (with nothing from the other side, it is all of it)."""
    counts = {r["id"]: sum(1 for m in found if m["year"] is not None and r["id"] in m["bloods"]) for r in roots}
    own = counts[roots[0]["id"]] if roots else 0
    return [r | {"count": counts[r["id"]]} for r in roots
            if counts[r["id"]] and not (r["kind"] in ("father", "mother", "parent") and counts[r["id"]] == own)]


def default_line(found: dict) -> int | None:
    """Whose family the timeline shows first: the viewer's own, when it has a moment; else everyone's."""
    lines = found["lines"]
    return lines[0]["id"] if lines and lines[0]["kind"] == "you" else None


def _best_first(m: dict) -> tuple:
    """The viewer's own line first, then the closest family, then those a paper tells, then the oldest."""
    return (not m["line"], m["distance"], m["paper"] is None, m["sort"] or "9999", m["event"])


def strip(moments: list[dict], most: int = STRIP) -> list[dict]:
    """A few of a theme's moments, best first, of different people where it can (four of one man's land deals are
    one story)."""
    out, people = [], set()
    for m in moments:
        if m["people"][0] not in people:
            out.append(m)
            people.add(m["people"][0])
        if len(out) == most:
            return out
    return out + [m for m in moments if m not in out][:most - len(out)]


def timeline(found: dict, theme: str = "", whose: int | None = None, direct: bool = False) -> list[dict]:
    """The family's major moments by century, then decade, oldest first: [{'century', 'decades': [{'decade',
    'moments'}]}]. Every theme's moments, and the weddings of each line's direct ancestors in every generation;
    narrowed to one theme, and to one line's family (whose, one of lines_of: their blood relatives) or (direct) to
    their own direct line, their ancestors and those they married."""
    out: dict[int, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    for m in found["all"]:
        if m["year"] is None:
            continue
        if theme and theme not in m["themes"] and not (theme == "weddings" and m["wedding"]):
            continue
        if whose is not None and whose not in (m["directs"] if direct else m["bloods"]):
            continue
        out[m["year"] // 100][m["year"] // 10 * 10].append(m)
    return [{"century": c, "decades": [{"decade": d, "moments": out[c][d]} for d in sorted(out[c])]}
            for c in sorted(out)]


def search(found: dict, q: str, most: int = 24) -> tuple[list[str], list[dict]]:
    """What a search of the papers finds among the moments: (the themes the words ask for, the moments): a theme's
    moments when the words name it ("immigration", "the war", "weddings"), then moments whose words, place or
    people have every word searched for (a war's name however it is said)."""
    words = [w for w in re.findall(r"\w+", q.lower()) if len(w) > 1]
    if not words:
        return [], []
    asked = [t.key for t in THEMES if t.search and re.search(t.search, q, re.I) and found["by_theme"][t.key]]
    war = next((w for w in WARS if re.search(w[3], q, re.I)), None)
    if war:  # "the Civil War": service in its years, or that names it
        asked = ["service"]
        out = [m for m in found["by_theme"]["service"] if m["war"] == war[0]]
        # and the words besides its name ("the Great War", "WWII"), without the "of" of the War of 1812
        rest = re.sub(rf"\w*(?:{war[3]})\w*", " ", q.lower())
        words = [w for w in re.findall(r"\w+", rest) if len(w) > 1
                 and w not in ("war", "the", "in", "of", *re.findall(r"\w+", war[0].lower()))]
    else:
        out = [m for key in asked for m in found["by_theme"][key]]
    for m in found["all"]:
        hay = " ".join([m["label"], m["what"], m["place"], *m["names"]]).lower()
        # a war's name alone leaves no words, which every moment has: it must say the war too ("Hue, Vietnam")
        if all(w in hay for w in words) and (not war or re.search(war[3], hay)) and m not in out:
            out.append(m)
    seen, unique = set(), []
    for m in out:
        if m["event"] not in seen:
            seen.add(m["event"])
            unique.append(m)
    return asked, unique[:most]


def counts(found: dict) -> list[tuple[Theme, int]]:
    """Each theme with how many moments it has, those with any."""
    return [(t, len(found["by_theme"][t.key])) for t in THEMES if found["by_theme"][t.key]]
