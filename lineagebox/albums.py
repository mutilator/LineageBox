"""Albums: photos picked by hand, kept in the order the family wants them, with a cover and a caption for each.

A wedding or a reunion kept the way the family wants it, while tours stay rule-based (tours.py). An account makes an
album from the photos it sees (a member: their part of the family, their uploads and what others shared with them; an
admin: anything), and at home without family accounts anyone does. Its maker, or an admin, adds and takes out photos,
puts them in order, picks the cover and writes the album's caption for each photo.

The caption in an album is the album's own: "Grandma, who flew in from Ohio" belongs to the wedding album, while the
photo's own caption (comments.py) is the one everyone who sees the photo shares, on its page, in search and in tours,
and anyone who sees it may change it. Where the album has no words for a photo, the photo's own caption shows instead,
so nothing has to be written twice.

An album is shared like a tour (sharing.py): those it is shared with see it, with the photos its maker may pass on
(album_passed: those of the maker's own part of the family and uploads, never what others shared with the maker),
worked out again whenever it is changed, shared or opened (routes/albums.py). A member's connection has only the
albums that are theirs or shared with them, and of each only the photos they see (access.SCOPED).

Its maker may also say what kind of album it is (its category: "Vacations", "Holidays"), one for each album, so that
the Albums page can show one kind at a time; those it is shared with see it as its maker wrote it.
"""
import json
import re
import sqlite3

from lineagebox import clock, errors, places
from lineagebox.catalog import VISIBLE

MOST = 2000      # photos in one album: a slideshow and a page that still open quickly
NAME = 120       # characters in an album's name
ABOUT = 500      # in the words under its name
CAPTION = 500    # in its caption for one photo
PLACE_NAME = 60  # in the name of where its journey started or ended ("Home", "Grandma's")
CATEGORY = 40    # in the kind of album it is ("Vacations")
SORTS = ("changed", "name")  # the Albums page's orders: the latest changed first (as always), or by name


class Problem(errors.Problem):
    """What was asked of an album can't be done; the message says why, to whoever asked."""


def _words(text, most: int) -> str:
    return " ".join(str(text or "").split())[:most]


def theirs(viewer, album) -> bool:
    """Whether the viewer may change the album: an admin any, a member their own."""
    return viewer.admin or (album is not None and album["account_id"] is not None
                            and album["account_id"] == viewer.account_id)


def create(con: sqlite3.Connection, name: str, account_id: int | None, about: str = "", category: str = "") -> int:
    """A new, empty album; account_id None: the admins' (or, at home, everyone's). Returns its id."""
    name = _words(name, NAME)
    if not name:
        raise Problem("Give the album a name.")
    now = clock.now()
    return con.execute("""INSERT INTO main.album(name, about, account_id, created_at, changed_at, category)
                          VALUES (?, ?, ?, ?, ?, ?)""",
                       (name, _words(about, ABOUT), account_id, now, now, _words(category, CATEGORY))).lastrowid


def get(con: sqlite3.Connection, album_id: int) -> dict | None:
    """One album, as the connection sees it (a member's: only their own and those shared with them)."""
    row = con.execute("SELECT * FROM album WHERE id = ?", (album_id,)).fetchone()
    return dict(row) if row else None


def by_name(con: sqlite3.Connection, name: str, viewer) -> dict | None:
    """The album of this name the viewer may add to, whatever the case of its letters: a member's own; for an admin,
    their own first, then one that is nobody's own (made without accounts), then anyone's (as changeable lists
    them)."""
    if viewer.admin:
        row = con.execute("""SELECT * FROM main.album WHERE lower(name) = lower(?)
                             ORDER BY account_id IS NOT ?, account_id IS NOT NULL, changed_at DESC, id DESC LIMIT 1""",
                          (_words(name, NAME), viewer.account_id)).fetchone()
    else:
        row = con.execute("""SELECT * FROM main.album WHERE lower(name) = lower(?) AND account_id = ?
                             ORDER BY changed_at DESC, id DESC LIMIT 1""",
                          (_words(name, NAME), viewer.account_id)).fetchone()
    return dict(row) if row else None


