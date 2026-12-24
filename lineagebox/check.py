"""Damaged files: originals a disk has damaged, and previews or thumbnails that are gone (Cleanup → Damaged files).

A failing drive, or a copy made from one, can leave a photo cut short, with a blank (zero-filled) stretch where a
block couldn't be read, or with other bytes than were read when it was cataloged, while its size and date stay the
same, so the scan sees nothing. check() reads every file whole and records what is wrong with it:
- it can't be read;
- a JPEG or PNG is cut short (no end marker after its picture), or doesn't decode (JPEGs are decoded at an eighth
  of their size: every byte of the picture is still read, in a fraction of the time);
- a JPEG's picture data holds BLANK zero bytes in a row, as a lost disk block does and a picture hardly ever: only one
  saved with tables of its own (as most editors and web sites do) may have an even area, a page's white or a black
  background, that comes out so (_even_is_zeros);
- its bytes differ from those it was cataloged with (image.sha256), though its size and date didn't change.
Videos and raw files are checked by their bytes only. A file whose size or date changed is the scan's: it is read
again (ingest.py), and when that can't be done, listed here too. Damaged files are looked at again once a day, and at
once when the disk says they were written to since: a good copy put over one may have its very size and date.

Previews, thumbnails and video frames come from the originals, so one that is gone (a catalog restored without some of
them) is made again on the worker's next pass: rebuild_derivatives() clears the photo's ingest bit, which the ingest
stage looks for (ingest._rebuild), as cleanup.drop_derivatives does.
"""
import hashlib
import io
import os
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from lineagebox import clock, media, retry, settings
from lineagebox.catalog import ON_SHARE
from lineagebox.config import Config
from lineagebox.ingest import STAGE_INGEST

BLANK = 4096  # zero bytes in a row in a JPEG's picture data: a disk block that couldn't be read
WHOLE = 256 * 2**20  # photos up to this size are read into memory whole; anything else a PIECE at a time
PIECE = 2**20
OK_KEY = "damage_ok"  # settings: files someone said are fine as they are
AGAIN_KEY = "damage_looked_again"  # settings: the day damaged files were last looked at again
COMMIT_EVERY = 50
_ZEROS = re.compile(rb"\x00{%d,}" % BLANK)
SECTOR = 512  # bytes a disk loses together, at least


def problem(path: Path, sha256: str, fmt: str) -> str | None:
    """What is wrong with a cataloged file, in words, or None. Photos are read into memory to look at their insides;
    videos and raw files, which can be gigabytes, are hashed a piece at a time. Raises OSError when it can't be read:
    a disk that can't read a block, or a share that dropped meanwhile, which check() tells apart."""
    if fmt in ("jpeg", "png") and path.stat().st_size <= WHOLE:
        data = path.read_bytes()
        if found := _jpeg(data) if fmt == "jpeg" else _png(data):
            return found
        digest = hashlib.sha256(data).hexdigest()
    else:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            while piece := f.read(PIECE):
                h.update(piece)
        digest = h.hexdigest()
    if digest != sha256:
        return "its bytes changed since it was cataloged, though its size and date didn't"
    return None


def _segments(data: bytes):
    """A JPEG's segments up to its first scan: (marker, start of its content, end). They are walked by their lengths, so
    the small picture in its EXIF is not taken for the photo's."""
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:  # markers with no length
            i += 2
            continue
        end = i + 2 + int.from_bytes(data[i + 2:i + 4], "big")
        yield marker, i + 4, end
        if marker == 0xDA:  # start of scan
            return
        i = end


def _scan_data(data: bytes) -> tuple[int, int] | None:
    """Where a JPEG's main picture data is: (start, end) from its first scan to its end marker (end -1 when it has
    none)."""
    return next(((end, data.find(b"\xff\xd9", end)) for marker, _, end in _segments(data) if marker == 0xDA), None)


def _even_is_zeros(data: bytes, start: int, end: int) -> bool:
    """Whether an even area of this JPEG (whose picture data is data[start:end]) may be written as zeros: "nothing changed
    here" is a code of zero bits in the tables it was saved with, for all its colors. The standard tables, which cameras
    use, have no such code for brightness. A picture saved in several passes (progressive) or by arithmetic coding may
    have long ones anyway."""
    first: dict[int, int] = {}  # table -> what its all-zero code (the shortest one's first) stands for
    for marker, at, to in _segments(data):
        if marker == 0xC4:  # Huffman tables: which one, how many codes of each length, and what they stand for
            while at + 17 < to:
                first[data[at]] = data[at + 17]
                at += 17 + sum(data[at + 1:at + 17])
        elif 0xC2 <= marker <= 0xCF and marker != 0xC8:
            return True
        elif marker == 0xDA:
            tables = [data[at + 2 + 2 * k] for k in range(data[at])]  # each color's, for its average and its details
            if any(first.get(t >> 4) != 0 or first.get(0x10 | t & 15) != 0 for t in tables):
                return False
    return True


