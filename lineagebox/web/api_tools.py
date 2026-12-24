"""What an app can do through the API (/api/v1, docs/api.md) and the MCP endpoint (/mcp): one list of tools, each with
what it takes (a JSON schema), whether it changes anything (a token that may only look can't use those), whether it
is for admins only, and its address in the API. routes/api.py makes both from this list, so the two never differ.

Each tool does what the site's own pages do, through the same functions and with the same checks: a member sees and
changes only their part of the family (their connection holds nothing else, and every id they send is checked
against it), each change is written on the writer and kept on Cleanup → Recent changes with an Undo (all but an import
brought in, files put in the library and a tree problem marked fine: the tools say so), and only admins do what only
admins do (folders, imports, merges, backups). GEDCOM can't carry everything a family history holds: the papers and
their pages' words, who is on which page, the files themselves; so the tools reach those too."""
import base64
import dataclasses
import inspect
import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Callable

from fastapi import HTTPException, Request
from starlette.concurrency import run_in_threadpool

from lineagebox import (__version__, accounts, backup, catalog, changes, clock, documents, errors, events, family,
                        family_check, gedcom_checks, gedcom_import, historical, moments, paper_cards, paper_search, people,
                        progress, scan, search, settings, uploads)
from lineagebox.catalog import VISIBLE
from lineagebox.ingest import STAGE_INGEST
from lineagebox.web.common import (added_by, document_spec, family_spec, images_or_404, merge_spec,
                                   paper_people_spec, paper_spec, people_or_404, seen_people, uploads_root, within)
from lineagebox.web.deps import writer_for

DOCS = "https://github.com/mutilator/LineageBox/blob/main/docs/api.md"
MOST_LISTED = 500  # the most rows a list answers with at once
NOTES_AT_ONCE = 20_000  # characters of someone's notes in one answer: an imported tree's can be far longer
NOTES_MOST = 1_000_000  # and the most they may be, as on the person's page (common.StoryBody)


class Invalid(errors.Problem):
    """What an app sent doesn't fit what the tool takes."""


class Call:
    """One tool's call: the request, the Site, who is asking (v), the catalog as they may see it (c), and where their
    changes go (w: deps.writer's rule, opened when first wanted)."""

    def __init__(self, request: Request, s, v, c, grant: dict | None):
        self.request, self.s, self.v, self.c, self.grant = request, s, v, c, grant
        self._w = None

    @property
    def w(self):
        if self._w is None:
            self._w = writer_for(self.s, self.c, self.v)
        return self._w

    def refused(self) -> None:
        """The tool raised: what it had half done goes. An admin's changes are on c, which the next call of a batch goes
        on with (and would keep them, with no Undo). A member's c is never written, nor rolled back: what they may see
        is laid over it in its open transaction (access.scope), and would go with it."""
        if self.v.admin:
            self.c.rollback()
        elif self._w is not None:
            self._w.rollback()

    def close(self) -> None:
        if self._w is not None and self._w is not self.c:
            self._w.close()


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    method: str          # GET or POST, in the API
    path: str            # its address in the API, with {its ids}
    run: Callable
    description: str
    properties: dict
    required: tuple
    write: bool          # changes something: refused to a token that may only look
    admin: bool          # for admins only: members (and the API's answer to them) don't know it is there
    destructive: bool    # takes something away (still undoable on Recent changes), or can't be undone (apply_import)

    @property
    def schema(self) -> dict:
        return {"type": "object", "properties": self.properties, "required": list(self.required),
                "additionalProperties": False}


TOOLS: dict[str, Tool] = {}


def tool(method: str, address: str, label: str, /, *, write: bool = False, admin: bool = False,
         destructive: bool = False, required: tuple = (), **properties):
    """A tool: its API method and address, its title, and what it takes (each a JSON schema, by name: positional-only
    above, so a tool may take a path or a title of its own)."""
    def register(fn):
        TOOLS[fn.__name__] = Tool(fn.__name__, label, method, address, fn, inspect.getdoc(fn) or "", properties,
                                  tuple(required), write, admin, destructive)
        return fn
    return register


def text(about: str, most: int = 200, **more) -> dict:
    return {"type": "string", "maxLength": most, "description": about, **more}


def number(about: str, **more) -> dict:
    return {"type": "integer", "description": about, **more}


def flag(about: str) -> dict:
    return {"type": "boolean", "description": about}


def offset_of(what: str) -> dict:
    return number(f"How many {what} to skip, to go on after an answer that didn't hold them all (its next_offset)",
                  minimum=0)


def numbers(about: str, most: int = 500) -> dict:
    return {"type": "array", "items": {"type": "integer"}, "maxItems": most, "description": about}


def fit(schema: dict, value, name: str = "it"):
    """value as the schema takes it, or Invalid saying what is wrong. Lenient where an address can't say better: a
    number or a yes sent as words ("12", "true") is taken. Nothing given (null) is the same as left out."""
    kind = schema.get("type")
    if kind == "integer":
        if isinstance(value, str) and re.fullmatch(r"-?\d{1,18}", value.strip()):
            value = int(value)
        if not isinstance(value, int) or isinstance(value, bool):
            raise Invalid(f"{name} should be a whole number.")
        if value < schema.get("minimum", -2**63):
            raise Invalid(f"{name} should be at least {schema.get('minimum', -2**63)}.")
        if value > 2**63 - 1:  # more than SQLite holds
            raise Invalid(f"{name} is too large a number.")
        return value
    if kind == "boolean":
        if isinstance(value, str) and value.lower() in ("1", "true", "yes", "0", "false", "no"):
            value = value.lower() in ("1", "true", "yes")
        if not isinstance(value, bool):
            raise Invalid(f"{name} should be true or false.")
        return value
    if kind == "string":
        if not isinstance(value, str):
            raise Invalid(f"{name} should be text.")
        if len(value) > schema.get("maxLength", 1000):
            raise Invalid(f"{name} is too long: at most {schema.get('maxLength', 1000):,} characters.")
        if "enum" in schema and value not in schema["enum"]:
            raise Invalid(f"{name} should be one of: {', '.join(schema['enum'])}.")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:  # half of a character (\ud83d with no second half): it can't be stored or sent back
            raise Invalid(f"{name} has a broken character in it.") from None
        return value
    if kind == "array":
        if not isinstance(value, list):
            raise Invalid(f"{name} should be a list.")
        if len(value) > schema.get("maxItems", 1000):
            raise Invalid(f"{name} is too long: at most {schema.get('maxItems', 1000):,} at once.")
        return [fit(schema["items"], x, f"{name}[{i}]") for i, x in enumerate(value)]
    if kind == "object":
        if not isinstance(value, dict):
            raise Invalid(f"{name} should be an object.")
        props = schema.get("properties")
        if props is None:  # any keys (an import's choices): each value as additionalProperties says
            if len(value) > schema.get("maxProperties", 20000):
                raise Invalid(f"{name} has too many at once.")
            each = schema.get("additionalProperties", {"type": "string", "maxLength": 200})
            return {str(k)[:200]: fit(each, x, f"{name}.{k}") for k, x in value.items() if x is not None}
        unknown = sorted(set(value) - set(props))
        if unknown:
            raise Invalid(f"Unknown: {', '.join(unknown)}." if name == "it" else f"{name}: unknown {', '.join(unknown)}.")
        missing = [k for k in schema.get("required", ()) if value.get(k) is None]
        if missing:
            raise Invalid(f"Missing: {', '.join(missing)}." if name == "it" else f"{name}: {', '.join(missing)} missing.")
        return {k: fit(props[k], x, k) for k, x in value.items() if x is not None}
    return value


def _part(found: list, limit: int | None, offset: int = 0) -> tuple[list, int | None]:
    """The part of a list an answer holds, from offset, at most limit (None: all the rest), and the offset to ask for to
    go on (next_offset: None at the end). An answer that doesn't hold everything says so, so that an assistant doesn't
    take the part for the whole."""
    if limit is None:
        return found[offset:], None
    end = offset + min(limit, MOST_LISTED)
    return found[offset:end], end if end < len(found) else None


async def run(t: Tool, call: Call, args: dict, **extra):
    """The tool's answer for args (checked against its schema first): a dict, kept to JSON's kinds."""
    args = fit(t.schema, args)
    if t.write and (call.grant or {}).get("scope") != "write":
        raise HTTPException(403, "This app was let in to look only: to make changes, connect it again and pick "
                                 "Look and make changes.")
    try:
        if inspect.iscoroutinefunction(t.run):
            return await t.run(call, **args, **extra)
        return await run_in_threadpool(lambda: t.run(call, **args, **extra))
    except Exception:
        call.refused()
        raise


def _person(c, person_id: int) -> sqlite3.Row:
    row = catalog.person(c, person_id)
    if row is None:
        raise HTTPException(404, "No such person")
    return row


def _paper(c, paper_id: int) -> sqlite3.Row:
    row = historical.get(c, paper_id)
    if row is None or c.execute(f"SELECT 1 FROM image i WHERE i.id = ? AND {VISIBLE}", (paper_id,)).fetchone() is None:
        raise HTTPException(404, "No such document")
    return row


def _life(row) -> dict:
    return {"born": events.show_date(row["birth_date"]) if row["birth_date"] else "",
            "died": events.show_date(row["death_date"]) if row["death_date"] else ""}