def changeable(con: sqlite3.Connection, viewer) -> list[dict]:
    """The albums the viewer may add photos to, newest changed first: an admin's are every album (their own
    first, then those made without accounts), a member's their own."""
    if viewer.admin:
        rows = con.execute("""SELECT id, name, account_id FROM main.album
                              ORDER BY account_id IS NOT ?, account_id IS NOT NULL, changed_at DESC, id DESC""",
                           (viewer.account_id,))
    else:
        rows = con.execute("""SELECT id, name, account_id FROM main.album WHERE account_id = ?
                              ORDER BY changed_at DESC, id DESC""", (viewer.account_id,))
    return [dict(r) for r in rows]


def called(con: sqlite3.Connection, album, viewer) -> str:
    """An album as the message about photos put in it says it: “Christmas”, or "Cora's album “Christmas”" when it is
    someone else's, as a name an admin types may be a relative's album. On a connection that sees everyone."""
    name = f"“{album['name']}”"
    if album["account_id"] is None or album["account_id"] == viewer.account_id:
        return name
    maker = con.execute("""SELECT coalesce(p.name, a.email) FROM main.account a
                           LEFT JOIN main.person p ON p.id = a.person_id WHERE a.id = ?""",
                        (album["account_id"],)).fetchone()
    return f"{maker[0]}'s album {name}" if maker else name


def listing(con: sqlite3.Connection) -> list[dict]:
    """Every album the connection sees, newest changed first, each with how many of its photos are there to see and
    its cover (the one picked, else the first)."""
    out = []
    counts = dict(con.execute(f"""SELECT a.album_id, count(*) FROM album_photo a JOIN image i ON i.id = a.image_id
                                  WHERE {VISIBLE} GROUP BY a.album_id"""))
    for r in con.execute("SELECT * FROM album ORDER BY changed_at DESC, id DESC").fetchall():
        out.append({**dict(r), "count": counts.get(r["id"], 0), "cover": cover(con, r)})
    return out


def cover(con: sqlite3.Connection, album) -> str | None:
    """The sha256 of the album's cover, as the connection sees its photos: the one picked, else its first."""
    row = None
    if album["cover_id"] is not None:
        row = con.execute(f"""SELECT i.sha256 FROM album_photo a JOIN image i ON i.id = a.image_id
                              WHERE a.album_id = ? AND a.image_id = ? AND {VISIBLE}""",
                          (album["id"], album["cover_id"])).fetchone()
    if row is None:
        row = con.execute(f"""SELECT i.sha256 FROM album_photo a JOIN image i ON i.id = a.image_id
                              WHERE a.album_id = ? AND {VISIBLE} ORDER BY a.position LIMIT 1""",
                          (album["id"],)).fetchone()
    return row[0] if row else None


def photos(con: sqlite3.Connection, album_id: int) -> list[dict]:
    """The album's photos in their order, as the connection sees them, each with the album's caption for it
    ("caption") and the photo's own family caption ("own")."""
    rows = con.execute(f"""
        SELECT i.id, i.sha256, i.taken_at, i.taken_at_source, i.date_text, i.date_from, i.date_to, i.media,
               i.duration, i.playable, a.position, a.caption,
               (SELECT c.text FROM comment c WHERE c.image_id = i.id AND c.kind = 'caption') AS own
        FROM album_photo a JOIN image i ON i.id = a.image_id
        WHERE a.album_id = ? AND {VISIBLE} ORDER BY a.position, a.added_at""", (album_id,)).fetchall()
    return [dict(r) for r in rows]


def photo_ids(con: sqlite3.Connection, album_id: int) -> list[int]:
    """The ids of the album's photos in their order, as the connection sees them (a photo page's ← →)."""
    return [r[0] for r in con.execute(f"""SELECT i.id FROM album_photo a JOIN image i ON i.id = a.image_id
                                          WHERE a.album_id = ? AND {VISIBLE} ORDER BY a.position, a.added_at""",
                                      (album_id,))]


def _all_ids(con: sqlite3.Connection, album_id: int) -> list[int]:
    """Every photo of the album in its order, also those the one changing it can't see: on a connection that sees
    everything."""
    return [r[0] for r in con.execute("""SELECT image_id FROM main.album_photo WHERE album_id = ?
                                         ORDER BY position, added_at""", (album_id,))]


def _touched(con: sqlite3.Connection, album_id: int) -> None:
    con.execute("UPDATE main.album SET changed_at = ? WHERE id = ?", (clock.now(), album_id))