def _blank(data: bytes, start: int, end: int) -> int | None:
    """The length of a blank stretch in a JPEG's picture data that a disk left, or None. Where an even area may be zeros
    too, only one that begins and ends where a disk's blocks do is taken for damage."""
    runs = [m.span() for m in _ZEROS.finditer(data, start, end)]
    if runs and (_even_is_zeros(data, start, end) or data.find(b"\xff\xda", start, end) >= 0):
        runs = [r for r in runs if r[0] % SECTOR == 0 and r[1] % SECTOR == 0]
    return runs[0][1] - runs[0][0] if runs else None


def _jpeg(data: bytes) -> str | None:
    if not data.startswith(b"\xff\xd8"):
        return "isn't a JPEG any more"
    found = _scan_data(data)
    if found is None:
        return "is cut short, before its picture"
    start, end = found
    if end < 0:
        return "is cut short"
    if (blank := _blank(data, start, end)) is not None:
        return f"has a blank stretch of {blank // 1024} KB in its picture, as a failing disk leaves"
    return _decodes(data, draft=True)


def cut_short(data: bytes, fmt: str) -> bool:
    """Whether a JPEG or PNG ends before its picture does, as one another program is still writing."""
    if fmt == "jpeg":
        found = _scan_data(data)
        return found is None or found[1] < 0
    return fmt == "png" and b"IEND" not in data[-64:]


def _png(data: bytes) -> str | None:
    if b"IEND" not in data[-64:]:
        return "is cut short"
    return _decodes(data)


