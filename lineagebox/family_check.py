"""What looks wrong or unfinished in the family tree, for Cleanup → Family tree: someone who is their own ancestor,
someone with one parent entered, brothers and sisters with none, dates that can't be right, photos that don't fit
the dates (someone named in a photo taken before they were born, or years after they died), one person perhaps
entered twice, parents with no sex set (family tree programs file children under a father and a mother), and a
child's parents not entered as partners.

Each problem has a key that stays the same while it lasts, so one that is right after all (a parent nobody knows)
can be marked fine and is not listed again. A photo problem's key holds how many photos it is about: marked fine, it
comes back if more such photos are named.

A family member sees the problems of their part of the tree, as they see it, but only those the whole tree has too:
their part leaves out the links to people outside it, which would make a stepchild whose father is on the other side
of the family a child with only one parent."""
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations
from urllib.parse import urlencode

from lineagebox import family, settings
from lineagebox.catalog import VISIBLE

OK_KEY = "family_checks_ok"  # settings: the keys of problems marked fine as they are

# kind -> (heading, what it is and how to put it right)
KINDS = {
    "loop": ("Their own ancestor", "Going up from them through their parents comes back to them, which can't be: one "
             "of the parent links is wrong (two people merged who were a parent and a child, say). Remove it on their "
             "page."),
    "one_parent": ("Only one parent", "One parent is entered. Link the other if they are in the catalog (one of the "
                   "parent's partners, or anyone by name); mark it fine if they are unknown."),
    "no_parents": ("Brothers and sisters with no parents", "Entered as siblings, with no parent for any of them. A "
                   "parent added to one of them is everyone's."),
    "dates": ("Dates that can't be right", "Born before a parent, to a parent too young or too old, after a parent "
              "died, or an event after their own death. One of the dates is probably wrong."),
    "photos": ("Photos that don't fit the dates", "Named in photos taken before they were born, or years after they "
               "died, or in a photo from before a parent was born. The name on the photo may be wrong, or the photo's "
               "date: a scan of an old photo often has the day it was scanned. Open the photos to put them right, or "
               "change the birth or death date."),
    "twice": ("Maybe one person entered twice", "Names that could be the same person's. If they are, open the one to "
              "go and use Merge into on its page."),
    "no_sex": ("Parents with no sex set", "Family tree programs file each child under a father and a mother."),
    "not_partners": ("Parents not entered as partners", "A child's two parents, never entered as partners (married, "
                     "together or former). Add them as such on either parent's page."),
}
YOUNGEST_PARENT, OLDEST_PARENT = 12, 70  # by birth; an adoptive or foster parent can be any age
TWICE_YEARS = 3  # born further apart than this, two of one name are two people (a birth year read or typed wrong by one
                 # or two is still one person)
_AFTER_DEATH_OK = {"BURI", "CREM", "PROB", "WILL"}
# Years after the year of someone's death from which photos of them are listed: a funeral, a memorial or the photos
# looked at the next year are expected; the year after that, they are most likely scans dated the day they were made.
LONG_AFTER = 1
GUESSED = ("folder", "filename")  # dates read from names: only their year is compared, as they may be only a year


@dataclass
class Issue:
    kind: str
    key: str                 # the same while the problem lasts: "one_parent:12"
    people: list[int]        # whom it is about, the one to fix first
    text: str
    choices: list[int] = field(default_factory=list)  # one-click fixes: the other parent it may be
    href: str = ""           # where to see what it is about: the photos
    what: str = ""           # the problem whoever looks: the key without how many of the photos they see

    def __post_init__(self):
        self.what = self.what or self.key


# problems about a group of people, of whom a family member may see only some
GROUPS = ("loop", "no_parents")