def _kin(call: Call) -> dict[int, str]:
    """What each person is to the one asking (their person in the tree, or the one marked as me): kept a minute."""
    def work():
        ego = family.me(call.c)
        if ego is None:
            return {}
        return {p: ("you" if p == ego else k.label) for p, k in family.relations_to(family.load(call.c), ego).items()}
    return call.s.keep(call.v, ("api kin", call.v.me), 60, work)


# ---- who is asking --------------------------------------------------------------------------------------------------

@tool("GET", "/api/v1/me", "Who you are here")
def about(call: Call) -> dict:
    """Who the app acts as here (an account's email, admin or member, and who they are in the family tree), what its
    token may do (read: look only; write: look and make changes), this LineageBox's version, and how much it sees.
    Ask this first: a member sees only their part of the family, and some tools are for admins."""
    account = getattr(call.request.state, "account", None)
    c = call.c
    one = lambda sql: c.execute(sql).fetchone()[0]  # noqa: E731
    me = family.me(c)
    return {"lineagebox": __version__, "documentation": DOCS,
            "you": {"email": account["email"] if account else None,
                    "role": account["role"] if account else "house (no family accounts here: everyone at home)",
                    "person": {"id": me, "name": catalog.person(c, me)["name"]} if me is not None else None},
            "scope": (call.grant or {}).get("scope"),
            "sees": {"people": one("SELECT count(*) FROM person"),
                     "photos": one(f"SELECT count(*) FROM image i WHERE {VISIBLE} AND i.page_of IS NULL"),
                     "papers": one(f"SELECT count(*) FROM document d JOIN image i ON i.id = d.image_id WHERE {VISIBLE}")},
            "admin_tools": call.v.admin}


# ---- people ---------------------------------------------------------------------------------------------------------

@tool("GET", "/api/v1/people", "Find people",
      q=text("Words of their name (any of their names: birth, married, also known as)", 120),
      uid=text("Their UID, as a GEDCOM file gives it (_UID): someone an import brought in or matched", 100),
      limit=number("How many at most (25 unless said, at most 500)", minimum=1), offset=offset_of("people"))
def find_people(call: Call, q: str = "", uid: str = "", limit: int = 25, offset: int = 0) -> dict:
    """People in the family tree whose names have every word of q (birth, married and other names count), or the one
    with a GEDCOM UID. Each with their years and what they are to you. Namesakes are told apart by their years and
    family: get_person says more. found is how many there are, and next_offset where to go on when limit cut them."""
    c = call.c
    if uid:
        ids = [r[0] for r in c.execute("SELECT id FROM person WHERE uid = ? UNION SELECT person_id FROM external_id "
                                       "WHERE uid = ?", (uid, uid))]
    else:
        words = q.casefold().split()
        if not words:
            raise Invalid("Give q (words of a name) or uid.")
        names: dict[int, list[str]] = {}
        for pid, name in c.execute("SELECT id, name FROM person UNION ALL SELECT person_id, name FROM person_name"):
            names.setdefault(pid, []).append(name or "")
        ids = sorted(pid for pid, theirs in names.items()
                     if all(any(w in n.casefold() for n in theirs) for w in words))
    kin = _kin(call)
    rows = c.execute(f"""SELECT p.id, p.name, p.sex, p.uid, {paper_cards.LIFE} FROM person p
                         WHERE p.id IN (SELECT value FROM json_each(?))""", (json.dumps(ids),)).fetchall()
    rows.sort(key=lambda r: (r["id"] not in kin, r["name"].casefold(), r["birth_date"] or "9999"))
    shown, then = _part(rows, limit, offset)
    return {"found": len(rows), "next_offset": then, "people": [
        {"id": r["id"], "name": r["name"], "sex": r["sex"], **_life(r), "kin": kin.get(r["id"], ""), "uid": r["uid"]}
        for r in shown]}


@tool("GET", "/api/v1/people/{person_id}", "Someone's details", required=("person_id",),
      person_id=number("Their id (find_people)"),
      notes_from=number("Go on reading long notes from this character (notes_next of the answer before)", minimum=0))
def get_person(call: Call, person_id: int, notes_from: int = 0) -> dict:
    """Everything the tree holds about someone: their names (with how the name is split, given and surname) and other
    names, sex, life events (each with its id, date as GEDCOM writes it, place, what it says, and the papers cited
    for it), parents (and how they belong: birth, adopted, foster), partners, brothers and sisters, children, the
    papers they are on (and which pages), their life story and notes, and the UIDs other trees know them by. An answer
    holds at most 20,000 characters of the notes: notes_length is how many there are, and notes_next, when there are
    more, where to go on from (notes_from)."""
    c = call.c
    p = _person(c, person_id)
    g = family.load(c)
    links = family.links(g, person_id)
    name = lambda x: g.name(x) if x in g.people else "?"  # noqa: E731
    cited: dict[int, list[int]] = {}
    for event_id, paper_id in c.execute("""SELECT event_id, image_id FROM citation WHERE event_id IN
                                           (SELECT id FROM event WHERE person_id = :p OR :p IN (couple_a, couple_b))""",
                                        {"p": person_id}):
        cited.setdefault(event_id, []).append(paper_id)
    evts = [{"id": e["id"], "tag": e["tag"],
             "what": (events.PERSON_EVENTS if e["person_id"] is not None else events.COUPLE_EVENTS).get(e["tag"],
                                                                                                   e["tag"]),
             "type": e["type"] or "", "date": e["date"] or "", "shown": events.show_date(e["date"]),
             "place": e["place"] or "", "note": e["note"] or "", "with": e["partner"] or "",
             "papers": cited.get(e["id"], [])} for e in events.for_person(c, person_id)]
    papers = [{"paper_id": r["paper_id"], "title": r["title"], "role": r["role"], "state": r["state"],
               "pages": historical.page_list(r["pages"]) or None}
              for r in c.execute("""SELECT x.paper_id, x.role, x.state, x.pages, d.title FROM paper_person x
                                    JOIN document d ON d.image_id = x.paper_id
                                    WHERE x.person_id = ? AND x.state != 'not' ORDER BY d.title""", (person_id,))]
    faces = c.execute("""SELECT count(DISTINCT image_id) FROM (SELECT image_id FROM face WHERE person_id = :p
                         AND assigned_by IN ('user', 'auto') UNION SELECT image_id FROM image_person
                         WHERE person_id = :p)""", {"p": person_id}).fetchone()[0]
    notes = p["notes"] or ""
    notes_end = notes_from + NOTES_AT_ONCE
    return {"id": person_id, "name": p["name"], "given_name": p["given_name"] or "", "surname": p["surname"] or "",
            "name_type": p["name_type"] or "birth", "sex": p["sex"], "deceased": bool(p["deceased"]),
            "kin": _kin(call).get(person_id, ""), "uid": p["uid"],
            "other_uids": [r[0] for r in c.execute("SELECT uid FROM external_id WHERE person_id = ?", (person_id,))],
            "other_names": [{"id": r["id"], "name": r["name"], "type": r["type"]}
                            for r in events.other_names(c, person_id)],
            "events": evts,
            "parents": [{"id": x["id"], "name": name(x["id"]), "how": x["how"]} for x in links["parents"]],
            "partners": [{"id": x["id"], "name": name(x["id"]), "current": x["current"], "bond": x["bond"]}
                         for x in links["partners"]],
            "siblings": [{"id": x["id"], "name": name(x["id"]), "half": x["half"]} for x in links["siblings"]],
            "children": [{"id": x["id"], "name": name(x["id"]), "how": x["how"], "with": x["with"]}
                         for x in links["children"]],
            "papers": papers, "in_photos": faces,
            "biography": p["biography"] or "", "notes": notes[notes_from:notes_end], "notes_length": len(notes),
            "notes_next": notes_end if notes_end < len(notes) else None}


@tool("POST", "/api/v1/people", "Add someone", write=True, required=("name",),
      name=text("Their whole name as it is known (first names and surname)", 120),
      sex=text("male, female, or left out", 10, enum=["male", "female", ""]),
      given_name=text("Their first and middle names, when the name doesn't split at its last word", 120),
      surname=text("Their surname", 120),
      name_type=text("What the name is: birth (unless said) or married", 10, enum=["birth", "married", "aka"]),
      uid=text("Their UID in a family tree file (_UID): when an import matched them to someone else by mistake, the "
               "UID is taken from that person, so the file's people find this one", 100))