def _decodes(data: bytes, draft: bool = False) -> str | None:
    """Why the picture doesn't decode, or None. (Being cut short is told by the end marker: Pillow is set to show what
    there is of such a picture, media.py, process-wide, so it is not switched here while other threads decode.)"""
    try:
        with media.open_picture(io.BytesIO(data)) as im:
            if draft:
                im.draft("RGB", (max(1, im.width // 8), max(1, im.height // 8)))
            im.load()
    except Exception as e:
        return f"doesn't decode ({e})"
    return None


def check(con: sqlite3.Connection, cfg: Config, stop=None, every: bool = False, threads: int = 4,
          progress=None) -> tuple[int, int]:
    """Read and check files not checked yet (every: all of them again), and look again at those found damaged. Returns
    (checked, damaged among them), without those looked at again that are damaged still. stop() is asked between files:
    what was checked is kept. progress(done, total) is told as it goes."""
    fine = set(settings.get(con, OK_KEY, []))
    rows = [r for r in con.execute(f"""SELECT f.id, f.path, f.size, f.mtime, f.damage, f.checked_at, i.sha256, i.format
                                       FROM file f JOIN image i ON i.id = f.image_id
                                       WHERE NOT f.missing AND i.error IS NULL AND NOT f.changed
                                       {'' if every else 'AND (f.checked_at IS NULL OR f.damage IS NOT NULL)'}
                                       AND {retry.waiting("check", "f.id")} ORDER BY f.damage IS NOT NULL, f.id""")
            if r["id"] not in fine]
    today = datetime.now().date().isoformat()
    look_again = every or settings.get(con, AGAIN_KEY) != today
    checked = damaged = 0

    def one(r):
        path = cfg.source_path(r["path"])
        try:
            st = path.stat()
        except OSError:
            return r, None, False  # gone: the scan marks it missing
        if st.st_size != r["size"] or abs(st.st_mtime - r["mtime"]) > 2:
            return r, None, False  # changed: ingest reads it again
        if r["damage"] is not None and not look_again and not _written_since(st, r):
            return r, None, False
        try:
            return r, problem(path, r["sha256"], r["format"]), True
        except OSError as e:
            return r, f"can't be read ({e.strerror or e})", None if r["damage"] is None else True

    with ThreadPoolExecutor(max_workers=threads) as pool:
        for start in range(0, len(rows), COMMIT_EVERY):
            if stop is not None and stop():
                break
            # read first, then write in one short transaction: reading 50 videos takes minutes, and holding the write
            # lock that long would lock out the web app and the worker's other stages
            results = list(pool.map(one, rows[start:start + COMMIT_EVERY]))
            unread = [(r, found) for r, found, done in results if done is None]
            again = {i for (i,) in con.execute("SELECT item_id FROM retry WHERE stage = 'check'")} if unread else set()
            for r, found in unread:  # damage only when it can't be read a second time, a while later
                if r["id"] in again:
                    results.append((r, found, True))
            for r, found, done in results:
                if done and (_record(con, r, found) or (every and r["damage"] is not None)):
                    checked += 1
                    damaged += found is not None
            retry.done(con, "check", [r["id"] for r, _, done in results if done])
            con.commit()
            for r, found in unread:
                if r["id"] not in again:
                    retry.later(con, "check", r["id"], found)
            if progress is not None:
                progress(min(start + COMMIT_EVERY, len(rows)), len(rows))
            if len(unread) > len(results) // 2:  # most of them: the share is away, not the files damaged
                break
        else:
            if look_again and rows:
                settings.put(con, AGAIN_KEY, today)
    return checked, damaged


def _written_since(st: os.stat_result, row) -> bool:
    """Whether a damaged file may have been written to since it was checked, whatever its date says. Windows doesn't tell:
    there it is looked at each time, but for one that can't be read, which takes a failing disk long."""
    if os.name == "nt":
        return not row["damage"].startswith("can't be read")
    return st.st_ctime >= datetime.fromisoformat(row["checked_at"]).timestamp()


def _record(con: sqlite3.Connection, r, found: str | None) -> bool:
    """Write down what a check of a file said (found: its damage), unless the file isn't what was checked any more: a photo
    turned or written into meanwhile (writeback.py) keeps its size and date, and is checked later as it is now. False
    when nothing is new, too: damaged still."""
    if found is not None and r["damage"] is not None:  # known: its time stays, by which admins are told of it once
        con.execute("UPDATE file SET damage = ? WHERE id = ? AND damage IS NOT NULL AND damage != ?",
                    (found, r["id"], found))
        return False
    return con.execute("""UPDATE file SET checked_at = ?, damage = ? WHERE id = ? AND path = ? AND size = ? AND mtime = ?
                            AND NOT changed AND (SELECT sha256 FROM image WHERE id = file.image_id) = ?""",
                       (clock.now(), found, r["id"], r["path"], r["size"], r["mtime"], r["sha256"])).rowcount > 0


def missing_derivatives(con: sqlite3.Connection, cfg: Config) -> list[int]:
    """Photos and videos in the library (Live Photos' clips too) whose preview, thumbnail or video frames are gone
    or empty."""
    frames = {}
    for image_id, idx in con.execute("SELECT image_id, idx FROM video_frame"):
        frames.setdefault(image_id, []).append(idx)
    out = []
    for r in con.execute(f"""SELECT i.id, i.sha256, i.media FROM image i WHERE i.stage & {STAGE_INGEST}
                             AND {ON_SHARE}""").fetchall():
        paths = [cfg.preview_path(r["sha256"]), cfg.thumb_path(r["sha256"])]
        if r["media"] == "video":
            paths += [cfg.frame_path(r["sha256"], idx) for idx in frames.get(r["id"], [])]
        if any(not non_empty(p) for p in paths):
            out.append(r["id"])
    return out


def non_empty(path: Path) -> bool:
    """Whether a file is there with something in it (a preview cut off at 0 bytes is gone)."""
    try:
        return path.stat().st_size > 0
    except OSError:
        return False


def rebuild_derivatives(con: sqlite3.Connection, cfg: Config) -> int:
    """Have the worker's next ingest pass make again the previews, thumbnails and frames that are gone. Returns how
    many photos and videos."""
    ids = missing_derivatives(con, cfg)
    con.executemany(f"UPDATE image SET stage = stage & ~{STAGE_INGEST} WHERE id = ?", ((i,) for i in ids))
    con.commit()
    return len(ids)


def damaged(con: sqlite3.Connection, cfg: Config | None = None) -> list[dict]:
    """Damaged files still on the share, with their photo and how many other good copies it has. cfg: count only copies
    that are on the disk now, whole by their size, not those the catalog only thinks are (deleted since the last scan)."""
    rows = con.execute("""SELECT f.id, f.path, f.damage, f.checked_at, f.image_id, i.sha256, i.media, i.taken_at
                           FROM file f JOIN image i ON i.id = f.image_id
                           WHERE f.damage IS NOT NULL AND NOT f.missing ORDER BY f.path""").fetchall()

    def there(copy) -> bool:
        try:
            return cfg is None or cfg.source_path(copy["path"]).stat().st_size == copy["size"]
        except OSError:
            return False
    return [{**dict(r), "good_copies": sum(there(c) for c in con.execute(
        """SELECT path, size FROM file WHERE image_id = ? AND id != ? AND NOT missing AND NOT changed
           AND damage IS NULL""", (r["image_id"], r["id"])).fetchall())} for r in rows]


def mark_fine(con: sqlite3.Connection, file_ids: list[int]) -> None:
    """Files someone looked at and found fine: not listed, nor checked again. One that couldn't be read whole after
    another program saved it isn't read again either: its photo goes on as it is (ingest._not_whole). One saved again
    since the list was shown isn't the file they looked at."""
    ids = [f for f in file_ids if con.execute("UPDATE file SET damage = NULL, changed = 0 WHERE id = ? "
                                              "AND damage IS NOT NULL", (f,)).rowcount]
    settings.put(con, OK_KEY, sorted({*settings.get(con, OK_KEY, []), *ids}))
    con.commit()


def progress(con: sqlite3.Connection) -> dict:
    """How far the checking is: files checked, of how many, and how many are damaged."""
    row = con.execute("""SELECT count(*), count(f.checked_at), count(f.damage) FROM file f JOIN image i ON i.id = f.image_id
                         WHERE NOT f.missing AND i.error IS NULL""").fetchone()
    return {"files": row[0], "checked": row[1], "damaged": row[2]}