def check(con: sqlite3.Connection, whole: sqlite3.Connection | None = None) -> list[Issue]:
    """Every problem not marked fine, by kind in the order of KINDS. whole: for a family member, a connection that
    sees everyone (con holds only their part of the family). Their problems are worked out on con, so that they name
    only people they see, count only photos they see and offer only parents they see; but one is listed only when the
    whole tree has it too, not marked fine. A link to someone outside their part isn't on con (a stepchild's father,
    from the other side of the family, would leave the child with one parent), and an admin's fine as it is covers a
    photo problem of which they see fewer photos."""
    g = family.load(con)
    ok = set(settings.get(con, OK_KEY, []))
    found = [i for i in _found(con, g) if i.key not in ok]
    if whole is not None:
        standing = [i for i in _found(whole, family.load(whole)) if i.key not in ok]
        whats = {i.what for i in standing}
        groups = [(i.kind, set(i.people)) for i in standing if i.kind in GROUPS]
        found = [i for i in found if (any(kind == i.kind and set(i.people) <= them for kind, them in groups)
                                      if i.kind in GROUPS else i.what in whats)]
    order = list(KINDS)
    return sorted(found, key=lambda i: (order.index(i.kind), g.name(i.people[0])))


def _found(con: sqlite3.Connection, g: family.Graph) -> list[Issue]:
    return [*_loops(g), *_parents(g), *_dates(con, g), *_photos(con, g), *_twice(con, g), *_no_sex(g)]


def mark_ok(con: sqlite3.Connection, key: str) -> None:
    settings.put(con, OK_KEY, sorted({*settings.get(con, OK_KEY, []), key}))


def _loops(g: family.Graph) -> list[Issue]:
    """People among the ancestors of their own parents, one issue for each such circle of people."""
    out, seen = [], set()
    for p, parents in g.effective_parents.items():
        if p in seen or not any(p in g.ancestors.get(q, {}) for q in parents):
            continue
        circle = sorted((q for q in g.ancestors[p] if p in g.ancestors.get(q, {})), key=g.name)
        seen |= set(circle)
        out.append(Issue("loop", f"loop:{min(circle)}", circle, _and([g.name(q) for q in circle])))
    return out


def _parents(g: family.Graph) -> list[Issue]:
    out, seen, unpartnered = [], set(), defaultdict(list)
    for child, all_entered in g.parents.items():
        for kind in ("birth", "adopted"):  # two of each; foster parents come and go
            entered = {p for p in all_entered if g.how(child, p) == kind}
            if len(entered) == 1:
                (parent,) = entered
                others = sorted((q for q in g.partners.get(parent, {})
                                 if q != child and child not in g.ancestors.get(q, {}) and q not in all_entered),
                                key=lambda q: (not g.partners[parent][q][0], g.name(q)))  # current partners first
                key, text = ((f"one_parent:{child}", "") if kind == "birth" else
                             (f"one_parent:{child}:adopted", " as an adoptive parent"))
                out.append(Issue("one_parent", key, [child, parent],
                                 f"{g.name(child)}: only {g.name(parent)} is entered{text}", others))
            elif len(entered) == 2:
                a, b = sorted(entered)
                if b not in g.partners.get(a, {}):
                    unpartnered[a, b].append(child)
    for (a, b), children in unpartnered.items():
        out.append(Issue("not_partners", f"not_partners:{a}:{b}", [a, b], f"{g.name(a)} and {g.name(b)}, parents of "
                         + _and(sorted(map(g.name, children)))))
    for p, ps in g.effective_parents.items():  # stand-in parents: siblings with none entered
        if p in seen or not any(q < 0 for q in ps):
            continue
        group = sorted((c for c, cs in g.effective_parents.items() if cs == ps), key=g.name)
        seen |= set(group)
        out.append(Issue("no_parents", f"no_parents:{min(group)}", group, _and([g.name(c) for c in group])))
    return out