def add_person(call: Call, name: str, sex: str = "", given_name: str = "", surname: str = "",
               name_type: str = "birth", uid: str = "") -> dict:
    """Someone new in the family tree, even when someone else has the same name (namesakes are two people). Link them
    with link_family, give them life events with save_event (or move_event, from someone they were mistaken for)."""
    name = " ".join(name.split())
    if not name:
        raise Invalid("Give a name.")
    w, v = call.w, call.v
    uid = uid.strip()
    if uid:
        if (owner := call.c.execute("SELECT id FROM person WHERE uid = ?", (uid,)).fetchone()) is not None:
            raise HTTPException(409, f"Person {owner[0]} has that UID as their own.")
        was = call.c.execute("SELECT person_id FROM external_id WHERE uid = ?", (uid,)).fetchone()
        if w.execute("SELECT 1 FROM person WHERE uid = ?", (uid,)).fetchone() or (
                was is None and w.execute("SELECT 1 FROM external_id WHERE uid = ?", (uid,)).fetchone()):
            raise HTTPException(409, "Someone outside your part of the family has that UID.")
    family_of = family_spec(v, was[0] if uid and was else None)
    with changes.tracking(w, v, "person", f"Added {name}",  # and the UID, for Undo to give back
                          lambda new: [*family_of(new), ("external_id", "uid = ?", (uid,))]) as kept:
        given, last = events.split_name(name)
        if uid:
            w.execute("DELETE FROM external_id WHERE uid = ?", (uid,))
        pid = w.execute("""INSERT INTO person(name, uid, given_name, surname, name_type, added_by)
                           VALUES (?, ?, ?, ?, 'birth', ?)""",
                        (name, uid or events.new_uid(), given, last, added_by(v))).lastrowid
        if given_name or surname or name_type != "birth":
            events.set_name_parts(w, pid, given_name or given or "", surname or last or "", name_type)
        if sex:
            family.set_sex(w, pid, sex)
    return {"person_id": pid, "undo": kept.id}


def _cut_short(old: str, new: str) -> bool:
    """Whether new is someone's notes (old) as far as get_person first shows them, whatever was changed in them, sent
    back as all of them: the last words shown are there, and neither what comes next nor the end (no more often than
    in the part shown: sources are often written alike)."""
    flat = lambda t: " ".join(t.split())  # noqa: E731 (line breaks don't always come back as they were)
    shown, rest, new = flat(old[:NOTES_AT_ONCE]), flat(old[NOTES_AT_ONCE:]), flat(new)
    return bool(rest) and shown[-200:] in new and not any(new.count(x) > shown.count(x) for x in (rest[:200], rest[-200:]))


@tool("POST", "/api/v1/people/{person_id}", "Change someone's name or details", write=True, required=("person_id",),
      person_id=number("Their id"),
      name=text("Their whole name, as shown (never merges them with a namesake). A new one is split into given names and "
                "surname at its last word, unless they are given too", 120),
      given_name=text("Their first and middle names", 120), surname=text("Their surname", 120),
      name_type=text("What their name is", 10, enum=["birth", "married", "aka"]),
      sex=text("male, female, or empty for not known", 10, enum=["male", "female", ""]),
      biography=text("Their life story, as the family tells it (empty takes it away)", 20000),
      notes=text("Notes: where facts came from, what is still to find. All of them, in place of those there (empty takes "
                 "them away): to add to them, use add_to_notes", NOTES_MOST),
      add_to_notes=text("Put after the notes there, on a line of its own: a source, something still to find", 100000))
def update_person(call: Call, person_id: int, name: str | None = None, given_name: str | None = None,
                  surname: str | None = None, name_type: str | None = None, sex: str | None = None,
                  biography: str | None = None, notes: str | None = None, add_to_notes: str = "") -> dict:
    """Change what is given and leave the rest: their name, how it splits into given names and surname (a married
    name's surname is their husband's or wife's), sex, life story, notes (add_to_notes adds to them)."""
    c, w, v = call.c, call.w, call.v
    p = _person(c, person_id)
    if notes is not None and _cut_short(p["notes"] or "", notes):
        raise Invalid(f"{p['name']}'s notes go on after the part you sent back, which would be lost. Use add_to_notes to "
                      "add to them, or read the rest first (get_person: notes_next). To leave the rest out all the same, "
                      "clear them first (notes empty).")
    with changes.tracking(w, v, "person", f"Changed {p['name']}'s details", family_spec(v, person_id)) as kept:
        if name is not None and " ".join(name.split()) != p["name"]:  # sent back as it is, its split stays too
            people.rename(w, person_id, name, merge_same=False)
        if given_name is not None or surname is not None or name_type is not None:
            now = catalog.person(w, person_id)
            events.set_name_parts(w, person_id, now["given_name"] or "" if given_name is None else given_name,
                                  now["surname"] or "" if surname is None else surname,
                                  name_type or now["name_type"] or "birth")
        if sex is not None:
            family.set_sex(w, person_id, sex or None)
        for column, value in (("biography", biography), ("notes", notes)):
            if value is not None:
                w.execute(f"UPDATE person SET {column} = ? WHERE id = ?",
                          (value.replace("\r\n", "\n").strip() or None, person_id))
        if more := add_to_notes.replace("\r\n", "\n").strip():  # put on by the catalog: two sent at once are both kept
            w.execute("""UPDATE person SET notes = CASE WHEN trim(coalesce(notes, ''), :blank) = '' THEN :more
                                                        ELSE rtrim(notes, :blank) || char(10) || :more END
                         WHERE id = :id""", {"more": more, "blank": " \t\r\n", "id": person_id})
            if w.execute("SELECT length(notes) FROM person WHERE id = ?", (person_id,)).fetchone()[0] > NOTES_MOST:
                raise Invalid(f"{p['name']}'s notes would be too long: at most {NOTES_MOST:,} characters.")
    return {"person_id": person_id, "undo": kept.id}


@tool("POST", "/api/v1/people/{person_id}/names", "Give someone another name", write=True,
      required=("person_id", "name", "type"), person_id=number("Their id"),
      name=text("The whole name, first names too (\"Mary Ann Smith\", not \"Smith\")", 120),
      type=text("What it is", 10, enum=list(events.NAME_TYPES)))
def add_name(call: Call, person_id: int, name: str, type: str) -> dict:  # noqa: A002 (the API's word)
    """Another name someone was known by: their birth name (for a married woman known by her married name), a married
    name, a nickname, or one they were also known as. Names are kept whole."""
    c, w, v = call.c, call.w, call.v
    p = _person(c, person_id)
    with changes.tracking(w, v, "person", f"Gave {p['name']} another name, {' '.join(name.split())}",
                          family_spec(v, person_id)) as kept:
        events.add_name(w, person_id, name, type)
    row = w.execute("SELECT id FROM person_name WHERE person_id = ? AND name = ? AND type = ? ORDER BY id DESC",
                    (person_id, " ".join(name.split()), type)).fetchone()
    return {"name_id": row[0] if row else None, "undo": kept.id}


@tool("POST", "/api/v1/names/{name_id}/remove", "Take off another name", write=True, destructive=True,
      required=("name_id",), name_id=number("The name's id (get_person: other_names)"))
