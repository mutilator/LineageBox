"""Folder names -> structured context (place, event, people hints, date), and each image's merged context."""
import json
import re
import sqlite3
from datetime import date
from dataclasses import dataclass, field

from lineagebox import errors, retry
from lineagebox.dates import MIN_YEAR, from_mtime, photo_date, south
from lineagebox.events import day_first
from lineagebox.llm import CutOff, Ollama, word_list, words

BATCH = 25
# Room for the answer: ministral-3 writes about 67 tokens per folder (indented JSON, measured 2026-11-05), so a
# batch of 25 needs ~1,700. The rest is for long names. A wordier model's batch is asked again in halves.
TOKENS_PER_FOLDER = 120
KINDS = ["date", "event", "place", "person", "group_of_people", "time_period", "camera_or_device_dump", "media_type",
         "junk_or_generated", "misc"]
NO_CONTEXT_KINDS = {"camera_or_device_dump", "junk_or_generated", "media_type"}

SCHEMA = {"type": "object", "required": ["folders"], "properties": {"folders": {"type": "array", "items": {
    "type": "object",
    "required": ["id", "kind", "place", "place_type", "event", "people", "year", "month"],
    "properties": {
        "id": {"type": "integer"},
        "kind": {"type": "string", "enum": KINDS},
        "place": {"type": ["string", "null"]},
        "place_type": {"type": ["string", "null"]},
        "event": {"type": ["string", "null"]},
        "people": {"type": "array", "items": {"type": "string"}},
        "year": {"type": ["integer", "null"]},
        "month": {"type": ["integer", "null"]},
    }}}}}

SYSTEM = """You interpret folder names from a family photo library{about}.
Each line is "<id>: <path>". Return one entry per id. Describe ONLY the LAST folder segment, using the parent
segments as context.
- kind: what the last segment mainly names.
- place: proper place name if one is named or clearly implied (e.g. "Grand Canyon, Arizona", "San Diego Zoo"), else null.
- place_type: generic type of place if known (zoo, beach, farm, church, school, home, fair, ...), else null.
- event: the occasion (e.g. "Emma's 5th birthday", "Christmas", "Halloween", "wedding of Anna & Tom"), else null.
- people: first names or family names written in the segment (e.g. "Emma", "Jack", "Millers"). Business and
  place names are not people ("Harper's Bakery" names a place). Never guess.
- year/month: only if the path states or clearly implies them (2-digit years like "Easter13" mean 2013).
Folders like Thumbs, Previews, .thumbnails, DCIM, 100NIKON, AVCHD, Data, Modified, Originals are junk_or_generated
or camera_or_device_dump. Folders of camera files such as "Phone Dump" are camera_or_device_dump."""

_DAY = [re.compile(r"(?:img_)?((?:19|20)\d{2})-?(\d{2})-?(\d{2})(?:_\d+)?$", re.I),  # 2007-03-08, 20160427
        re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{2})$")]                          # 6.21.15


def regex_day(name: str, day_first: bool = False) -> tuple[int, int, int] | None:
    """Exact dates written in a folder name; month/year-only hints are left to the LLM, and so is a day there never
    was (6.31.15, a slip of the finger). 6.21.15 is month first, or with day_first (21.6.15) day first."""
    if m := _DAY[0].search(name):
        y, mo, d = int(m[1]), int(m[2]), int(m[3])
    elif m := _DAY[1].search(name):
        mo, d, y = int(m[1]), int(m[2]), 2000 + int(m[3])
        if day_first:
            mo, d = d, mo
        if y > date.today().year:  # a two-digit year from the last century: "5.6.98" is 1998
            y -= 100
    else:
        return None
    return (y, mo, d) if real_parts(y, mo, d) == (y, mo, d) else None