def _dates(con: sqlite3.Connection, g: family.Graph) -> list[Issue]:
    years = defaultdict(dict)  # person -> {tag: first year}
    events = defaultdict(list)  # person -> [(tag, year)] of their other events
    for pid, tag, sort in con.execute("""SELECT person_id, tag, sort_date FROM event
                                         WHERE person_id IS NOT NULL AND sort_date IS NOT NULL"""):
        years[pid].setdefault(tag, int(sort[:4]))
        events[pid].append((tag, int(sort[:4])))
    for a, b, tag, sort in con.execute("""SELECT couple_a, couple_b, tag, sort_date FROM event
                                          WHERE couple_a IS NOT NULL AND sort_date IS NOT NULL"""):
        events[a].append((tag, int(sort[:4])))
        events[b].append((tag, int(sort[:4])))
    words = {"MARR": "married", "DIV": "divorced", "ENGA": "engaged"}
    out = []
    for pid in g.people:
        born, died = years[pid].get("BIRT"), years[pid].get("DEAT")
        said = []
        if born and died and died < born:
            said.append(f"died in {died}, before being born in {born}")
        for parent in sorted(g.parents.get(pid, ())):
            p_born, p_died = years[parent].get("BIRT"), years[parent].get("DEAT")
            by_birth = g.how(pid, parent) == "birth"
            if born and p_born and (born - p_born < YOUNGEST_PARENT if by_birth else born < p_born):
                said.append(f"born in {born}, when {g.name(parent)} (born {p_born}) was "
                            + (f"{born - p_born}" if born >= p_born else "not yet born"))
            elif born and p_born and by_birth and born - p_born > OLDEST_PARENT:
                said.append(f"born in {born}, when {g.name(parent)} was {born - p_born}")
            if born and p_died and born > p_died + 1:
                said.append(f"born in {born}, after {g.name(parent)} died in {p_died}")
        for tag, year in events[pid]:
            if died and year > died and tag not in _AFTER_DEATH_OK:
                said.append(f"{words.get(tag, tag.lower())} in {year}, after dying in {died}")
            elif born and year < born + YOUNGEST_PARENT and tag in words:
                said.append(f"{words[tag]} in {year}, at {year - born}")
        for text in dict.fromkeys(said):
            out.append(Issue("dates", f"dates:{pid}:{_slug(text)}", [pid], f"{g.name(pid)}: {text}"))
    return out