def add(con: sqlite3.Connection, album_id: int, image_ids) -> int:
    """Add photos at the end of the album, in the order given; those in it already stay where they are. Returns how
    many were added. Raises Problem past MOST photos. On a connection that sees everything; the caller checked that
    the photos are the viewer's to see."""
    there = set(_all_ids(con, album_id))
    new = [i for i in dict.fromkeys(image_ids) if i not in there]
    if len(there) + len(new) > MOST:
        raise Problem(f"An album holds up to {MOST:,} photos; this one has {len(there):,}.")
    start = con.execute("SELECT coalesce(max(position) + 1, 0) FROM main.album_photo WHERE album_id = ?",
                        (album_id,)).fetchone()[0]
    now = clock.now()
    con.executemany("INSERT INTO main.album_photo(album_id, image_id, position, added_at) VALUES (?, ?, ?, ?)",
                    ((album_id, i, start + k, now) for k, i in enumerate(new)))
    if new:
        _touched(con, album_id)
    return len(new)


def remove(con: sqlite3.Connection, album_id: int, image_ids) -> int:
    """Take photos out of the album (the photos themselves stay where they are). Returns how many went."""
    gone = con.execute("""DELETE FROM main.album_photo WHERE album_id = ?
                          AND image_id IN (SELECT value FROM json_each(?))""",
                       (album_id, json.dumps(list(image_ids)))).rowcount
    if gone:
        con.execute("UPDATE main.album SET cover_id = NULL WHERE id = ? AND cover_id NOT IN "
                    "(SELECT image_id FROM main.album_photo WHERE album_id = ?)", (album_id, album_id))
        _touched(con, album_id)
    return gone


def reorder(con: sqlite3.Connection, album_id: int, image_ids) -> None:
    """Put the album's photos in this order. Photos left out of the list (those the one ordering can't see, or added
    meanwhile) keep their order after the others."""
    now = _all_ids(con, album_id)
    there = set(now)
    first = [i for i in dict.fromkeys(image_ids) if i in there]
    order = first + [i for i in now if i not in set(first)]
    con.executemany("UPDATE main.album_photo SET position = ? WHERE album_id = ? AND image_id = ?",
                    ((k, album_id, i) for k, i in enumerate(order)))
    _touched(con, album_id)


def in_date_order(con: sqlite3.Connection, album_id: int) -> list[int]:
    """The album's photos, as the connection sees them, by when they were taken, the earliest first: the order a trip
    was traveled in. Photos with no date at all keep to the end, in the order they are in now."""
    return [r[0] for r in con.execute(f"""SELECT i.id FROM album_photo a JOIN image i ON i.id = a.image_id
                                          WHERE a.album_id = ? AND {VISIBLE}
                                          ORDER BY i.taken_at IS NULL, i.taken_at, a.position, a.added_at""",
                                      (album_id,))]


def set_cover(con: sqlite3.Connection, album_id: int, image_id: int) -> None:
    if image_id not in _all_ids(con, album_id):
        raise Problem("That photo isn't in the album.")
    con.execute("UPDATE main.album SET cover_id = ? WHERE id = ?", (image_id, album_id))
    _touched(con, album_id)


def set_caption(con: sqlite3.Connection, album_id: int, image_id: int, text: str) -> str:
    """The album's words for one of its photos ("" takes them off: the photo's own caption shows again)."""
    text = " ".join(str(text or "").split())[:CAPTION]
    if not con.execute("UPDATE main.album_photo SET caption = ? WHERE album_id = ? AND image_id = ?",
                       (text, album_id, image_id)).rowcount:
        raise Problem("That photo isn't in the album.")
    _touched(con, album_id)
    return text


def rename(con: sqlite3.Connection, album_id: int, name: str, about: str, category: str | None = None,
           known=()) -> None:
    """A new name and words about it, and, unless None, the kind of album it is ("" for none). A category written as
    one already in `known` (those the one changing it sees), whatever the case of its letters, is spelled as that one
    is, so that "vacations" joins "Vacations" on the Albums page."""
    name = _words(name, NAME)
    if not name:
        raise Problem("Give the album a name.")
    con.execute("UPDATE main.album SET name = ?, about = ?, changed_at = ? WHERE id = ?",
                (name, _words(about, ABOUT), clock.now(), album_id))
    if category is not None:
        category = _words(category, CATEGORY)
        category = next((k for k in known if k.casefold() == category.casefold()), category)
        con.execute("UPDATE main.album SET category = ? WHERE id = ?", (category, album_id))