def real_parts(year, month, day=None) -> tuple[int | None, int | None, int | None]:
    """A date's parts as far as they can be so: a year no photo is from, a month there isn't and a day its month
    doesn't have are left out (None). The parts come from a typed name, the AI's reading of it and several folders put
    together, and a photo dated June 31 can't be shown, searched or described."""
    if type(year) is not int or not MIN_YEAR <= year <= date.today().year:
        year = None
    if type(month) is not int or not 1 <= month <= 12:
        month = None
    try:
        date(year or 2000, month, day)  # 2000: any day a month can have, while the year isn't known
    except (TypeError, ValueError):  # TypeError: no month, or no day
        day = None
    return year, month, day


def parse_folders(con: sqlite3.Connection, client: Ollama, progress=None, about: str = "",
                  stop=None) -> tuple[int, int]:
    """Parse folders that have not been parsed yet (kind IS NULL). Returns (parsed, still missing). about says whose
    library it is ("a family in Oregon, USA"), which helps with local place names. A batch the model can't answer as
    JSON, and folders its answer leaves out, are tried again later (retry.py), not first on every pass. stop() is asked
    before each batch: the names of a big library's folders take the AI an hour."""
    system = SYSTEM.replace("{about}", f" ({about})" if about else "")
    order = day_first(con)
    rows = con.execute(f"""SELECT id, path, name FROM folder f WHERE kind IS NULL AND source = 'auto'
                           AND NOT ignored AND path != '' AND {retry.waiting("folders", "f.id")}
                           ORDER BY path""").fetchall()
    parsed = 0
    for i in range(0, len(rows), BATCH):
        if stop and stop():
            break
        parsed += _parse_batch(con, client, system, order, rows[i:i + BATCH])
        if progress:
            progress(min(i + BATCH, len(rows)), len(rows))
    return parsed, len(rows) - parsed


def _parse_batch(con: sqlite3.Connection, client: Ollama, system: str, order: bool, batch: list) -> int:
    """Ask about these folders and save the answers; returns how many were saved. An answer cut off before its end
    is asked again in halves: the model wrote more per folder than TOKENS_PER_FOLDER, or one folder sent it round
    in circles, which the halves then keep from holding up the rest."""
    try:
        answer = _ask(client, system, batch)
    except ValueError as e:
        if isinstance(e, CutOff) and len(batch) > 1:
            half = (len(batch) + 1) // 2
            return (_parse_batch(con, client, system, order, batch[:half])
                    + _parse_batch(con, client, system, order, batch[half:]))
        why = ("the AI repeated itself until its answer was cut off" if isinstance(e, CutOff)
               else f"the AI's answer wasn't JSON: {e}")
        for r in batch:
            retry.later(con, "folders", r["id"], why)
        return 0
    found = answer.get("folders")
    by_id = {a["id"]: a for a in (found if isinstance(found, list) else [])
             if isinstance(a, dict) and type(a.get("id")) is int}
    saved, left_out, told = [], [], []
    for n, r in enumerate(batch, 1):
        a = by_id.get(n)
        if a is None:
            left_out.append(r["id"])
            continue
        year, month, day = regex_day(r["name"], order) or real_parts(a.get("year"), a.get("month"))
        kind = a["kind"] if a.get("kind") in KINDS else "misc"
        place, event = words(a.get("place")), words(a.get("event"))
        con.execute("""UPDATE folder SET kind = ?, place = ?, place_type = ?, event = ?, people_hint = ?,
                       year = ?, month = ?, day = ? WHERE id = ?""",
                    (kind, place, words(a.get("place_type")), event, json.dumps(word_list(a.get("people"))),
                     year, month, day, r["id"]))
        saved.append(r["id"])
        if (place or event) and kind not in NO_CONTEXT_KINDS:
            told.append(r["id"])
    if told:
        _search_again(con, told)
    retry.done(con, "folders", saved)
    con.commit()
    for folder_id in left_out:
        retry.later(con, "folders", folder_id, "the AI's answer left it out")
    return len(saved)