def _photos(con: sqlite3.Connection, g: family.Graph) -> list[Issue]:
    """Photos that don't fit someone's dates: named in them (by hand, recognized, or added to them by hand) when
    they were taken before the person was born, or more than LONG_AFTER years after the year they died; and, for
    someone with no birth date, a photo of them from before a parent by birth was born. Only photos with a date of
    their own count (not a file's time); a date read from a folder's or file's name is compared by its year. One
    query over everyone, summed up per person: it reads only the dates."""
    guessed = ", ".join(f"'{s}'" for s in GUESSED)
    rows = con.execute(f"""
        WITH shown(person_id, image_id) AS (
            SELECT person_id, image_id FROM face WHERE person_id IS NOT NULL AND assigned_by IN ('user', 'auto')
            UNION SELECT person_id, image_id FROM image_person),
        dated AS (
            SELECT s.person_id, i.taken_at_source IN ({guessed}) AS guessed,
                   substr(CASE WHEN i.taken_at_source = 'user' THEN coalesce(i.date_to, i.taken_at)
                               ELSE i.taken_at END, 1, 10) AS latest,
                   substr(CASE WHEN i.taken_at_source = 'user' THEN coalesce(i.date_from, i.taken_at)
                               ELSE i.taken_at END, 1, 10) AS earliest
            FROM shown s JOIN image i ON i.id = s.image_id
            WHERE {VISIBLE} AND i.taken_at IS NOT NULL AND i.taken_at_source != 'mtime'),
        born AS (SELECT person_id, min(sort_date) AS d FROM event
                 WHERE tag = 'BIRT' AND person_id IS NOT NULL AND sort_date IS NOT NULL GROUP BY person_id),
        died AS (SELECT person_id, min(sort_date) AS d FROM event
                 WHERE tag = 'DEAT' AND person_id IS NOT NULL AND sort_date IS NOT NULL GROUP BY person_id),
        marked AS (
            SELECT d.*, b.d AS born, x.d AS died,
                   CASE WHEN b.d IS NULL THEN 0 WHEN d.guessed THEN substr(d.latest, 1, 4) < substr(b.d, 1, 4)
                        ELSE substr(d.latest, 1, length(b.d)) < b.d END AS early,
                   coalesce(CAST(substr(d.earliest, 1, 4) AS INTEGER) > CAST(substr(x.d, 1, 4) AS INTEGER) + ?, 0)
                       AS late
            FROM dated d LEFT JOIN born b ON b.person_id = d.person_id LEFT JOIN died x ON x.person_id = d.person_id)
        SELECT person_id, max(born) AS born, max(died) AS died, min(substr(latest, 1, 4)) AS first,
               sum(early) AS early, min(CASE WHEN early THEN substr(latest, 1, 4) END) AS early_from,
               max(CASE WHEN early THEN substr(latest, 1, 4) END) AS early_to,
               sum(late) AS late, min(CASE WHEN late THEN substr(earliest, 1, 4) END) AS late_from,
               max(CASE WHEN late THEN substr(earliest, 1, 4) END) AS late_to
        FROM marked GROUP BY person_id""", (LONG_AFTER,)).fetchall()
    births = dict(con.execute("""SELECT person_id, min(sort_date) FROM event WHERE tag = 'BIRT'
                                 AND person_id IS NOT NULL AND sort_date IS NOT NULL GROUP BY person_id"""))
    out = []
    for r in rows:
        pid = r["person_id"]
        if pid not in g.people:
            continue
        name, see = g.name(pid), lambda **f: "/search?" + urlencode({"people": pid, **f, "sort": "oldest"})
        if r["early"]:
            out.append(Issue("photos", f"photos:{pid}:before:{r['early']}", [pid],
                             f"{name}: in {_count(r['early'])} from {_span(r['early_from'], r['early_to'])}, before "
                             f"being born in {r['born'][:4]}", href=see(to=r["born"][:4]), what=f"photos:{pid}:before"))
        if r["late"]:
            out.append(Issue("photos", f"photos:{pid}:after:{r['late']}", [pid],
                             f"{name}: in {_count(r['late'])} from {_span(r['late_from'], r['late_to'])}, years after "
                             f"dying in {r['died'][:4]}", href=see(**{"from": r["late_from"]}),
                             what=f"photos:{pid}:after"))
        if not r["born"] and r["first"]:
            for parent in sorted(g.birth_parents(pid)):
                if (p_born := births.get(parent)) and int(r["first"]) < int(p_born[:4]):
                    out.append(Issue("photos", f"photos:{pid}:parent:{parent}", [pid, parent],
                                     f"{name}: in a photo from {r['first']}, before {g.name(parent)} (a parent) was "
                                     f"born in {p_born[:4]}", href=see(to=p_born[:4])))
    return out


def _count(n: int) -> str:
    return "a photo" if n == 1 else f"{n:,} photos"


def _span(a: str, b: str) -> str:
    return a if a == b else f"{a}–{b}"


