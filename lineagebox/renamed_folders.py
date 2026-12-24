"""A folder renamed or moved on the share goes on as the folder it was.

Folders are known by their paths, so one renamed in Explorer is, to the scan, a folder whose files are gone and a new
folder. Ingest knows the photos by their contents, wherever they are; what people set for the folder itself (what its name
means, that it is hidden from members, whom it is shared with, where it is on the map) would stay behind on the old name,
and a paper added to "Medical papers", hidden as "Medical", would be seen by members.

So the scan notes the folders that lost all their files (note), if anything was set for them, and once the new files are
read, a new folder with the same photos under the same names takes it all over (carry_over). It must hold most of what
was in the old one, little else, and nothing from longer ago: photos sorted into a folder that was there already leave
that one as it is. Its files' rows go along too, so a reorganized file's first folder (from_folder_id) does as well.
"""
import json
import sqlite3
from collections import Counter
from datetime import datetime, timedelta

from lineagebox import settings

KEY = "vanished_folders"  # settings: {folder's id: [when its files were found gone, how many]}, until they are found
KEPT = timedelta(days=30)   # how long they are looked for
COPIED = timedelta(days=1)  # a folder moved to another disk is there before it is gone here
_MEANING = "kind", "place", "place_type", "event", "people_hint", "year", "month", "day"  # and source: 'user'
_BELOW = "path > :p || '/' AND path < :p || '0'"  # '0' comes right after '/': by the index, which LIKE can't use


def note(con: sqlite3.Connection, file_ids: list[int], now: str) -> None:
    """The scan found these files gone: remember the folders that have none left and something set for them. Doesn't
    commit."""
    gone = Counter()
    for (path,) in con.execute("""SELECT path FROM file WHERE id IN (SELECT value FROM json_each(?))
                                  AND image_id IS NOT NULL""", (json.dumps(file_ids),)):
        while path := path.rpartition("/")[0]:
            gone[path] += 1
    if not gone:
        return
    found = {str(d["id"]): [now, gone[d["path"]]] for d in con.execute("""
        SELECT id, path FROM folder WHERE path IN (SELECT value FROM json_each(?)) AND (source = 'user' OR hidden
          OR id IN (SELECT folder_id FROM folder_place) OR id IN (SELECT folder_id FROM share)
          OR id IN (SELECT folder_a FROM kept_copies) OR id IN (SELECT folder_b FROM kept_copies)
          OR id IN (SELECT folder_id FROM file WHERE missing AND from_folder_id IS NOT NULL))""",
        (json.dumps(list(gone)),)).fetchall() if not _present(con, d["path"])}
    if found:
        settings.put(con, KEY, {**settings.get(con, KEY, {}), **found}, commit=False)


def carry_over(con: sqlite3.Connection) -> int:
    """Give what was set for the folders noted to the ones their photos are in now. Once the files found are read; those
    not found yet are looked for again on the next passes. Returns how many went on under another name."""
    if not settings.get(con, KEY):
        return 0
    con.execute("BEGIN IMMEDIATE")
    try:
        wait, moves = {}, []
        for folder_id, (when, many) in settings.get(con, KEY, {}).items():
            old = con.execute("SELECT * FROM folder WHERE id = ?", (int(folder_id),)).fetchone()
            if old is None or _present(con, old["path"]):  # it is back
                continue
            if move := _now_in(con, old["path"], many, datetime.fromisoformat(when) - COPIED):
                moves.append((old, *move))
            elif datetime.now() - datetime.fromisoformat(when) < KEPT:
                wait[folder_id] = [when, many]
        for old, new, _ in moves:
            _take_over(con, old, new)
        # one taken out of a hidden folder leaves the rows there: its photos stay hidden until someone shows them
        rows = {o: n for old, new, files in moves if not _out_of_hidden(con, old, new) for o, n in files.items()}
        for old_file, new_file in rows.items():
            _move_row(con, old_file, new_file)
        for old, *_ in moves:
            _leave_blank(con, old)
        if wait:
            settings.put(con, KEY, wait, commit=False)
        else:
            settings.forget(con, KEY)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    from lineagebox import folders  # it needs more of LineageBox than the scan, which this belongs to
    for old, new, _ in moves:
        if old["source"] == "user":
            folders.date_from_folders(con, folders.images_under(con, new["id"]))
    return len(moves)


def _present(con: sqlite3.Connection, path: str) -> int:
    return con.execute(f"SELECT count(*) FROM file WHERE {_BELOW} AND NOT missing", {"p": path}).fetchone()[0]