def _search_again(con: sqlite3.Connection, folder_ids: list[int]) -> None:
    """The photos in these folders and below them (or moved out of there by a reorganization) are searched by the
    place and occasion the names were found to give, from the worker's next look at search_stale: they may have been
    indexed before the AI read the names. Doesn't commit."""
    con.execute("""WITH RECURSIVE under(id) AS (SELECT value FROM json_each(?)
                                               UNION SELECT d.id FROM folder d JOIN under u ON d.parent_id = u.id)
                   INSERT OR IGNORE INTO search_stale(image_id) SELECT image_id FROM file
                   WHERE (folder_id IN under OR from_folder_id IN under) AND NOT missing AND image_id IS NOT NULL""",
                (json.dumps(folder_ids),))


def _ask(client: Ollama, system: str, batch: list) -> dict:
    """The model's answer about a batch of folders. Raises ValueError when it isn't JSON (CutOff for one that ran
    out of room). An answer that isn't JSON, or one folder's that ran out of room (which it never needs), means the
    model repeated a phrase; asked once more, less cautiously, it usually breaks the loop."""
    user = "Folder paths:\n" + "\n".join(f"{n}: {r['path']}" for n, r in enumerate(batch, 1))
    room = 100 + TOKENS_PER_FOLDER * len(batch)
    try:
        return client.chat_json(system, user, SCHEMA, temperature=0.0, max_tokens=room)[0]
    except CutOff:
        if len(batch) > 1:
            raise  # asked again in halves
    except ValueError:
        pass
    return client.chat_json(system, user, SCHEMA, temperature=0.7, max_tokens=room)[0]


def date_from_folders(con: sqlite3.Connection, image_ids: list[int] | None = None) -> int:
    """Re-date photos whose only date is the file time (when a copy was made) from dates in their folder names (only
    image_ids', if given).

    The folder date wins when it names a month, or names a different year than the file time. A year-only folder
    that agrees with the file time keeps the more precise file time. The automatic date kept behind one set by hand
    is worked out the same way, so it is right when the hand-set one is taken off. Returns the number of photos
    re-dated; the search finds them by their dates on the worker's next pass (search_stale).
    """
    folders = FolderIndex(con)
    changed, behind = [], []
    only = "AND id IN (SELECT value FROM json_each(?))" if image_ids is not None else ""
    for r in con.execute(f"""SELECT id, taken_at_source = 'user' AS by_hand,
                                CASE WHEN taken_at_source = 'user' THEN auto_taken_at ELSE taken_at END AS taken_at
                         FROM image WHERE (taken_at_source = 'mtime'
                                           OR taken_at_source = 'user' AND auto_taken_at_source = 'mtime') {only}""",
                         (json.dumps(image_ids),) if image_ids is not None else ()).fetchall():
        ctx = folders.context(r["id"])
        if not ctx.year:
            continue
        if ctx.month is None and r["taken_at"] and int(r["taken_at"][:4]) == ctx.year:
            continue
        (behind if r["by_hand"] else changed).append(
            (f"{ctx.year:04d}-{ctx.month or 1:02d}-{ctx.day or 1:02d}T00:00:00", r["id"]))
    con.executemany("UPDATE image SET taken_at = ?, taken_at_source = 'folder' WHERE id = ?", changed)
    con.executemany("UPDATE image SET auto_taken_at = ?, auto_taken_at_source = 'folder' WHERE id = ?", behind)
    con.executemany("INSERT OR IGNORE INTO search_stale(image_id) VALUES (?)", ((i,) for _, i in changed))
    con.commit()
    return len(changed)


# ---- what a folder means, set by hand --------------------------------------------------------------------------------

REINDEX_AT_ONCE = 500  # photos under a corrected folder searched again at once; more wait for the worker's next pass


class Problem(errors.Problem):
    """A correction that can't be saved; the message is shown to whoever made it."""


