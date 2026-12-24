"""What looks wrong or unfinished in the family tree, for Cleanup → Family tree: someone who is their own ancestor,
someone with one parent entered, or more than two, brothers and sisters with none, dates that can't be right, photos
that don't fit the dates (someone named in a photo taken before they were born, or years after they died), one person
perhaps entered twice, parents with no sex set (family tree programs file children under a father and a mother), a
child's parents not entered as partners, and someone with two current partners.

A date known only as before, after, between or about a time is checked as all it may mean (events.span): it is wrong
here only when none of that can be right.

Each problem has a key that stays the same while it lasts, so one that is right after all (a parent nobody knows)
can be marked fine and is not listed again. A photo problem's key holds how many photos it is about: marked fine, it
comes back if more such photos are named.

A family member sees the problems of their part of the tree, as they see it, but only those the whole tree has too:
their part leaves out the links to people outside it, which would make a stepchild whose father is on the other side
of the family a child with only one parent."""
import json
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from itertools import combinations
from urllib.parse import urlencode

from lineagebox import events, family, settings
from lineagebox.catalog import VISIBLE

OK_KEY = "family_checks_ok"  # settings: the keys of problems marked fine as they are

# kind -> (heading, what it is and how to put it right)
KINDS = {
    "loop": ("Their own ancestor", "Going up from them through their parents comes back to them, which can't be: one "
             "of the parent links is wrong (two people merged who were a parent and a child, say). Remove it on their "
             "page."),
    "one_parent": ("Only one parent", "One parent is entered. Link the other if they are in the catalog (one of the "
                   "parent's partners, or anyone by name); mark it fine if they are unknown."),
    "more_parents": ("More than two parents", "More than two are entered as parents by birth, as after two entries of "
                     "one person were merged. If one of the parents is here twice, merge those two as well (Merge "
                     "into, on the page of the one to go); if one adopted or fostered the child, or isn't their "
                     "parent, say so on the child's page."),
    "no_parents": ("Brothers and sisters with no parents", "Entered as siblings, with no parent by birth for any of "
                   "them. A parent added to one of them is everyone's."),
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
    "two_partners": ("Two current partners", "Entered as together with more than one person living, as after two "
                     "entries of one person were merged. Mark the one they parted from as former, or merge the two if "
                     "they are one person."),
}
YOUNGEST_PARENT, OLDEST_PARENT = 12, 70  # by birth; an adoptive or foster parent can be any age
TWICE_YEARS = 3  # born further apart than this, two of one name are two people (a birth year read or typed wrong by one
                 # or two is still one person)
_AFTER_DEATH_OK = {"BURI", "CREM", "PROB", "WILL", "EVEN"}  # EVEN: a memorial, an obituary
# an event in the middle of a sentence ("lived in Salem in 1920, after dying in 1910"), where its label can't be
_SAID = {"OCCU": "worked", "NATI": "had a nationality", "RELI": "had a religion", "TITL": "had a title",
         "MILI": "in military service"}
_COUPLES = ("MARR", "DIV", "ENGA")  # what a child can't do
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
    return [*_loops(g), *_parents(g), *_partners(g), *_dates(con, g), *_photos(con, g), *_twice(con, g), *_no_sex(g)]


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


@dataclass(frozen=True)
class _When:
    """A stored date as the checks compare it: the first and last year it may mean (None: open)."""
    first: int | None
    last: int | None
    year: int                # the year written
    words: str               # "in 1950", "before 1950"
    exact: bool

    @property
    def said(self) -> str:
        """"1950", or "before 1950"."""
        return str(self.year) if self.exact else self.words


def _when(gedcom: str | None, sort: str) -> _When:
    first, last = events.span(gedcom, sort)
    exact, year = first == last, int(sort[:4])
    return _When(first and int(first[:4]), last and int(last[:4]), year,
                 f"in {year}" if exact else events.show_date(gedcom), exact)


def _event_words(tag: str, place: str | None) -> str:
    """What an event is called in the middle of a sentence: "married", "graduated", "lived in Salem"."""
    if tag == "RESI":
        return f"lived in {place.split(',')[0]}" if place else "had a home"
    label = {**events.COUPLE_EVENTS, **events.PERSON_EVENTS}.get(tag, "an event")
    return _SAID.get(tag) or label[0].lower() + label[1:]