def _now_in(con: sqlite3.Connection, path: str, many: int, since: datetime) -> tuple[sqlite3.Row, dict] | None:
    """The folder that a vanished one (path, which had this many photos) is now, and which file of its is which there
    (their ids); None if there is no such folder."""
    found: dict[str, dict[int, int]] = {}
    for r in con.execute(f"""SELECT o.id, o.path, n.id AS new_id, n.path AS new_path
                             FROM (SELECT * FROM file WHERE {_BELOW} AND missing AND removed_at IS NULL) o
                             JOIN file n ON n.image_id = o.image_id AND NOT n.missing ORDER BY n.path""", {"p": path}):
        name = r["path"][len(path):]  # with the folders below it, and the / before them
        if r["new_path"].endswith(name):
            found.setdefault(r["new_path"][:-len(name)], {})[r["id"]] = r["new_id"]
    for new_path, files in sorted(found.items(), key=lambda f: -len(f[1])):
        there = _present(con, new_path)
        older = con.execute(f"SELECT 1 FROM file WHERE {_BELOW} AND NOT missing AND last_seen < :since LIMIT 1",
                            {"p": new_path, "since": since.isoformat(timespec="seconds")}).fetchone()
        new = con.execute("SELECT * FROM folder WHERE path = ?", (new_path,)).fetchone()
        if new is not None and older is None and 2 * len(files) > max(many, there):
            return new, files
    return None


def _out_of_hidden(con: sqlite3.Connection, old: sqlite3.Row, new: sqlite3.Row) -> bool:
    return any(old["path"].startswith(f"{p}/") and not new["path"].startswith(f"{p}/")
               for (p,) in con.execute("SELECT path FROM folder WHERE hidden"))


def _take_over(con: sqlite3.Connection, old: sqlite3.Row, new: sqlite3.Row) -> None:
    """What people set for a folder, on the one it is now; what someone set there already stays."""
    ids = {"old": old["id"], "new": new["id"]}
    if old["source"] == "user" and new["source"] != "user":
        con.execute(f"UPDATE folder SET {', '.join(f'{k} = ?' for k in _MEANING)}, source = 'user' WHERE id = ?",
                    (*(old[k] for k in _MEANING), new["id"]))
    if old["hidden"]:
        con.execute("UPDATE folder SET hidden = 1 WHERE id = :new", ids)
    con.execute("""INSERT OR IGNORE INTO folder_place(folder_id, lat, lon, account_id, at, name)
                   SELECT :new, lat, lon, account_id, at, name FROM folder_place WHERE folder_id = :old""", ids)
    con.execute("DELETE FROM folder_place WHERE folder_id = :old", ids)
    con.execute("UPDATE OR IGNORE share SET folder_id = :new WHERE folder_id = :old", ids)
    con.execute("DELETE FROM share WHERE folder_id = :old", ids)
    for a, b, at in con.execute("SELECT * FROM kept_copies WHERE :old IN (folder_a, folder_b)", ids).fetchall():
        pair = sorted(new["id"] if f == old["id"] else f for f in (a, b))
        if pair[0] != pair[1]:
            con.execute("INSERT OR IGNORE INTO kept_copies(folder_a, folder_b, kept_at) VALUES (?, ?, ?)", (*pair, at))
    con.execute("DELETE FROM kept_copies WHERE :old IN (folder_a, folder_b)", ids)


def _move_row(con: sqlite3.Connection, old_file: int, new_file: int) -> None:
    """The file found at the new place is the one that is gone from the old: its row goes there, with what is known of it
    (looked at for damage, fine as it is), and no photo stays hidden by a folder that isn't there any more."""
    new = con.execute("SELECT path, folder_id, size, mtime, last_seen FROM file WHERE id = ?", (new_file,)).fetchone()
    if new is None:  # it was two folders' (copies of each other, both gone): the first has it
        return
    con.execute("DELETE FROM file WHERE id = ?", (new_file,))
    con.execute("""UPDATE file SET path = ?, folder_id = ?, size = ?, mtime = ?, last_seen = ?, missing = 0, error = NULL,
                          damage = CASE WHEN changed THEN NULL ELSE damage END,
                          checked_at = CASE WHEN changed THEN NULL ELSE checked_at END, changed = 0 WHERE id = ?""",
                (*new, old_file))


def _leave_blank(con: sqlite3.Connection, old: sqlite3.Row) -> None:
    """The old name means nothing any more, should there be a folder of that name again. Not while a photo that isn't in
    the new folder was in this one (removed by Cleanup, or moved away before): it stays hidden by it."""
    if con.execute(f"""SELECT 1 FROM file WHERE {_BELOW} UNION ALL
                       SELECT 1 FROM file WHERE from_folder_id IN (SELECT id FROM folder WHERE path = :p OR {_BELOW})
                       LIMIT 1""", {"p": old["path"]}).fetchone() is None:
        con.execute(f"UPDATE folder SET {', '.join(f'{k} = NULL' for k in _MEANING)}, source = 'auto', hidden = 0 "
                    "WHERE id = ?", (old["id"],))