def set_meaning(con: sqlite3.Connection, folder_id: int, place: str, event: str, people: str, when: str) -> None:
    """A person's correction of what a folder's name means: its place, its occasion, the names written in it, and its
    date (a year, a month or a day). Kept as theirs (source 'user'): the AI never reads the name again. Doesn't
    commit; reflow() then works out again what follows from it."""
    place = " ".join((place or "").split())[:120] or None
    event = " ".join((event or "").split())[:120] or None
    names = [n for n in (" ".join(p.split())[:60] for p in (people or "").split(",")) if n][:20]
    year = month = day = None
    if (when or "").strip():
        try:
            span = photo_date(when, south(con), day_first(con))
        except errors.Problem as e:
            raise Problem(str(e)) from None
        first, last = span.first, span.last
        if first == last:
            year, month, day = first.year, first.month, first.day
        elif (first.year, first.month) == (last.year, last.month) and first.day == 1:
            year, month = first.year, first.month
        elif first.year == last.year and (first.month, first.day, last.month, last.day) == (1, 1, 12, 31):
            year = first.year
        else:
            raise Problem("A folder's date is a year, a month or a day, like 1987, June 1987 or 1987-06-14.")
    row = con.execute("SELECT kind, place, place_type FROM folder WHERE id = ?", (folder_id,)).fetchone()
    kind = row["kind"] if row else None
    if event:  # a folder said to mean something is no longer a camera's or a junk one, whose context is left out
        kind = "event"
    elif place:
        kind = "place"
    elif names:
        kind = "person"
    elif year:
        kind = "date"
    elif kind not in NO_CONTEXT_KINDS:
        kind = "misc"
    keep_type = row is not None and place and (row["place"] or "").lower() == place.lower()
    con.execute("""UPDATE folder SET kind = ?, place = ?, place_type = ?, event = ?, people_hint = ?, year = ?,
                   month = ?, day = ?, source = 'user' WHERE id = ?""",
                (kind, place, row["place_type"] if keep_type else None, event, json.dumps(names), year, month, day,
                 folder_id))


def read_again(con: sqlite3.Connection, folder_id: int) -> None:
    """Forget a correction: the AI reads the folder's name again on the worker's next pass, and a date written in it
    is read again too. Until then the folder gives its photos nothing. Doesn't commit."""
    con.execute("""UPDATE folder SET kind = NULL, place = NULL, place_type = NULL, event = NULL, people_hint = NULL,
                   year = NULL, month = NULL, day = NULL, source = 'auto' WHERE id = ?""", (folder_id,))


def images_under(con: sqlite3.Connection, folder_id: int) -> list[int]:
    """The photos with a file in this folder or below it."""
    row = con.execute("SELECT path FROM folder WHERE id = ?", (folder_id,)).fetchone()
    if row is None:
        return []
    return [r[0] for r in con.execute("""SELECT DISTINCT f.image_id FROM file f JOIN folder d ON d.id = f.folder_id
                                         WHERE NOT f.missing AND f.image_id IS NOT NULL
                                         AND (:p = '' OR d.path = :p OR substr(d.path, 1, length(:p) + 1) = :p || '/')""",
                                      {"p": row["path"]})]


def reflow(con: sqlite3.Connection, folder_id: int) -> int:
    """After a folder's meaning changed: the photos in it and below that took their date from a folder are dated
    from their folders again (or go back to their file's time), as is the automatic date kept behind one set by hand,
    and they are searched by what it means now (at once for up to REINDEX_AT_ONCE, else on the worker's next pass).
    The map looks up a new place on the worker's next pass; descriptions already written keep what the AI was told
    then. Commits as it goes. Returns how many photos."""
    from lineagebox import search  # it needs this module to be loaded first
    ids = images_under(con, folder_id)
    listed = json.dumps(ids)
    for at, source, whose in (("taken_at", "taken_at_source", "i.taken_at_source = 'folder'"),
                              ("auto_taken_at", "auto_taken_at_source",
                               "i.taken_at_source = 'user' AND i.auto_taken_at_source = 'folder'")):
        for image_id, mtime in con.execute(f"""SELECT i.id, min(f.mtime) FROM image i JOIN file f ON f.image_id = i.id
                                               WHERE i.id IN (SELECT value FROM json_each(?)) AND {whose}
                                               AND NOT f.missing GROUP BY i.id""", (listed,)).fetchall():
            saved = from_mtime(mtime)
            con.execute(f"UPDATE image SET {at} = ?, {source} = ? WHERE id = ?",
                        (saved, "mtime" if saved else None, image_id))
    con.commit()
    date_from_folders(con, ids)
    if len(ids) > REINDEX_AT_ONCE:
        con.execute("DELETE FROM search_fts WHERE rowid IN (SELECT value FROM json_each(?))", (listed,))
        con.commit()
        return len(ids)
    index = FolderIndex(con)
    for n, image_id in enumerate(ids, 1):
        search.index_image(con, image_id, index)
        if n % search.COMMIT_EVERY == 0:
            con.commit()
    con.commit()
    return len(ids)