def _parents(g: family.Graph) -> list[Issue]:
    out, seen, unpartnered = [], set(), defaultdict(list)
    for child in g.parents:
        all_entered = {p for p in g.effective_parents.get(child, ()) if p > 0}  # for a brother or sister of theirs too
        for kind in ("birth", "adopted"):  # two of each; foster parents come and go
            entered = {p for p in all_entered if g.how(child, p) == kind}
            if len(entered) == 1:
                (parent,) = entered
                if kind == "adopted" and any(q in g.partners.get(parent, {}) for q in all_entered):
                    continue  # adopted by the partner, now or before, of a parent by birth: nobody is missing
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
            elif kind == "birth" and entered:
                those = sorted(entered, key=g.name)
                out.append(Issue("more_parents", f"more_parents:{child}", [child, *those],
                                 f"{g.name(child)}: {_and([g.name(p) for p in those])} are all entered"))
    for (a, b), children in unpartnered.items():
        out.append(Issue("not_partners", f"not_partners:{a}:{b}", [a, b], f"{g.name(a)} and {g.name(b)}, parents of "
                         + _and(sorted(map(g.name, children)))))
    for p, group in g.by_word.items():  # siblings by word with none entered, by birth, for any of them
        if p in seen or len(group) < 2 or any(g.birth_parents(c) for c in group):
            continue
        group = sorted(group, key=g.name)
        seen |= set(group)
        out.append(Issue("no_parents", f"no_parents:{min(group)}", group, _and([g.name(c) for c in group])))
    return out


def _partners(g: family.Graph) -> list[Issue]:
    """Someone living with two current partners living: adding one asks to mark the other as former first
    (family.add_partner), but two entries merged into one may each have had one."""
    living = lambda p: p in g.people and not g.people[p]["deceased"]  # noqa: E731
    out = []
    for p in filter(living, g.partners):
        now = sorted((q for q, (current, _) in g.partners[p].items() if current and living(q)), key=g.name)
        if len(now) > 1:
            out.append(Issue("two_partners", f"two_partners:{p}", [p, *now],
                             f"{g.name(p)}: {_and([g.name(q) for q in now])}"))
    return out