def known_categories(con: sqlite3.Connection) -> list[str]:
    """The kinds of album the connection sees albums of, by name: offered when one is given its kind."""
    return sorted((r[0] for r in con.execute("SELECT DISTINCT category FROM album WHERE category != ''")),
                  key=name_order)


def categories(albums: list[dict]) -> list[dict]:
    """The kinds of these albums, as the Albums page's buttons show them: [{name, count}] by name, those with no
    category left out."""
    counts: dict[str, int] = {}
    for a in albums:
        if a.get("category"):
            counts[a["category"]] = counts.get(a["category"], 0) + 1
    return [{"name": k, "count": n} for k, n in sorted(counts.items(), key=lambda kv: name_order(kv[0]))]


def name_order(name: str) -> tuple:
    """What sorts names as people read them: whatever the case of the letters, and "Trip 2" before "Trip 10"."""
    return tuple((0, int(part), "") if part.isdigit() else (1, 0, part)
                 for part in re.split(r"(\d+)", (name or "").casefold().strip()) if part)


def in_order(albums: list[dict], sort: str) -> list[dict]:
    """The albums in one of the Albums page's orders (SORTS): by name, or as listing() gives them (latest changed
    first)."""
    return sorted(albums, key=lambda a: name_order(a["name"])) if sort == "name" else list(albums)


def out_of_order(photos: list[dict]) -> set[int]:
    """The photos (in the album's order, as photos() gives them) taken before the dated photo ahead of them: those to
    look at when a trip's album should run in the order it was traveled. A date set by hand counts over its whole span
    ("summer 1987"), so it is out of order only when all of it comes before the other's; photos with no date are left
    out of it."""
    out: set[int] = set()
    ahead = None  # the earliest the photo ahead of this one could have been taken
    for p in photos:
        if (span := date_span(p)) is None:
            continue
        if ahead is not None and span[1] < ahead:
            out.add(p["id"])
        ahead = span[0]
    return out


def date_span(photo: dict) -> tuple[str, str] | None:
    """The earliest and latest a photo could have been taken, as text that sorts by time: its date and time, or the
    first and last day of a date set by hand as a span ("summer 1987"); None when it has no date. The album's page
    marks the photos out of order again with these as they are moved (app.js)."""
    if not photo.get("taken_at"):
        return None
    if photo.get("taken_at_source") == "user" and photo.get("date_from") and photo.get("date_to"):
        return photo["date_from"], f"{photo['date_to']}T23:59:59"
    return photo["taken_at"], photo["taken_at"]


def set_end(con: sqlite3.Connection, album_id: int, side: str, lat=None, lon=None, name: str = "") -> None:
    """Where the album's journey started (side "start") or ended ("end"), with no photos needed there: home, mostly
    (journeys.py). The name is what the family calls it; "" names it by its town. lat None takes it away: the journey
    starts (or ends) at its photos again."""
    if side not in ("start", "end"):
        raise Problem("A journey has a start and an end.")
    if lat is None or lon is None:
        lat = lon = None
        name = ""
    else:
        lat, lon = places.check_spot(lat, lon)
    con.execute(f"UPDATE main.album SET {side}_lat = ?, {side}_lon = ?, {side}_name = ? WHERE id = ?",
                (lat, lon, _words(name, PLACE_NAME), album_id))
    _touched(con, album_id)


def delete(con: sqlite3.Connection, album_id: int) -> None:
    """The album goes, with its order and captions and whom it was shared with; its photos stay where they are."""
    con.execute("DELETE FROM main.album WHERE id = ?", (album_id,))


def containing(con: sqlite3.Connection, image_id: int) -> list[dict]:
    """The albums the connection sees that hold this photo (its page lists them)."""
    return [dict(r) for r in con.execute("""SELECT al.id, al.name FROM album al JOIN album_photo a ON a.album_id = al.id
                                            WHERE a.image_id = ? ORDER BY al.name COLLATE NOCASE""", (image_id,))]