def remove_name(call: Call, name_id: int) -> dict:
    """Take one of someone's other names off."""
    row = call.c.execute("SELECT person_id FROM person_name WHERE id = ?", (name_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "No such name")
    w = call.w
    with changes.tracking(w, call.v, "person", "Took off another name", family_spec(call.v, row[0])) as kept:
        w.execute("DELETE FROM person_name WHERE id = ?", (name_id,))
    return {"undo": kept.id}


@tool("POST", "/api/v1/people/{person_id}/merge", "Make two people one", write=True, admin=True, destructive=True,
      required=("person_id", "into"), person_id=number("The one that goes"),
      into=number("The one that stays: they get the other's faces, photos, names, events, family and papers"))
def merge_people(call: Call, person_id: int, into: int) -> dict:
    """Two people in the tree who are one (entered twice, or brought in twice by imports): person_id goes, and
    everything about them goes to into. Their UID is kept as one of into's, so a file that names them again finds
    into."""
    c = call.c
    a, b = _person(c, person_id), _person(c, into)
    if person_id == into:
        raise Invalid("Pick someone else to merge into.")
    with changes.tracking(c, call.v, "person", f"Merged {a['name']} into {b['name']}",
                          merge_spec(c, call.v, person_id, into)) as kept:
        people.merge(c, person_id, into)
    return {"person_id": into, "undo": kept.id}


@tool("POST", "/api/v1/people/{person_id}/remove", "Take someone out", write=True, admin=True, destructive=True,
      required=("person_id",), person_id=number("Their id"))
def remove_person(call: Call, person_id: int) -> dict:
    """Someone added by mistake, out of the catalog: their family links, events and names go with them, and faces
    named as them are unnamed again. Someone with an account or recorded stories can't be (merge them instead)."""
    c = call.c
    p = _person(c, person_id)
    with changes.tracking(c, call.v, "person", f"Removed {p['name']}", merge_spec(c, call.v, person_id)) as kept:
        people.remove(c, person_id)
    return {"undo": kept.id}


# ---- life events ----------------------------------------------------------------------------------------------------

EVENT_TAGS = sorted({*events.PERSON_EVENTS, *events.COUPLE_EVENTS})


@tool("POST", "/api/v1/people/{person_id}/events", "Add or change a life event", write=True,
      required=("person_id", "tag"), person_id=number("Whose event"),
      id=number("The event's id, to change it (left out: a new one; a second birth, death, burial or cremation changes "
                "the first)"),
      tag=text("Its GEDCOM tag: BIRT, DEAT, BURI, MARR, IMMI, NATU, MILI, OCCU, RESI, EDUC, GRAD, EVEN..."
               " (EVEN with type for anything else)", 4, enum=EVENT_TAGS),
      type=text("What kind it is, for EVEN (\"Office\", \"Land\"), or an occupation's name (this, date, place and note: "
                "left out, they stay as they are; empty, they are cleared)", 80),
      date=text("When, as GEDCOM or in words: \"12 MAR 1851\", \"ABT 1790\", \"BET 1850 AND 1855\", \"June 1923\"", 80),
      place=text("Where: \"Hinckley, DeKalb, Illinois, USA\"", 200),
      note=text("What it says: \"elected constable of York Township\"", 2000),
      partner_id=number("For a couple's event (MARR, DIV, ENGA...): who with; they must be partners already (left out "
                        "for an event of theirs: the same couple)"),
      paper_id=number("A paper that tells it, cited for it (a document's id)"))
def save_event(call: Call, person_id: int, tag: str, id: int | None = None, type: str | None = None,  # noqa: A002
               date: str | None = None, place: str | None = None, note: str | None = None,
               partner_id: int | None = None, paper_id: int | None = None) -> dict:
    """A life event, as GEDCOM has them: born, died, married, came to a new country, served, held an office, owned
    land... The Historical page's moments come from these. Changing one that is there (by its id, or a second birth or
    death) changes only what is given: what is left out stays as it is, and an empty text clears it. Cite the paper that
    tells it with paper_id (or cite_paper, which changes nothing else)."""
    c, w, v = call.c, call.w, call.v
    p = _person(c, person_id)
    one = lambda con: con.execute("SELECT * FROM event WHERE person_id = ? AND tag = ?",  # noqa: E731
                                  (person_id, tag)).fetchone() if tag in events.ONE_EACH else None

    def there(con):
        """The event there already, which this changes: the one with the id, or their birth when this is a birth."""
        return one(con) if id is None else con.execute("SELECT * FROM event WHERE id = ?", (id,)).fetchone()
    was = there(c)
    if id is not None:
        if was is None or person_id not in (was["person_id"], was["couple_a"], was["couple_b"]):
            raise HTTPException(404, "No such event")
        if was["tag"] != tag and (other := one(c)) is not None:
            raise HTTPException(409, f"{p['name']} has a {events.PERSON_EVENTS[tag].lower()} event already "
                                     f"({other['id']}): change that one, or delete one of the two first.")
    people_or_404(c, partner_id)
    couple = None
    if tag in events.COUPLE_EVENTS:
        if partner_id is not None:
            couple = (person_id, partner_id)
        elif was is not None and was["person_id"] is None:  # not said again who with: the couple it is
            couple = (was["couple_a"], was["couple_b"])
        elif tag not in events.PERSON_EVENTS:
            raise Invalid("Say who with (partner_id).")
    if paper_id is not None:
        _paper(c, paper_id)
    before = (was["couple_a"], was["couple_b"]) if was is not None else ()
    with changes.tracking(w, v, "person", f"Saved a life event of {p['name']}",
                          family_spec(v, person_id, partner_id, *before)) as kept:
        w.execute("BEGIN IMMEDIATE")  # what is left out stays as it is now: another change may just have been saved
        if (was := there(w)) is None and id is not None:
            raise HTTPException(404, "No such event")
        if was is not None and date == was["date"]:  # sent back as it was read: an import's may be one save can't read
            date = None
        given = {"type": type, "date": date, "place": place, "note": note}
        kind = was["type"] if was is not None and type is None else type
        if was is not None and tag == was["tag"] and partner_id is None and not any(
                x is not None for x in given.values()):
            event_id = was["id"]  # only cited
        else:
            event_id = events.save(w, was["id"] if was is not None else None, tag=tag,
                                   person_id=None if couple else person_id, couple=couple, date_text=date or "",
                                   place=place or "", kind=kind or "", note=note or "")
            if was is not None:  # exactly as it was: an import's dates and long notes are more than save would take
                stays = {k: was[k] for k, x in given.items() if x is None}
                if "date" in stays:
                    stays["sort_date"] = was["sort_date"]
                if stays:
                    w.execute(f"UPDATE event SET {', '.join(f'{k} = ?' for k in stays)} WHERE id = ?",
                              (*stays.values(), event_id))
                if couple is None or was["person_id"] is not None:
                    events.sync_person(w, person_id)  # their birth date goes by it
        if paper_id is not None:
            documents.cite(w, paper_id, f"e:{event_id}")
    return {"event_id": event_id, "undo": kept.id}


@tool("POST", "/api/v1/events/{event_id}/remove", "Delete a life event", write=True, destructive=True,
      required=("event_id",), event_id=number("The event's id (get_person: events)"))
def delete_event(call: Call, event_id: int) -> dict:
    """Delete one life event."""
    e = call.c.execute("SELECT person_id, couple_a, couple_b FROM event WHERE id = ?", (event_id,)).fetchone()
    if e is None:
        raise HTTPException(404, "No such event")
    w = call.w
    with changes.tracking(w, call.v, "person", "Deleted a life event", family_spec(call.v, *e)) as kept:
        events.delete(w, event_id)
    return {"undo": kept.id}


@tool("POST", "/api/v1/events/{event_id}/move", "Move a life event to someone else", write=True,
      required=("event_id", "to"), event_id=number("The event's id (get_person: events)"),
      to=number("Whose it is: the person it belongs to"))
def move_event(call: Call, event_id: int, to: int) -> dict:
    """A life event that is someone else's: given to them with its date, place, words and the papers cited for it.
    For people mistaken for each other (an import's wrong match). A couple's event stays the couple's."""
    c, w, v = call.c, call.w, call.v
    e = c.execute("SELECT * FROM event WHERE id = ?", (event_id,)).fetchone()
    if e is None:
        raise HTTPException(404, "No such event")
    if e["person_id"] is None:
        raise Invalid("A couple's event goes with the couple: link the right partners instead.")
    target = _person(c, to)
    if e["tag"] in events.ONE_EACH and c.execute("SELECT 1 FROM event WHERE person_id = ? AND tag = ?",
                                                (to, e["tag"])).fetchone():
        raise HTTPException(409, f"{target['name']} has a {events.PERSON_EVENTS[e['tag']].lower()} event already: "
                                 "delete one of the two first.")
    with changes.tracking(w, v, "person", f"Moved a life event to {target['name']}",
                          family_spec(v, e["person_id"], to)) as kept:
        w.execute("UPDATE event SET person_id = ? WHERE id = ?", (to, event_id))
        events.sync_person(w, e["person_id"])
        events.sync_person(w, to)
    return {"event_id": event_id, "undo": kept.id}


# ---- family links ---------------------------------------------------------------------------------------------------

@tool("POST", "/api/v1/people/{person_id}/family", "Link two people as family", write=True,
      required=("person_id", "word", "other_id"), person_id=number("One of them"),
      word=text("What other_id is to person_id: father, mother, parent, son, daughter, child, brother, sister, "
                "husband, wife, partner, ex-wife, boyfriend, adopted son, foster mother... or another relationship "
                "(friend, godmother)", 40),
      other_id=number("The other one"),
      with_parent=number("For a son, daughter or child: their other parent, when person_id isn't their only one"),
      as_typed=flag("Keep a word that was refused as a family word misspelled: it is meant as it is"))
def link_family(call: Call, person_id: int, word: str, other_id: int, with_parent: int | None = None,
                as_typed: bool = False) -> dict:
    """Say how two people are family: other_id is person_id's <word>. Refused when it would make someone their own
    ancestor or give someone a third birth parent or a second current husband or wife."""
    c, w, v = call.c, call.w, call.v
    a, b = _person(c, person_id), _person(c, other_id)
    people_or_404(c, with_parent)
    with changes.tracking(w, v, "family", f"Linked {b['name']} as {a['name']}'s {word}",
                          family_spec(v, person_id, other_id, with_parent)) as kept:
        family.link(w, person_id, word, other_id, with_parent, seen_people(v), as_typed)
    return {"undo": kept.id}


@tool("POST", "/api/v1/family/unlink", "Take off a family link", write=True, destructive=True,
      required=("kind", "a", "b"),
      kind=text("parent (a is the child), sibling, partner, or relation", 10,
                enum=["parent", "sibling", "partner", "relation"]),
      a=number("One of them (the child, for parent)"), b=number("The other (the parent, for parent)"),
      what=text("For a relation: what a is to b (friend)", 40))
def unlink_family(call: Call, kind: str, a: int, b: int, what: str = "") -> dict:
    """Take one family link off: a parent and child, brothers and sisters, a couple, or another relationship."""
    people_or_404(call.c, a, b)
    w = call.w
    with changes.tracking(w, call.v, "family", f"Took off a family link ({kind})", family_spec(call.v, a, b)) as kept:
        family.unlink(w, kind, a, b, what)
    return {"undo": kept.id}


@tool("POST", "/api/v1/family/kind", "How a child belongs to a parent", write=True,
      required=("child", "parent", "kind"), child=number("The child"), parent=number("The parent"),
      kind=text("birth, adopted or foster", 10, enum=list(family.PEDI)))
def set_parent_kind(call: Call, child: int, parent: int, kind: str) -> dict:
    """A child entered as born to a parent was adopted or fostered, or the other way round."""
    c, w, v = call.c, call.w, call.v
    people_or_404(c, child, parent)
    if not c.execute("SELECT 1 FROM parent WHERE child_id = ? AND parent_id = ?", (child, parent)).fetchone():
        raise HTTPException(404, "They aren't entered as parent and child.")
    with changes.tracking(w, v, "family", f"Said how a child belongs to a parent ({kind})",
                          family_spec(v, child, parent)) as kept:
        family.set_pedi(w, child, parent, kind, seen_people(v))
    return {"undo": kept.id}


@tool("GET", "/api/v1/family/checks", "What looks wrong in the tree",
      kind=text("Only problems of this kind", 20, enum=list(family_check.KINDS)),
      limit=number("How many at most (all of them unless said, at most 500): a big tree can have thousands", minimum=1),
      offset=offset_of("problems"))
def family_checks(call: Call, kind: str = "", limit: int | None = None, offset: int = 0) -> dict:
    """Cleanup → Family tree's problems: someone their own ancestor, one parent, siblings with no parents, dates that
    can't be right (a parent too young or too old: often two people an import took for one), photos that don't fit the
    dates, maybe one person entered twice, parents with no sex, parents not entered as partners. Each with whom it is
    about and the key to mark it fine with (family_check_ok). found is how many there are, and each kind's how_many:
    ask for them in parts (limit, offset)."""
    every = family_check.check(call.c, None if call.v.admin else call.w)
    found = [i for i in every if not kind or i.kind == kind]
    shown, then = _part(found, limit, offset)
    return {"kinds": {k: {"title": t, "what": what, "how_many": sum(i.kind == k for i in every)}
                      for k, (t, what) in family_check.KINDS.items()},
            "found": len(found), "next_offset": then,
            "problems": [{"kind": i.kind, "key": i.key, "people": i.people, "text": i.text, "choices": i.choices}
                         for i in shown]}


@tool("POST", "/api/v1/family/checks/ok", "Fine as it is", write=True, admin=True, required=("key",),
      key=text("The problem's key (family_checks)", 300))
def family_check_ok(call: Call, key: str) -> dict:
    """A problem that is right after all (a parent nobody knows): not listed again while it stays the same. This has no
    undo: mark only what the family says is right."""
    family_check.mark_ok(call.c, key)
    return {"key": key}


# ---- files ----------------------------------------------------------------------------------------------------------

@tool("GET", "/api/v1/files", "Files in a folder",
      folder=text("A folder, from the share's top, '/' between folders: \"local/AllPhotos/Family history\"", 500),
      name=text("Words of the file's name", 120),
      limit=number("How many at most (100 unless said, at most 500)", minimum=1), offset=offset_of("files"))
def find_files(call: Call, folder: str = "", name: str = "", limit: int = 100, offset: int = 0) -> dict:
    """Files the catalog has read, under a folder: each one's path, its photo's id once the worker has read it
    (image_id, ready), and the paper it is a page of. After uploading, wait until every file is ready before making
    papers of them (check_for_new_files asks the worker to look now)."""
    where, args = ["NOT f.missing"], []
    if folder.strip("/"):
        where.append("f.path LIKE ? ESCAPE '\\'")
        args.append(re.sub(r"([%_\\])", r"\\\1", folder.strip("/")) + "/%")
    if name.strip():  # SQLite's lower() knows only A to Z: Österreich.jpg and Hauptstraße.jpg are found too
        call.c.create_function("casefold", 1, lambda path: (path or "").casefold(), deterministic=True)
    for word in name.casefold().split():
        where.append("instr(casefold(f.path), ?)")
        args.append(word)
    rows = call.c.execute(f"""SELECT f.path, f.image_id, i.media, i.stage, i.page_of,
                                     (SELECT 1 FROM document d WHERE d.image_id = i.id) AS paper
                              FROM file f LEFT JOIN image i ON i.id = f.image_id WHERE {' AND '.join(where)}
                              ORDER BY f.path LIMIT ? OFFSET ?""", (*args, min(limit, MOST_LISTED), offset)).fetchall()
    total = call.c.execute(f"SELECT count(*) FROM file f WHERE {' AND '.join(where)}", args).fetchone()[0]
    then = offset + len(rows)
    return {"found": total, "next_offset": then if rows and then < total else None, "files": [
        {"path": r["path"], "image_id": r["image_id"], "media": r["media"],
         "ready": r["image_id"] is not None and bool((r["stage"] or 0) & STAGE_INGEST),
         "paper_id": r["image_id"] if r["paper"] else r["page_of"]} for r in rows]}


def _picked_folder(cfg, now, into: str) -> tuple[str, str]:
    """The folder an admin's app picked for a file (from the share's top), and the watched folder it is in. Refused
    outside those, and where the worker never looks: it would say saved, and the photo would never come."""
    there = "/".join(p for p in into.split("/") if p not in ("", "."))
    watched = max((f for f in now.folders if within(there, f)), key=len, default=None)  # one may be inside another
    if watched is None or ".." in re.split(r"[\\/]+", there):
        raise uploads.Problem(f"{into} isn't in a folder the catalog reads: "
                              f"{', '.join(now.folders) or 'none is set'}.")
    root, target = (cfg.share_root / watched).resolve(), (cfg.share_root / there).resolve()
    if root != target and root not in target.parents:  # a link out of it
        raise uploads.Problem(f"{into} isn't a folder the catalog reads. Pick another.")
    below = target.relative_to(root).parts  # as the disk has it, and so the worker (another folder's, for a link)
    for part in below:
        if scan.is_ignored(part, now.ignore_dirs) or part.lower().endswith("-removed"):
            raise uploads.Problem(f"Photos in a folder called {part} are never read: pick another.")
    there = "/".join((watched, *below))
    if any(within(there, own) for own in scan.own_folders(cfg)):  # LineageBox's own data
        raise uploads.Problem(f"{into} isn't a folder the catalog reads. Pick another.")
    return there, watched


async def _upload(call: Call, path: str, folder: str, into: str, chunks, size: int) -> dict:
    """A file into the catalog's photo folders: into a folder of an admin's choosing (inside a watched one), or the
    account's own uploads folder, as the Upload page puts them."""
    s, v = call.s, call.v
    account = getattr(call.request.state, "account", None)
    now = s.shared_cfg()
    if into and not v.admin:
        raise HTTPException(403, "Only an admin picks the folder: a member's files go in their own uploads folder.")
    if not into and (account is None or account["person_id"] is None):
        raise Invalid("Say which folder it goes in (into): without an account of someone in the tree there is no "
                      "uploads folder of one's own.")
    if account is not None and not s.upload_tries.allow(str(account["id"])):
        raise HTTPException(429, "That's a lot of files at once: wait an hour, then go on.")
    most = now.upload_max_gb * 2**30

    def place():
        with s.own_con() as c:
            if into:
                there, watched = _picked_folder(s.cfg, now, into)
            else:
                there = accounts.upload_folder(c, accounts.get(c, account["id"]), uploads_root(now), now.folders)
                watched = next((f for f in now.folders if within(there, f)), None)
                if watched is None:
                    raise uploads.Problem("Uploads can't be saved just now: their folder isn't one that is read here.")
            if not scan.reachable(c, s.cfg, watched):
                raise uploads.Problem("The photo folder can't be reached just now. Is its disk or share connected?")
            return uploads.destination(s.cfg.share_root, there, folder, path, uploads.wanted(now), now.ignore_dirs)

    try:
        target, rel = await run_in_threadpool(place)
        if size > most:
            raise uploads.TooBig(f"{target.name} is over {uploads.size_text(most)}, the most one upload may be.")
        kept = await uploads.receive(chunks, target, most, size)
        rel = f"{rel.rpartition('/')[0]}/{kept.name}"
        if (same := await run_in_threadpool(uploads.already_there, kept)) is not None:
            await run_in_threadpool(kept.unlink, True)  # sent again: kept once
            return {"saved": f"{rel.rpartition('/')[0]}/{same.name}", "already": True}
    except uploads.TooBig as e:
        raise HTTPException(413, str(e)) from None
    except OSError as e:
        raise HTTPException(503, f"The file can't be written just now: {e.strerror or e}") from None
    await run_in_threadpool(s.ask_worker)
    return {"saved": rel, "already": False}


@tool("POST", "/api/v1/files", "Put a file in the library", write=True, required=("path",),
      path=text("The file's name (or its path below folder): \"page-001.tif\"", 1000),
      folder=text("A folder for it, made if need be: below into, or below your own uploads folder", 200),
      into=text("Admins: the folder it goes in, from the share's top (inside a folder the catalog reads)", 500),
      content_base64=text("The file itself, in base64 (through MCP; the API takes the file as the request's body)",
                          40_000_000))
async def upload_file(call: Call, path: str, folder: str = "", into: str = "", content_base64: str = "",
                      stream=None) -> dict:
    """Put a photo, scan, recording or document in the library. The worker reads it within a minute or two (photos are
    then on find_files with an image_id): a scan to be a paper's page is uploaded first. A file sent twice is kept
    once. Through the API the file is the request's body (a script with a token: see docs/api.md); through MCP it is
    content_base64, for smaller files. A file put in isn't on Recent changes, and undo_change can't take it out."""
    if stream is None:
        try:
            raw = base64.b64decode(content_base64, validate=True)
        except ValueError:
            raise Invalid("content_base64 isn't base64.") from None
        if not raw:
            raise Invalid("Send the file (content_base64).")

        async def chunks():
            yield raw
        return await _upload(call, path, folder, into, chunks(), len(raw))
    size = int(call.request.headers.get("content-length") or 0)
    return await _upload(call, path, folder, into, stream, size)


@tool("POST", "/api/v1/worker/check", "Look for new files now", write=True)
def check_for_new_files(call: Call) -> dict:
    """Ask the worker to look for new and changed files now, rather than at its next pass."""
    # as Status's Check now: an ask within a minute of the last is one too (Site.ask_worker, for uploads, drops it)
    settings.put(call.w, "run_requested", clock.now())
    return {"message": "The worker looks for new files now: they are read in a minute or two (find_files)."}


@tool("GET", "/api/v1/status", "What the worker has left", admin=True)
def worker_status(call: Call) -> dict:
    """What the worker still has to do, stage by stage (read new files, find faces, read papers, sum them up...)."""
    found = call.s.keep(call.v, ("api status",), 30, lambda: progress.counts(call.c, call.s.live(call.c)))
    return {"waiting": [{k: r.get(k) for k in ("key", "label", "left", "total")} for r in found.get("waiting", [])]}


# ---- historical papers ----------------------------------------------------------------------------------------------

@tool("GET", "/api/v1/papers", "Find papers",
      q=text("Words in them (their pages' words, title or people)", 300),
      kind=text("Only this kind: \"Letter\", \"Book or booklet\", \"Obituary\"...", 60),
      limit=number("How many at most (50 unless said, at most 500)", minimum=1), offset=offset_of("papers"))
def find_papers(call: Call, q: str = "", kind: str = "", limit: int = 50, offset: int = 0) -> dict:
    """The family's historical papers (letters, certificates, deeds, clippings, books, chapters of a family history):
    those whose words match q, the best first, with the lines that match and their pages; or all of them (of a kind),
    oldest written first. found is how many there are, and next_offset where to go on when limit cut them."""
    c = call.c
    keys = ("id", "kind", "title", "written", "sender", "recipient", "summary", "pages")
    if q.strip():
        found = [x for x in paper_search.query(c, q, limit=search.RESULTS) if not kind or x.get("kind") == kind]
        rows = [{k: x.get(k) for k in keys} | {"hits": [{"page": h["n"], "words": re.sub(r"</?mark>", "", h["snippet"])}
                                                          for h in x.get("hits", [])]} for x in found]
    else:
        rows = [{k: x.get(k) for k in keys} for x in historical.listing(c, kind)]
    shown, then = _part(rows, limit, offset)
    return {"found": len(rows), "next_offset": then, "papers": shown}


@tool("GET", "/api/v1/papers/{paper_id}", "A paper and its pages", required=("paper_id",),
      paper_id=number("The paper's id (find_papers)"),
      words=flag("With each page's words (unless false)"),
      from_page=number("Only its pages from this one on, by their number", minimum=1),
      to_page=number("Only its pages up to this one", minimum=1))
def get_paper(call: Call, paper_id: int, words: bool = True, from_page: int | None = None,
              to_page: int | None = None) -> dict:
    """One paper: what it is (kind, title, when written, by whom, to whom, summary), its pages in order (each with its
    photo's id, its words and whose they are: the file's, the AI's reading or a person's), who it names (with the pages
    each is on) and what it is cited for. A book's words are too much for one answer: find_papers says how many pages a
    paper has and which of them match, so ask for those, or for some twenty at a time (from_page, to_page), with the
    people on them. page_count is how many it has, and next_page the one to go on from."""
    c = call.c
    d = _paper(c, paper_id)
    every = historical.pages(c, paper_id)
    asked = [p for p in every if (from_page or 1) <= p["n"] and (to_page is None or p["n"] <= to_page)]
    pages = [{"n": p["n"], "image_id": p["image_id"], "blank": bool(p["blank"]), "words_by": p["text_source"],
              **({"words": p["text"] or ""} if words else {}), "unsure_lines": p["unsure"]} for p in asked]
    there = {p["n"] for p in every}  # a member may not see each page (an admin can hide one)
    named = [{"person_id": x["person_id"], "name": x["name"], "as_written": x["as_written"], "role": x["role"],
              "state": x["state"], "pages": [n for n in historical.page_list(x["pages"]) if n in there] or None}
             for x in paper_cards.people(c, paper_id)]
    if len(asked) < len(every):  # who is on those pages, or in all of it: a book can name a thousand people
        theirs = {p["n"] for p in asked}
        named = [x for x in named if x["pages"] is None or theirs & set(x["pages"])]
    later = [p["n"] for p in every if to_page is not None and p["n"] > to_page]
    return {"id": paper_id, "kind": d["kind"], "title": d["title"], "written": d["written"] or "",
            "sender": d["sender"] or "", "recipient": d["recipient"] or "", "summary": d["summary"] or "",
            "said_by": d["source"], "page_count": len(every), "next_page": min(later, default=None), "pages": pages,
            "people": named,
            "cited_for": [{"citation_id": x["id"], "person_id": x["person_id"], "what": x["label"]}
                          for x in documents.citations(c, paper_id)]}


def _tidy_texts(pages: list[dict] | None, count: int) -> None:
    if pages is not None and len(pages) > count:
        raise Invalid(f"There are words for {len(pages)} pages, and {count} pages.")


def _add_pages(w, paper_id: int, image_ids: list[int]) -> int:
    """Photos after a paper's last page (historical.add_pages, which takes PAGES_AT_ONCE at once): a whole book's, in
    lots. Returns how many were put in."""
    ids = list(dict.fromkeys(image_ids))
    return sum(historical.add_pages(w, paper_id, ids[n:n + historical.PAGES_AT_ONCE])
               for n in range(0, len(ids), historical.PAGES_AT_ONCE))


@tool("POST", "/api/v1/papers", "Make a paper of scans", write=True, required=("image_ids", "kind", "title"),
      image_ids=numbers("Its pages' photos, in order (find_files: image_id); the first is the paper. At most 500 at once: "
                        "put the rest of a longer book after them with add_paper_pages"),
      kind=text("What kind of paper: \"Book or booklet\", \"Letter\", \"Obituary\", \"Family record\"...", 60),
      title=text("Its title: a chapter's, a letter's \"Letter from Anna to her sister\"", 200),
      written=text("When it was written: \"1954\", \"June 3, 1931\"", 120),
      sender=text("Who wrote it", 200), recipient=text("Who it was written to", 200),
      summary=text("A few sentences on what it tells", historical.SUMMARY_LIMIT),
      pages={"type": "array", "maxItems": 500, "description": "Each page's words, in order; a page with nothing on "
             "it is {\"blank\": true}. Words given are kept as typed by the family: the AI doesn't read them again.",
             "items": {"type": "object", "properties": {"words": text("The page's words", 100000),
                                                        "blank": flag("Nothing on it")},
                       "additionalProperties": False}},
      card_done=flag("Its card is done (unless false, when a summary is given): the AI doesn't sum it up or guess "
                     "who it names"))
def make_paper(call: Call, image_ids: list[int], kind: str, title: str, written: str = "", sender: str = "",
               recipient: str = "", summary: str = "", pages: list[dict] | None = None,
               card_done: bool | None = None) -> dict:
    """A historical paper made of photos already in the library (uploaded scans): the first is the paper, the rest
    its pages in order. Give each page's words (read from the scans) and what the paper is. Link the people it tells
    of with link_people_to_paper."""
    c, w, v = call.c, call.w, call.v
    if not image_ids or len(set(image_ids)) != len(image_ids):
        raise Invalid("List each page's photo once.")
    images_or_404(c, v, image_ids)
    for i in image_ids:
        if catalog.image(c, i) is None:
            raise HTTPException(404, f"No such photo: {i}")
        if (of := historical.paper_of(c, i)) is not None:
            raise HTTPException(409, f"Photo {i} is a paper already, or a page of one ({of}): change that one.")
    _tidy_texts(pages, len(image_ids))
    first, rest = image_ids[0], image_ids[1:]
    with changes.tracking(w, v, "documents", f"Made a document of {len(image_ids)} pages ({kind})",
                          paper_spec(first, rest)) as kept:
        historical.mark(w, first, kind, title)
        _add_pages(w, first, rest)
        _set_pages(w, first, pages or [])
        historical.set_details(w, first, historical.Details(kind, title, written, sender, recipient, summary or None))
        if card_done or (card_done is None and summary.strip()):
            _card_done(w, first)
    count = w.execute("SELECT count(*) FROM paper_page WHERE paper_id = ?", (first,)).fetchone()[0]
    return {"paper_id": first, "pages": count, "undo": kept.id}


def _set_pages(w, paper_id: int, pages: list[dict]) -> None:
    for n, page in enumerate(pages, 1):
        if page.get("blank"):
            w.execute("""UPDATE paper_page SET blank = 1, text = NULL, text_source = 'user', unsure = NULL
                         WHERE paper_id = ? AND n = ?""", (paper_id, n))
        elif page.get("words", "").strip():
            historical.set_text(w, paper_id, n, page["words"])


def _card_done(w, paper_id: int) -> None:
    """The paper's card is the family's: the AI neither sums it up nor guesses who it names (paper_cards)."""
    w.execute("UPDATE document SET card_at = ?, card_version = ?, card_model = 'family' WHERE image_id = ?",
              (clock.now(), paper_cards.VERSION, paper_id))


@tool("POST", "/api/v1/papers/{paper_id}", "Say what a paper is", write=True, required=("paper_id",),
      paper_id=number("The paper's id"), kind=text("What kind of paper", 60), title=text("Its title", 200),
      written=text("When it was written", 120), sender=text("Who wrote it", 200),
      recipient=text("Who it was written to", 200), summary=text("What it tells", historical.SUMMARY_LIMIT),
      card_done=flag("Its card is done: the AI doesn't sum it up or guess who it names (send it with a summary)"))
def update_paper(call: Call, paper_id: int, kind: str | None = None, title: str | None = None,
                 written: str | None = None, sender: str | None = None, recipient: str | None = None,
                 summary: str | None = None, card_done: bool = False) -> dict:
    """Change what is given of what a paper is, and leave the rest (an empty text clears one). A summary given is kept,
    but the AI still guesses who the paper names, unless card_done is true."""
    c, w, v = call.c, call.w, call.v
    _paper(c, paper_id)
    pick = lambda new, old: (old or "") if new is None else new  # noqa: E731
    with changes.tracking(w, v, "documents", "Said what a document is", paper_spec(paper_id)) as kept:
        w.execute("BEGIN IMMEDIATE")  # what is left out stays as it is now, whatever was saved just before
        if (d := historical.get(w, paper_id)) is None:
            raise HTTPException(404, "No such document")
        historical.set_details(w, paper_id, historical.Details(
            pick(kind, d["kind"]), pick(title, d["title"]), written or "", pick(sender, d["sender"]),
            pick(recipient, d["recipient"]), summary))
        if written is None:  # as it was: the AI's may be words no date can be read from ("Tuesday evening")
            w.execute("UPDATE document SET written = ?, written_from = ?, written_to = ? WHERE image_id = ?",
                      (d["written"], d["written_from"], d["written_to"], paper_id))
        if card_done:
            _card_done(w, paper_id)
    return {"paper_id": paper_id, "undo": kept.id}


@tool("POST", "/api/v1/papers/{paper_id}/pages/{n}", "A page's words", write=True, required=("paper_id", "n"),
      paper_id=number("The paper's id"), n=number("The page's number, from 1", minimum=1),
      words=text("Its words, as read from the page (empty clears those there)", 100000),
      blank=flag("Nothing on it (false: there is after all, and the AI reads it)"))
def set_page(call: Call, paper_id: int, n: int, words: str | None = None, blank: bool | None = None) -> dict:
    """A page's words, as read (kept as the family's: the AI doesn't read the page again), or that it is blank."""
    c, w, v = call.c, call.w, call.v
    _paper(c, paper_id)
    if words is None and blank is None:
        raise Invalid("Give the page's words, or say that it is blank.")
    page = c.execute("SELECT blank FROM paper_page WHERE paper_id = ? AND n = ?", (paper_id, n)).fetchone()
    if page is None:
        raise HTTPException(404, "No such page")
    with changes.tracking(w, v, "documents", f"Gave page {n} of a document its words", paper_spec(paper_id)) as kept:
        if words is None and not blank:
            if page["blank"]:  # whoever said so (a person, or the AI, which kept it as no words): read once more
                w.execute("UPDATE paper_page SET text_source = NULL WHERE paper_id = ? AND n = ? AND text_source = 'user'",
                          (paper_id, n))
                historical.read_again(w, paper_id, n)
        elif blank:
            _set_pages(w, paper_id, [{}] * (n - 1) + [{"blank": True}])
        else:
            historical.set_text(w, paper_id, n, words)
    return {"undo": kept.id}


@tool("POST", "/api/v1/papers/{paper_id}/pages", "Add pages to a paper", write=True,
      required=("paper_id", "image_ids"), paper_id=number("The paper's id"),
      image_ids=numbers("The photos to put after its last page, in order"))
def add_paper_pages(call: Call, paper_id: int, image_ids: list[int]) -> dict:
    """Photos put after a paper's last page, in the order given (a paper among them comes with its own pages)."""
    c, w, v = call.c, call.w, call.v
    _paper(c, paper_id)
    images_or_404(c, v, image_ids)
    if any(catalog.image(c, i) is None for i in image_ids):
        raise HTTPException(404, "No such photo")
    with changes.tracking(w, v, "documents", f"Put {len(image_ids)} pages with a document",
                          paper_spec(paper_id, image_ids)) as kept:
        added = _add_pages(w, paper_id, image_ids)
    return {"added": added, "undo": kept.id}


@tool("POST", "/api/v1/papers/{paper_id}/people", "Link people to a paper", write=True,
      required=("paper_id", "people"), paper_id=number("The paper's id"),
      people={"type": "array", "maxItems": 5000, "description": "Who it tells of, and where",
              "items": {"type": "object", "required": ["person_id"], "additionalProperties": False, "properties": {
                  "person_id": number("Their id"),
                  "role": text("about (unless said), wrote, received or named", 10, enum=list(paper_cards.ROLES)),
                  "pages": numbers("The pages they are on (none: the whole paper)"),
                  "as_written": text("Their name as the paper writes it", 200)}}})
def link_people_to_paper(call: Call, paper_id: int, people: list[dict]) -> dict:  # noqa: F811 (the API's word)
    """Say who a paper tells of, and on which pages: their papers then open at their page, the paper's pages say who
    is on them, and they see it in their part of the family. For someone linked to it already, what is left out (their
    role, their pages) stays as it is. A person someone said the paper is not about stays so."""
    c, w, v = call.c, call.w, call.v
    _paper(c, paper_id)
    # the last page's number: a member may not see each page (an admin can hide one)
    count = c.execute("SELECT coalesce(max(n), 0) FROM paper_page WHERE paper_id = ?", (paper_id,)).fetchone()[0]
    people_or_404(c, *(x["person_id"] for x in people))
    for x in people:
        if any(not 1 <= n <= count for n in x.get("pages", [])):
            raise Invalid(f"It has {count} pages: person {x['person_id']} can't be on page "
                          f"{max(x['pages'])}.")
    said_not = {r[0] for r in c.execute("SELECT person_id FROM paper_person WHERE paper_id = ? AND state = 'not'",
                                        (paper_id,))}
    linked = 0
    with changes.tracking(w, v, "documents", f"Said who {len(people)} people in a document are",
                          paper_people_spec(paper_id)) as kept:
        for x in people:
            if x["person_id"] in said_not:
                continue
            stays = [k for k in ("role", "pages", "as_written") if k not in x]
            w.execute(f"""INSERT INTO paper_person(paper_id, person_id, role, name, state, at, pages)
                          VALUES (?, ?, ?, ?, 'user', ?, ?)
                          ON CONFLICT(paper_id, person_id) DO UPDATE SET state = 'user',
                            role = {'role' if 'role' in stays else 'excluded.role'},
                            pages = {'pages' if 'pages' in stays else 'excluded.pages'},
                            name = {'name' if 'as_written' in stays else 'excluded.name'}""",
                      (paper_id, x["person_id"], x.get("role", "about"), x.get("as_written") or None, clock.now(),
                       json.dumps(sorted(set(x["pages"]))) if x.get("pages") else None))
            linked += 1
    return {"linked": linked, "said_not": sorted(said_not & {x["person_id"] for x in people}), "undo": kept.id}


@tool("POST", "/api/v1/papers/{paper_id}/people/{person_id}/remove", "Not them", write=True, destructive=True,
      required=("paper_id", "person_id"), paper_id=number("The paper's id"), person_id=number("Their id"))
def unlink_person_from_paper(call: Call, paper_id: int, person_id: int) -> dict:
    """Someone a paper was linked to isn't who it tells of: they are taken off it, and not suggested for it again."""
    c, w, v = call.c, call.w, call.v
    _paper(c, paper_id)
    _person(c, person_id)
    with changes.tracking(w, v, "documents", "Said who is named in a document", paper_people_spec(paper_id)) as kept:
        paper_cards.confirm(w, paper_id, person_id, False)
    return {"undo": kept.id}


@tool("POST", "/api/v1/papers/{paper_id}/citations", "Cite a paper", write=True, required=("paper_id",),
      paper_id=number("The paper's id"), person_id=number("Who it is a record of"),
      event_id=number("Or the life event it is a record of"))
def cite_paper(call: Call, paper_id: int, person_id: int | None = None, event_id: int | None = None) -> dict:
    """A paper is a record of someone, or of one of their life events (a birth certificate of a birth)."""
    c, w, v = call.c, call.w, call.v
    _paper(c, paper_id)
    if (person_id is None) == (event_id is None):
        raise Invalid("Give person_id or event_id.")
    if person_id is not None:
        _person(c, person_id)
    elif not c.execute("SELECT 1 FROM event WHERE id = ?", (event_id,)).fetchone():
        raise HTTPException(404, "No such event")
    with changes.tracking(w, v, "documents", "Said what a document is a record of", document_spec(paper_id)) as kept:
        documents.cite(w, paper_id, f"p:{person_id}" if person_id is not None else f"e:{event_id}")
    return {"undo": kept.id}


@tool("GET", "/api/v1/moments", "Moments from the family history",
      q=text("Words, a theme or a war: \"immigration\", \"the Civil War\", a place", 200),
      theme=text("One theme's moments", 20, enum=[t.key for t in moments.THEMES]),
      limit=number("How many at most (30 unless said, at most 500)", minimum=1), offset=offset_of("moments"))
def find_moments(call: Call, q: str = "", theme: str = "", limit: int = 30, offset: int = 0) -> dict:
    """The family history's moments (the Historical page's): crossing to a new country, military service (and the
    war it was likely in), offices, land, honors, weddings: each with who, when, where, what they are to you, and the
    paper that tells it. With q and theme, the theme's moments that q finds. found is how many there are, and
    next_offset where to go on when limit cut them."""
    found = call.s.keep(call.v, ("historical moments", call.v.me), 60, lambda: moments.collect(call.c))
    if q.strip():
        _, picked = moments.search(found, q, most=len(found["all"]))
        picked = [m for m in picked if not theme or theme in m["themes"]]
    elif theme:
        picked = found["by_theme"][theme]
    else:
        picked = found["all"]
    keys = ("event", "theme", "themes", "label", "what", "date", "year", "place", "people", "names", "kin", "war",
            "paper")
    shown, then = _part(picked, limit, offset)
    return {"found": len(picked), "next_offset": then, "moments": [{k: m[k] for k in keys} for m in shown]}


# ---- family tree files (GEDCOM) -------------------------------------------------------------------------------------

def _import(c, import_id: int):
    found = gedcom_import.load(c, import_id)
    if found is None:
        raise HTTPException(404, "No such import")
    return found


@tool("POST", "/api/v1/imports", "Read a GEDCOM file", write=True, admin=True, required=("gedcom",),
      gedcom=text("The GEDCOM file's text (5.5.1 or 7)", 100_000_000), file_name=text("Its name", 200),
      limit=number("How many checks the answer holds at most (all of them unless said): get_import has the rest",
                   minimum=1))
def start_import(call: Call, gedcom: str, file_name: str = "family.ged", limit: int | None = None) -> dict:
    """Read a family tree file and match its people to those here (nothing is changed yet): then look at the matches
    with get_import, settle what needs it with choose_in_import, and bring it in with apply_import."""
    try:
        import_id = gedcom_import.start(call.c, file_name, gedcom.encode("utf-8"))
    except gedcom_import.Problem as e:
        raise Invalid(str(e)) from None
    return get_import(call, import_id, rows="none", limit=limit)


@tool("GET", "/api/v1/imports/{import_id}", "An import's matches and checks", admin=True, required=("import_id",),
      import_id=number("The import's id"),
      rows=text("Which of its people: check (those not sure, unless said), all, or none", 6,
                enum=["check", "all", "none"]),
      limit=number("How many checks, and how many rows, at most (all of them unless said, at most 500): a big file's can "
                   "be thousands", minimum=1),
      offset=offset_of("checks and rows"))
def get_import(call: Call, import_id: int, rows: str = "check", limit: int | None = None, offset: int = 0) -> dict:
    """How a GEDCOM file's people were matched to those here (new, sure, likely, unsure, by UID...), with the people
    here they may be; and the checks to settle before it can be brought in (stop: true), the doubts and the clashes,
    each with the choice that settles it (choose_in_import). checks_found and rows_found are how many there are: ask for
    a big file's in parts (limit, offset)."""
    c = call.c
    row, data, matches = _import(c, import_id)
    found = gedcom_import.review_rows(c, data, matches)
    counts: dict[str, int] = {}
    for r in found:
        counts[r["how"]] = counts.get(r["how"], 0) + 1
    checks = [] if row["applied_at"] else gedcom_checks.check(c, data, matches)
    flagged = {i.xref for i in checks}
    if rows == "check":
        found = [r for r in found if r["how"] in ("unsure", "family", "likely", "ai") or r["xref"] in flagged]
    elif rows == "none":
        found = []
    (some_rows, more_rows), (some_checks, more_checks) = _part(found, limit, offset), _part(checks, limit, offset)
    shown = [{"xref": r["xref"], "name": r["name"], "other_names": r["other_names"], "born": r["born"],
              "how": r["how"], "why": r["why"], "choice": r["choice"], "candidates": r["candidates"][:3]}
             for r in some_rows]
    return {"import_id": import_id, "file_name": row["file_name"], "applied": row["applied_at"],
            "people": len(data["people"]), "families": len(data["families"]), "matches": counts,
            "stops": sum(1 for i in checks if i.stop), "checks_found": len(checks), "rows_found": len(found),
            "next_offset": more_rows or more_checks, "checks": [dataclasses.asdict(i) for i in some_checks],
            "rows": shown, "report": json.loads(row["report"]) if row["report"] else None,
            "choices": "Each is a key and value: '<xref>' -> 'new', a person's id or name (who they are here); "
                       "'confirm:<xref>' -> the person's id (a doubted match is right); 'not:<xref>' -> the person's "
                       "id (they aren't them); 'resolve:<xref>:<key>' -> how a clash is settled (a check's key and "
                       "chosen)."}


@tool("POST", "/api/v1/imports/{import_id}/choices", "Settle an import's matches", write=True, admin=True,
      required=("import_id", "choices"), import_id=number("The import's id"),
      choices={"type": "object", "description": "As get_import's choices says", "maxProperties": 20000,
               "additionalProperties": {"type": "string", "maxLength": 200}},
      limit=number("How many checks the answer holds at most (all of them unless said): get_import has the rest",
                   minimum=1))
def choose_in_import(call: Call, import_id: int, choices: dict, limit: int | None = None) -> dict:
    """Who people in the file are here, which doubted matches are right or wrong, and how clashes are settled: all
    saved, or (with a problem) none. Answers with the checks still to settle."""
    _import(call.c, import_id)
    gedcom_import.set_choices(call.c, import_id, {k: str(x) for k, x in choices.items()})
    return get_import(call, import_id, rows="none", limit=limit)


@tool("POST", "/api/v1/imports/{import_id}/apply", "Bring an import in", write=True, admin=True, destructive=True,
      required=("import_id",), import_id=number("The import's id"))
def apply_import(call: Call, import_id: int) -> dict:
    """Bring the file's people, families, events, names and sources in, as matched and chosen. Refused while a check
    still says stop. An import can't be undone: it isn't on Recent changes, and the only way back is a backup of the
    catalog, which also loses everything done since. So settle every doubt with the family first, and make a backup
    (make_backup)."""
    _import(call.c, import_id)
    report = gedcom_import.apply(call.c, import_id)
    return {"import_id": import_id, "report": report}


# ---- the rest -------------------------------------------------------------------------------------------------------

@tool("POST", "/api/v1/changes/{change_id}/undo", "Undo a change", write=True, destructive=True,
      required=("change_id",), change_id=number("The change's id: the undo a tool answered with"))
def undo_change(call: Call, change_id: int) -> dict:
    """Put back what one change did (a member: their own, for a while after; an admin: any). Later changes to the same
    rows may stop it: then undo those first."""
    from lineagebox.web.routes.albums import remember_undone  # here: the routes import this module
    summary = changes.undo_own(call.w, call.v, change_id)
    remember_undone(call.s, call.w, [change_id])
    return {"undone": summary}


@tool("POST", "/api/v1/backups", "Back up the catalog", write=True, admin=True)
def make_backup(call: Call) -> dict:
    """A checked copy of the catalog, now (as Settings → Backup's Back up now): before an import or a lot of changes."""
    done = backup.soon(call.s.live(call.c))
    if done is None:
        return {"done": False, "message": "Still copying: it is finished in a minute or two."}
    if "problem" in done:
        raise backup.Failed(done["problem"])
    return {"done": True, "file": done["last"]["file"], "bytes": done["last"]["bytes"]}


INSTRUCTIONS = """LineageBox is a family's own catalog of photos, family tree and historical papers. You act as the
account that let you in (about says who, and whether you may make changes): a family member sees and changes only
their part of the family; admins do the rest. A change to people, life events, family links or papers is kept on
Cleanup → Recent changes, and the answer's "undo" is its id for undo_change (a member's works for 30 minutes; after that
an admin can undo it on that page). What has no undo: an import brought in (apply_import), a file put in the library
(upload_file) and a tree problem marked fine (family_check_ok).

To bring in a family history (a scanned book, letters, an obituary):
1. As an admin, make_backup first: it is the only way back from an import.
2. upload_file each scan, into a folder (into), then check_for_new_files and wait until find_files shows them ready.
3. make_paper for each paper or chapter: its scans' image_ids in order, what it is, and each page's words.
4. The people: start_import with a GEDCOM file of them, get_import, settle what it asks with choose_in_import, then
   apply_import. Or, for a few people, find_people / add_person, link_family, save_event, add_name.
5. link_people_to_paper with the pages each person is on; save_event with paper_id adds an event the paper tells of;
   cite_paper with event_id cites the paper for an event that is there already.
6. Fix what came in wrong: update_person, merge_people (two who are one), remove_person, delete_event.
Look people up before adding them: find_people searches every name they had. An answer that doesn't hold everything says
so: found is how many there are, and next_offset, next_page (get_paper) or notes_next (get_person) where to go on."""