@dataclass
class Context:
    folders: list[str] = field(default_factory=list)  # every folder path the image is filed under
    places: list[str] = field(default_factory=list)   # "Riverside Zoo (zoo)", deepest folder first
    events: list[str] = field(default_factory=list)
    people: list[str] = field(default_factory=list)   # names in folder names: hints, not identities
    year: int | None = None
    month: int | None = None
    day: int | None = None


class FolderIndex:
    """All folders in memory, to merge context along each file's folder chain."""

    def __init__(self, con: sqlite3.Connection):
        self.rows = {r["id"]: r for r in con.execute("SELECT * FROM folder")}
        self.con = con

    def chain(self, folder_id: int) -> list[sqlite3.Row]:
        out = []
        while folder_id in self.rows:
            row = self.rows[folder_id]
            if row["path"] == "":
                break
            out.append(row)
            folder_id = row["parent_id"]
        return out  # deepest first

    def context(self, image_id: int) -> Context:
        ctx = Context()
        best_precision = 0
        for folder_id, from_folder_id in self.con.execute(
                "SELECT DISTINCT folder_id, from_folder_id FROM file WHERE image_id = ? AND NOT missing", (image_id,)):
            chain = self.chain(folder_id)
            if from_folder_id is not None:
                # moved into a year and month folder by a reorganization (reorganize.py): it means what its old folder
                # meant. The folders it is in now were named from the date it already had, so of those only what
                # someone gave them by hand counts (their newest word, so as if deeper)
                old = self.chain(from_folder_id)
                chain = [f for f in chain if f["source"] == "user"] + old
                if old:
                    ctx.folders.append(old[0]["path"])
            elif chain:
                ctx.folders.append(chain[0]["path"])
            if not chain:
                continue
            year = month = day = None
            for f in chain:
                if f["kind"] not in NO_CONTEXT_KINDS:
                    if f["place"]:
                        _add_place(ctx.places, f["place"], f["place_type"])
                    if f["event"]:
                        _add(ctx.events, f["event"])
                    for name in json.loads(f["people_hint"] or "[]"):
                        _add(ctx.people, name)
                # each part comes from the deepest folder that states it: "2019\Recital May2519" gives 2019-05; a day
                # only with its own month: "2012-10-31\November" gives 2012-11, not November's 31st
                year = year or f["year"]
                if month in (None, f["month"]):
                    month, day = f["month"], day or f["day"]
            year, month, day = real_parts(year, month, day)
            precision = (year is not None) + (month is not None) + (day is not None)
            if precision > best_precision:
                best_precision, ctx.year, ctx.month, ctx.day = precision, year, month, day
        return ctx


def _add(items: list[str], value: str) -> None:
    if value.lower() not in (v.lower() for v in items):
        items.append(value)


def _add_place(places: list[str], name: str, place_type: str | None) -> None:
    """'Riverside Zoo (zoo)': one entry per place name, keeping the type if any folder gives one."""
    label = f"{name} ({place_type})" if place_type else name
    for i, existing in enumerate(places):
        if existing.lower() == name.lower() or existing.lower().startswith(name.lower() + " ("):
            if place_type and existing.lower() == name.lower():
                places[i] = label
            return
    places.append(label)