def _dates(con: sqlite3.Connection, g: family.Graph) -> list[Issue]:
    lives = defaultdict(dict)  # person -> {tag: when}, the first of each
    told = defaultdict(list)   # person -> [(tag, what it is in words, when)] of all their events, a couple's too
    for r in con.execute("""SELECT person_id, couple_a, couple_b, tag, place, date, sort_date FROM event
                            WHERE sort_date IS NOT NULL ORDER BY person_id IS NULL, id"""):
        when, words = _when(r["date"], r["sort_date"]), _event_words(r["tag"], r["place"])
        if r["person_id"] is not None:
            lives[r["person_id"]].setdefault(r["tag"], when)
        for pid in (r["person_id"], r["couple_a"], r["couple_b"]):
            if pid is not None:
                told[pid].append((r["tag"], words, when))

    def years(young: _When, old: _When) -> tuple[int | None, int | None]:
        """How many years after old young is, at least and at most (None: no telling)."""
        return (young.first - old.last if young.first is not None and old.last is not None else None,
                young.last - old.first if young.last is not None and old.first is not None else None)

    out = []
    for pid in g.people:
        born, died = lives[pid].get("BIRT"), lives[pid].get("DEAT")
        said = []
        if born and died and (most := years(died, born)[1]) is not None and most < 0:
            said.append(f"died {died.words}, before being born {born.words}")
        for parent in sorted(g.parents.get(pid, ())) if born else ():
            p_born, p_died = lives[parent].get("BIRT"), lives[parent].get("DEAT")
            by_birth = g.how(pid, parent) == "birth"
            if p_born:
                least, most = years(born, p_born)
                sure = born.exact and p_born.exact
                if most is not None and most < (YOUNGEST_PARENT if by_birth else 0):
                    said.append(f"born {born.words}, when {g.name(parent)} (born {p_born.said}) was "
                                + ("not yet born" if most < 0 else f"{most}" if sure else f"at most {most}"))
                elif least is not None and by_birth and least > OLDEST_PARENT:
                    said.append(f"born {born.words}, when {g.name(parent)} was " + ("" if sure else "at least ")
                                + f"{least}")
            if p_died and (since := years(born, p_died)[0]) is not None and since > 1:
                said.append(f"born {born.words}, after {g.name(parent)} died {p_died.words}")
        for tag, words, when in told[pid]:
            if died and tag not in _AFTER_DEATH_OK and (years(when, died)[0] or 0) > 0:
                said.append(f"{words} {when.words}, after dying {died.words}")
            elif born and tag in _COUPLES and (most := years(when, born)[1]) is not None and most < YOUNGEST_PARENT:
                said.append(f"{words} {when.words}, at {most}" + ("" if born.exact and when.exact else " at most"))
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
    births, deaths = {}, {}
    born_from, died_by = {}, {}  # event -> its first day, not born before then; its last, not alive after
    for e in con.execute("""SELECT id, person_id, tag, date, sort_date FROM event WHERE tag IN ('BIRT', 'DEAT')
                            AND person_id IS NOT NULL AND sort_date IS NOT NULL ORDER BY sort_date DESC"""):
        first, last = events.span(e["date"], e["sort_date"])
        (births if e["tag"] == "BIRT" else deaths)[e["person_id"]] = _when(e["date"], e["sort_date"])
        if e["tag"] == "BIRT" and first:
            born_from[e["id"]] = first
        elif e["tag"] == "DEAT" and last:
            died_by[e["id"]] = last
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
        born AS (SELECT e.person_id, min(j.value) AS d FROM json_each(?) j JOIN event e ON e.id = CAST(j.key AS INTEGER)
                 GROUP BY e.person_id),
        died AS (SELECT e.person_id, min(j.value) AS d FROM json_each(?) j JOIN event e ON e.id = CAST(j.key AS INTEGER)
                 GROUP BY e.person_id),
        marked AS (
            SELECT d.*,
                   CASE WHEN b.d IS NULL THEN 0 WHEN d.guessed THEN substr(d.latest, 1, 4) < substr(b.d, 1, 4)
                        ELSE substr(d.latest, 1, length(b.d)) < b.d END AS early,
                   coalesce(CAST(substr(d.earliest, 1, 4) AS INTEGER) > CAST(substr(x.d, 1, 4) AS INTEGER) + ?, 0)
                       AS late
            FROM dated d LEFT JOIN born b ON b.person_id = d.person_id LEFT JOIN died x ON x.person_id = d.person_id)
        SELECT person_id, min(substr(latest, 1, 4)) AS first,
               sum(early) AS early, min(CASE WHEN early THEN substr(latest, 1, 4) END) AS early_from,
               max(CASE WHEN early THEN substr(latest, 1, 4) END) AS early_to,
               sum(late) AS late, min(CASE WHEN late THEN substr(earliest, 1, 4) END) AS late_from,
               max(CASE WHEN late THEN substr(earliest, 1, 4) END) AS late_to
        FROM marked GROUP BY person_id""", (json.dumps(born_from), json.dumps(died_by), LONG_AFTER)).fetchall()
    out = []
    for r in rows:
        pid = r["person_id"]
        if pid not in g.people:
            continue
        name, see = g.name(pid), lambda **f: "/search?" + urlencode({"people": pid, **f, "sort": "oldest"})
        if r["early"]:
            out.append(Issue("photos", f"photos:{pid}:before:{r['early']}", [pid],
                             f"{name}: in {_count(r['early'])} from {_span(r['early_from'], r['early_to'])}, before "
                             f"being born {births[pid].words}", href=see(to=f"{births[pid].first:04d}"),
                             what=f"photos:{pid}:before"))
        if r["late"]:
            out.append(Issue("photos", f"photos:{pid}:after:{r['late']}", [pid],
                             f"{name}: in {_count(r['late'])} from {_span(r['late_from'], r['late_to'])}, years after "
                             f"dying {deaths[pid].words}", href=see(**{"from": r["late_from"]}),
                             what=f"photos:{pid}:after"))
        if pid not in births and r["first"]:
            for parent in sorted(g.birth_parents(pid)):
                if (p_born := births.get(parent)) and p_born.first and int(r["first"]) < p_born.first:
                    out.append(Issue("photos", f"photos:{pid}:parent:{parent}", [pid, parent],
                                     f"{name}: in a photo from {r['first']}, before {g.name(parent)} (a parent) was "
                                     f"born {p_born.words}", href=see(to=f"{p_born.first:04d}")))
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
    known, born, died_by = set(), {}, {}  # whose dates say anything; born from and to; dead by
    for pid, tag, gedcom, sort in con.execute("""SELECT person_id, tag, date, sort_date FROM event
                                                 WHERE person_id IS NOT NULL AND sort_date IS NOT NULL
                                                   AND tag IN ('BIRT', 'DEAT', 'BURI')"""):
        first, last = (y and int(y[:4]) for y in events.span(gedcom, sort, 0))  # TWICE_YEARS allows for an "about"
        known.add(pid)
        if tag == "BIRT":
            born[pid] = (first or 0, last or 9999)
        elif last:  # died, or was buried: by then at the latest
            died_by[pid] = min(last, died_by.get(pid, last))

    def apart(a: int, b: int) -> bool:
        x, y = born.get(a, (0, 9999)), born.get(b, (0, 9999))
        if x[0] - y[1] > TWICE_YEARS or y[0] - x[1] > TWICE_YEARS:
            return True
        if died_by.get(a, 9999) < y[0] or died_by.get(b, 9999) < x[0]:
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
        if not kin(a) and a not in known:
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