def _twice(con: sqlite3.Connection, g: family.Graph) -> list[Issue]:
    """Pairs whose names could be one person's: "Emma" and "Emma Carter" (a first name alone), "Tom Miller" and "Tom
    James Miller" (the same first and last names), or someone's other name (a maiden name) as another's name. Never
    a parent and child, siblings or partners (a Jr. and Sr.), and never two whose own facts tell them apart (apart):
    born years apart, one dead before the other was born, or with different birth parents. A family history names
    many cousins after one grandparent (five Anna Maria Wittmeyers in three generations): they are namesakes."""
    # a given name no source gives, "(unknown) Gossler", tells nothing: such names aren't compared at all
    names = {p: _words(r["name"]) for p, r in g.people.items() if _words(r["name"])[:1] != ["unknown"]}
    others = defaultdict(set)
    for pid, name in con.execute("SELECT person_id, name FROM person_name"):
        if _words(name)[:1] != ["unknown"]:
            others[pid].add(tuple(_words(name)))
    lived = defaultdict(dict)  # person -> {"BIRT": year, "DEAT": year}
    for pid, tag, sort in con.execute("""SELECT person_id, tag, min(sort_date) FROM event WHERE person_id IS NOT NULL
                                         AND sort_date IS NOT NULL AND tag IN ('BIRT', 'DEAT', 'BURI')
                                         GROUP BY person_id, tag"""):
        year = int(sort[:4])
        if tag == "BIRT":
            lived[pid]["BIRT"] = year
        else:  # died, or was buried: by then at the latest
            lived[pid]["DEAT"] = min(year, lived[pid].get("DEAT", year))

    def apart(a: int, b: int) -> bool:
        x, y = lived.get(a, {}), lived.get(b, {})
        if "BIRT" in x and "BIRT" in y and abs(x["BIRT"] - y["BIRT"]) > TWICE_YEARS:
            return True
        if ("DEAT" in x and "BIRT" in y and x["DEAT"] < y["BIRT"]) or ("DEAT" in y and "BIRT" in x
                                                                        and y["DEAT"] < x["BIRT"]):
            return True
        pa, pb = g.birth_parents(a), g.birth_parents(b)
        return bool(pa and pb and not pa & pb)

    close = lambda a, b: (b in g.parents.get(a, ()) or a in g.parents.get(b, ()) or b in g.all_siblings(a)
                          or b in g.partners.get(a, {}) or apart(a, b))
    kin = lambda p: {*g.parents.get(p, ()), *g.partners.get(p, {}), *g.children.get(p, ())}  # noqa: E731

    def family_names(p: int) -> set[str]:
        """The surnames about someone: their family's, and their own other names'."""
        return {names[q][-1] for q in kin(p) if names.get(q)} | {o[-1] for o in others[p] if o}

    def first_name_alone(a: int, x: list[str], b: int) -> bool:
        """Someone known by a first name alone ("Barbara", a wife whose surname the papers don't give) may be
        another of that first name: anyone's, when nothing else is known of them; else one whose surname is their
        family's (Barbara, wife of a Wittmeyer, and Barbara Wittmeyer), not every Barbara in the tree."""
        if not kin(a) and not lived.get(a):
            return True
        theirs = family_names(a)
        return names[b][-1] in theirs or any(len(o) > 1 and o[-1] in theirs for o in others[b])

    def middles_fit(x: list[str], y: list[str]) -> bool:
        """The names between the first and last fit: one has none, or each starts as the other's ("Tom J. Miller"
        and "Tom James Miller"), but not "Anna Mary" and "Anna Sofia"."""
        return all(m[0] == n[0] for m, n in zip(x[1:-1], y[1:-1]))

    # Only pairs that could be alike are looked at: the same first name, or one's name another's other name. Every
    # pair of a family history's 2,500 people took 2.4 s, Cleanup's slowest count.
    by_first, by_name = defaultdict(list), defaultdict(list)
    for p in sorted(names):
        if names[p]:
            by_first[names[p][0]].append(p)
            by_name[tuple(names[p])].append(p)
    pairs = {pair for same in by_first.values() for pair in combinations(same, 2)}
    for b, theirs in others.items():
        if names.get(b):
            pairs |= {(min(a, b), max(a, b)) for other in theirs for a in by_name.get(other, ()) if a != b}
    out = []
    for a, b in sorted(pairs):
        x, y = names[a], names[b]
        alike = ((len(x) == 1 and len(y) > 1 and first_name_alone(a, x, b))
                 or (len(y) == 1 and len(x) > 1 and first_name_alone(b, y, a))
                 or (len(x) > 1 and len(y) > 1 and x[-1] == y[-1] and x != y and middles_fit(x, y))
                 or tuple(x) in others[b] or tuple(y) in others[a] or x == y)
        if alike and not close(a, b):
            out.append(Issue("twice", f"twice:{a}:{b}", [a, b], f"{g.name(a)} and {g.name(b)}"))
    return out


def _no_sex(g: family.Graph) -> list[Issue]:
    return [Issue("no_sex", f"no_sex:{p}", [p], f"{g.name(p)}, parent of "
                  + _and([g.name(c) for c in sorted(g.effective_children[p], key=g.name) if c > 0]))
            for p in g.people if not g.sex(p) and any(c > 0 for c in g.effective_children.get(p, ()))]


def _words(name: str) -> list[str]:
    return re.sub(r"[^\w\s-]", "", name.lower()).split()


def _slug(text: str) -> str:
    return re.sub(r"\W+", "-", text.lower()).strip("-")[:60]


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
