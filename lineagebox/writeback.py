"""Writing what people confirm into the photo files themselves, so that every other program shows the photo the same
way: a rotation, and when an admin asks on a photo's page, what the family gave it (write_family): the names on its
faces, the caption, tags given by hand, a date set by hand and a place put on the map by hand, as the photo's XMP
sidecar holds them (sidecars.py), plus the date and place in its EXIF, where most programs look for them.

ExifTool does the writing: it changes only the tags asked for and keeps everything else in the file, the camera's own
notes included, without compressing the picture again. Only JPEG, TIFF and NEF files are written; other programs read
these tags from them. A PNG is turned by its picture instead (turn_picture, png_turn.py): many programs ignore an
orientation tag in one, and its pixels are kept exactly when saved again.

The catalog knows a photo by the SHA-256 of its bytes, so a written file has a new one. The photo's row takes it, keeping
its faces, names, tags and description, and its preview and thumbnail are made again under the new name. Every whole copy
of the photo on the share is written the same way, so the copies stay one photo; one that isn't as it was cataloged (a
disk spoilt it, or another program changed it) is left as it is, for the checks to say so (_whole).

A change is all or nothing: ExifTool's changed file is made first, without touching the original; then, under the
catalog's write lock (so nothing after it can be refused as busy), each copy is swapped for it, the original kept beside
it until the catalog has the change. Anything that fails puts the originals back, so trying again is always safe. Should
LineageBox be stopped in the middle, a note of what was being swapped (_begin) lets the next start put it right
(settle): the photo's name has a file, the old or the new, all the while.

Two people may change one photo at once, or someone while its date is being written: under the lock, a photo that isn't
as the change was made from any more is left alone (Changed), and the change made again from how it is now.
"""
import contextlib
import functools
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
from pathlib import Path

import numpy as np

from lineagebox import errors, media, png_turn, tools
from lineagebox.config import Config

WRITABLE = {"jpeg", "tiff", "nef"}
PICTURE_TURNED = {"png"}  # turned by their picture (turn_picture), not by a tag
TIMES = 3  # how often a change is made again when the photo changed meanwhile
MEANWHILE = "This photo was changed just now, by someone else or another program. Look at it again, then try again."


class Problem(errors.Problem):
    """A file that cannot be written; the message is shown to the person who asked."""
    status = 409


class Changed(Problem):
    """The photo changed while the change to it was being made: nothing was done."""


def again_if_changed(change):
    """change(con, cfg, image_id, ...) made again from the start when someone else changed the photo meanwhile."""
    @functools.wraps(change)
    def tried(*args, **kwargs):
        for _ in range(TIMES - 1):
            with contextlib.suppress(Changed):
                return change(*args, **kwargs)
        return change(*args, **kwargs)
    return tried


def exiftool() -> str | None:
    return shutil.which("exiftool")


def why_not(image: sqlite3.Row, turn: bool = False) -> str | None:
    """Why this photo's file can't be written (with turn: turned), in words for the page; None when it can."""
    if turn and image["media"] == "photo" and image["format"] in PICTURE_TURNED:
        return None  # its picture is turned here, without ExifTool
    if image["media"] != "photo" or image["format"] not in WRITABLE:
        kind = (image["format"] or "this kind of").upper()
        if turn:
            return f"{kind} files can't be turned here, only JPEG, TIFF, NEF and PNG"
        return f"{kind} files can't be changed here, only JPEG, TIFF and NEF"
    if not exiftool():
        return "LineageBox needs ExifTool to change photo files, and it isn't installed here"
    return None


def write(con: sqlite3.Connection, cfg: Config, image_id: int, tags, turn: int = 0, was: str | None = None) -> str:
    """Write these ExifTool tag assignments (["-Orientation#=6"], or what gives them for a file's path) into every copy of
    the photo, then move the catalog over to the changed file. turn: the quarter turns clockwise (in degrees) this makes
    to the picture as shown, which its faces and preview are turned by. was: the SHA-256 the photo had when the tags
    were worked out. Returns the photo's new SHA-256. Raises Problem, with the files and the catalog unchanged; Changed
    when the photo changed meanwhile."""
    return _write(con, cfg, image_id, lambda path: _changed(path, tags(path) if callable(tags) else tags), turn, was=was)


@again_if_changed
def turn_picture(con: sqlite3.Connection, cfg: Config, image_id: int, degrees: int) -> str:
    """Turn a PNG's picture itself clockwise by 90, 180 or 270 degrees (png_turn.py) in every copy, and move the catalog
    over to the changed file, as write() does. Returns the photo's new SHA-256. Raises Problem."""
    return _write(con, cfg, image_id, lambda path: _turned(path, degrees), degrees, picture=True)


def _write(con: sqlite3.Connection, cfg: Config, image_id: int, change, turn: int, picture: bool = False,
           was: str | None = None) -> str:
    """Put change(path), the changed bytes of each copy, in place of every copy, and the catalog with it."""
    image = con.execute("SELECT * FROM image WHERE id = ?", (image_id,)).fetchone()
    if image is None:
        raise Problem("No such photo.")
    if reason := why_not(image, turn=picture):
        raise Problem(reason)
    if was is not None and image["sha256"] != was:
        raise Changed(MEANWHILE)
    rows = _files(con, image_id)
    if not rows:
        raise Problem("Its file is no longer in the photo folders.")
    stats = _whole(cfg, image, rows)
    files = [f for f in rows if f["id"] in stats]
    paths = {f["id"]: cfg.source_path(f["path"]) for f in files}
    changed = {fid: change(path) for fid, path in paths.items()}  # nothing on the share is touched yet

    first = paths[files[0]["id"]]
    data = changed[files[0]["id"]]
    sha = hashlib.sha256(data).hexdigest()
    decoded = media.decode(data, os.path.splitext(first.name)[1].lower(), cfg.preview_size)
    thumb = media.save_derivatives(decoded.image, cfg.preview_path(sha), cfg.thumb_path(sha), cfg.thumb_size)
    if con.in_transaction:
        con.commit()
    # the catalog's commit is on the disk before the originals go: usually it may be a moment behind (db.connect)
    con.execute("PRAGMA synchronous = FULL")
    note, swapped = None, []  # (the file, its original kept beside it)
    try:
        try:
            con.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            raise Problem("The catalog is busy just now. Try again in a minute.") from None
        now = con.execute("SELECT sha256 FROM image WHERE id = ?", (image_id,)).fetchone()
        if (now is None or now[0] != image["sha256"] or _files(con, image_id) != rows
                or any(_stamp(paths[fid]) != (st.st_size, st.st_mtime_ns) for fid, st in stats.items())):
            raise Changed(MEANWHILE)
        note = _begin(cfg, image_id, sha, {f["path"]: changed[f["id"]] for f in files})
        for f in files:
            path, st = paths[f["id"]], stats[f["id"]]
            swapped.append((path, _swap(path, changed[f["id"]], st)))
            same = hashlib.sha256(changed[f["id"]]).hexdigest() == sha
            # a copy that came out different is read again as a photo of its own on the next pass
            con.execute("UPDATE file SET size = ?, mtime = ?, image_id = CASE WHEN ? THEN image_id END WHERE id = ?",
                        (len(changed[f["id"]]), st.st_mtime, same, f["id"]))
        written = json.dumps([f["id"] for f in files])
        if other := con.execute("SELECT id FROM image WHERE sha256 = ? AND id != ?", (sha, image_id)).fetchone():
            # the changed file is byte for byte a photo already in the catalog: its copies join that one
            con.execute("""UPDATE file SET image_id = ? WHERE image_id = ? AND id IN (SELECT value FROM json_each(?))""",
                        (other[0], image_id, written))
        else:
            con.execute("UPDATE image SET sha256 = ?, width = ?, height = ?, phash = ? WHERE id = ?",
                        (sha, decoded.width, decoded.height, media.phash(thumb), image_id))
            # its other files hold what it was: one not on the share is read again should it come back, and one that is
            # there but isn't whole is checked again
            con.execute("""UPDATE file SET changed = max(changed, missing),
                                              checked_at = CASE WHEN damage IS NULL THEN NULL ELSE checked_at END
                           WHERE image_id = ? AND id NOT IN (SELECT value FROM json_each(?))""", (image_id, written))
        if turn:
            turn_faces(con, image_id, turn)
        con.commit()
    except BaseException as e:
        for path, original in reversed(swapped):  # before the lock is let go: settle() may be waiting for it
            os.replace(original, path)
        _end(note)
        con.rollback()
        _drop_unused(con, cfg, sha)
        if isinstance(e, OSError):
            raise Problem(f"The file could not be changed: {e.strerror or e}. Nothing was changed.") from None
        raise
    finally:
        con.execute("PRAGMA synchronous = NORMAL")
    for _, original in swapped:
        original.unlink(missing_ok=True)
    _end(note)
    if sha != image["sha256"]:
        for old in (cfg.preview_path(image["sha256"]), cfg.thumb_path(image["sha256"]),
                    cfg.sharp_thumb_path(image["sha256"])):
            old.unlink(missing_ok=True)
    return sha


def _files(con: sqlite3.Connection, image_id: int) -> list[tuple]:
    return con.execute("""SELECT id, path, size, mtime, changed, damage FROM file WHERE image_id = ? AND NOT missing
                          ORDER BY id""", (image_id,)).fetchall()


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return st.st_size, st.st_mtime_ns
    except OSError:
        return None


def _whole(cfg: Config, image: sqlite3.Row, files: list) -> dict[int, os.stat_result]:
    """The photo's files to write into, by their ids, with their size and time: those that hold what was cataloged, byte
    for byte. Never a copy a disk spoilt, or another program changed since: the photo, with its names, would go on as
    that one. When no file is as cataloged, those that seem so by their size and time (the only copy, damaged but shown,
    can be turned too)."""
    whole, alike = {}, {}
    for f in files:
        path = cfg.source_path(f["path"])
        try:
            st = path.stat()
            with open(path, "rb") as data:
                if hashlib.file_digest(data, "sha256").hexdigest() == image["sha256"]:
                    whole[f["id"]] = st
                elif st.st_size == f["size"] and abs(st.st_mtime - f["mtime"]) <= 2 and not f["changed"]:
                    alike[f["id"]] = st
        except OSError:  # gone, or not readable now: the scan and the checks see to it
            continue
    if not whole and not alike:
        there = any(_stamp(cfg.source_path(f["path"])) for f in files)
        raise Problem("Its file was changed by another program and hasn't been read again yet. Try again once it has."
                      if there else "Its file is no longer in the photo folders.")
    return whole or alike


@again_if_changed
def write_family(con: sqlite3.Connection, cfg: Config, image_id: int) -> str:
    """Write what the family gave a photo into its file (every copy), as its sidecar says it (sidecars.metadata):
    keywords and names are added to those already in the file, never duplicated; the caption and the face regions
    replace the file's, as people here have the last word; a date set by hand and a place put on the map by hand also
    go into the EXIF, which the camera wrote (the catalog keeps the camera's date). Returns the new SHA-256."""
    from lineagebox import sidecars  # sidecars reads the map's places, which need the settings

    was = _sha(con, image_id)
    meta = sidecars.metadata(con, image_id)
    if meta is None:
        raise Problem("There is nothing to write: no names given by hand, caption, tags, date or place by hand.")
    lines = []
    for k in dict.fromkeys([*meta.tags, *meta.people]):  # -= then += : added once, whatever the file had
        lines += [f"-XMP-dc:Subject-={k}", f"-XMP-dc:Subject+={k}"]
    for p in meta.people:
        lines += [f"-XMP-iptcExt:PersonInImage-={p}", f"-XMP-iptcExt:PersonInImage+={p}"]
    copied = []  # tags copied from the sidecar
    if meta.caption:
        copied.append("-XMP-dc:Description<XMP-dc:Description")  # copied from the sidecar: a caption may have lines
    if meta.faces:
        copied.append("-XMP-mwg-rs:RegionInfo<XMP-mwg-rs:RegionInfo")
    if meta.taken_at:
        _date(meta, lines, copied)
    if meta.gps:
        lat, lon = meta.gps
        copied += ["-XMP-exif:GPSLatitude<XMP-exif:GPSLatitude", "-XMP-exif:GPSLongitude<XMP-exif:GPSLongitude"]
        lines += [f"-EXIF:GPSLatitude={abs(lat):.7f}", f"-EXIF:GPSLatitudeRef={'N' if lat >= 0 else 'S'}",
                  f"-EXIF:GPSLongitude={abs(lon):.7f}", f"-EXIF:GPSLongitudeRef={'E' if lon >= 0 else 'W'}"]
    return _with_sidecar(con, cfg, image_id, meta, lines, copied, was)


def _sha(con: sqlite3.Connection, image_id: int) -> str | None:
    row = con.execute("SELECT sha256 FROM image WHERE id = ?", (image_id,)).fetchone()
    return row and row[0]


@again_if_changed
def write_date(con: sqlite3.Connection, cfg: Config, image_id: int) -> str:
    """Write only a photo's date set by hand into its file (every copy), as write_family() writes it: the date its
    print's back gave it (photo_backs.py). Returns the new SHA-256."""
    from lineagebox import xmp

    image = con.execute("SELECT sha256, taken_at, taken_at_source, date_text, date_from, date_to FROM image WHERE id = ?",
                        (image_id,)).fetchone()
    if image is None or image["taken_at_source"] != "user" or not image["taken_at"]:
        raise Problem("It has no date set by hand to write.")
    meta = xmp.Metadata(taken_at=image["taken_at"], date_text=image["date_text"],
                        date_created=xmp.date_created(image["date_from"], image["date_to"], image["taken_at"]))
    lines, copied = [], []
    _date(meta, lines, copied)
    return _with_sidecar(con, cfg, image_id, meta, lines, copied, image["sha256"])


@again_if_changed
def write_own_date(con: sqlite3.Connection, cfg: Config, image_id: int) -> str:
    """Put a photo's own date back into its file (every copy), where write_date() wrote one that was taken back since:
    the date its camera or scanner wrote there, one another app gave it (in its XMP), or none, when the file had none
    (a folder's date, Google Takeout's: those were never in it). Returns the new SHA-256."""
    from lineagebox import camera_clock, xmp

    image = con.execute("""SELECT sha256, taken_at, taken_at_source, auto_taken_at, auto_taken_at_source,
                                  camera_taken_at FROM image WHERE id = ?""", (image_id,)).fetchone()
    if image is None or image["taken_at_source"] == "user":
        raise Problem("Its date is one set by hand.")
    own = camera_clock.own_date(image)  # as the camera wrote it, though its clock was put right here
    in_file = image["taken_at_source"] == "import" and con.execute(
        """SELECT 1 FROM imported WHERE image_id = ? AND kind = 'date' AND value = ? AND source IN ('xmp', 'iptc')""",
        (image_id, image["taken_at"])).fetchone()
    meta = xmp.Metadata(taken_at=own or (image["taken_at"] if in_file else None))
    lines, copied = [], []
    if meta.taken_at:
        _date(meta, lines, copied)
    else:
        lines += ["-XMP-exif:DateTimeOriginal=", "-XMP-photoshop:DateCreated="]
    if not own:
        lines.append("-EXIF:DateTimeOriginal=")  # after any other for the same tag: the last one counts
    return _with_sidecar(con, cfg, image_id, meta, lines, copied, image["sha256"])


def _date(meta, lines: list, copied: list) -> None:
    copied += ["-XMP-exif:DateTimeOriginal<XMP-exif:DateTimeOriginal",
               "-XMP-photoshop:DateCreated<XMP-photoshop:DateCreated"]
    lines.append(f"-EXIF:DateTimeOriginal={meta.taken_at[:19].replace('-', ':').replace('T', ' ')}")


def _with_sidecar(con: sqlite3.Connection, cfg: Config, image_id: int, meta, lines: list, copied: list,
                  was: str | None) -> str:
    """write() these lines of ExifTool arguments, and the tags copied from a sidecar holding meta. was: the photo's
    SHA-256 when meta was read."""
    from lineagebox import xmp

    work = cfg.data_dir / "tmp"
    work.mkdir(parents=True, exist_ok=True)
    name = f"write-{image_id}-{secrets.token_hex(4)}"  # its own: two people may write into one photo at once
    side, args = work / f"{name}.xmp", work / f"{name}.args"
    if copied:  # never -tagsfromfile alone: with no tags named after it, ExifTool copies every tag of the sidecar,
        lines = [*lines, "-tagsfromfile", str(side), *copied]  # and its lists replace the file's keywords and people
    try:
        side.write_bytes(xmp.packet(meta))
        # through a file of arguments, in UTF-8: names with accents reach ExifTool as they are on every system
        args.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        return write(con, cfg, image_id, ["-@", str(args)], was=was)
    finally:
        side.unlink(missing_ok=True)
        args.unlink(missing_ok=True)


def _changed(path: Path, tags: list[str]) -> bytes:
    """The file's bytes with the tags written, from ExifTool's output: the file itself is not touched."""
    try:
        out = tools.run([exiftool(), "-q", "-q", *tags, "-o", "-", str(path)], timeout=300)
    except tools.Unavailable as e:
        raise Problem(f"The file could not be changed ({e}).") from None  # "exiftool could not be run: ..."
    except tools.TimedOut:
        raise Problem("The file could not be changed: ExifTool took more than 5 minutes.") from None
    except tools.Error as e:
        raise Problem(f"The file could not be changed: {e}") from None
    if not out:
        raise Problem("The file could not be changed: ExifTool wrote nothing.")
    return out


def _turned(path: Path, degrees: int) -> bytes:
    """The PNG's bytes with its picture turned: the file itself is not touched."""
    try:
        return png_turn.turned(path.read_bytes(), degrees)
    except OSError as e:
        raise Problem(f"The file could not be read: {e.strerror or e}. Nothing was changed.") from None
    except png_turn.CantTurn as e:
        raise Problem(str(e)) from None


def _beside(path: Path) -> tuple[Path, Path]:
    """Where a file's changed form is made, and its original kept. The names start with a dot and end in .part, which the
    scan never reads, should LineageBox be stopped half way."""
    return tuple(path.with_name(f".lineagebox-{what}-{path.name}.part") for what in ("new", "original"))


def _swap(path: Path, data: bytes, st: os.stat_result) -> Path:
    """Put data in path's place in one step, keeping the original beside it (returned): its name always has a file."""
    new, original = _beside(path)
    try:
        # on the disk before the original makes way, as that is deleted once the catalog has the change: a file renamed
        # into place may otherwise sit in memory a while, and a power cut would leave neither
        _save_as(new, data, st)
        original.unlink(missing_ok=True)
        try:
            os.link(path, original)  # the same file under a second name: nothing is copied
        except OSError:  # a share or card that has no such thing
            _save_as(original, path.read_bytes(), st)
        os.replace(new, path)
        tools.sync_folder(path.parent)
    except BaseException:  # not swapped: only what was made beside it to clear away
        for made in (new, original):
            with contextlib.suppress(OSError):
                made.unlink(missing_ok=True)
        raise
    return original


def _save_as(path: Path, data: bytes, st: os.stat_result) -> None:
    """A file written to the disk, with another's time, mode and owner (st)."""
    with open(path, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))  # the file's own time, as ExifTool's -P keeps it
    if hasattr(os, "geteuid") and os.geteuid() == 0:  # as root: still the share's owner's file, as a 720p copy is
        with contextlib.suppress(OSError):
            os.chown(path, st.st_uid, st.st_gid)
    with contextlib.suppress(OSError):  # a share mounted with fixed modes refuses this, and needs nothing
        os.chmod(path, st.st_mode & 0o7777)


def _begin(cfg: Config, image_id: int, sha: str, changed: dict[str, bytes]) -> Path:
    """A note, in the data folder, of the files about to be swapped (their paths and changed bytes): for settle(), should
    LineageBox be stopped before the catalog and the files agree again. Taken away with _end()."""
    note = cfg.data_dir / "tmp" / f"writing-{image_id}-{secrets.token_hex(4)}.json"
    note.parent.mkdir(parents=True, exist_ok=True)
    with open(note, "w", encoding="utf-8") as f:
        json.dump({"image": image_id, "sha256": sha,
                   "files": {path: hashlib.sha256(data).hexdigest() for path, data in changed.items()}}, f)
        f.flush()
        os.fsync(f.fileno())
    tools.sync_folder(note.parent)
    return note


def _end(note: Path | None) -> None:
    if note is not None:
        with contextlib.suppress(OSError):
            note.unlink()


def settle(con: sqlite3.Connection, cfg: Config) -> int:
    """Put right the photos LineageBox was writing into when it was stopped (the power went, Docker's kill): the originals
    back in place, unless the catalog has the change; then they are deleted. Called when the web app and the copies
    service start: the worker, in Docker, may only read the photo folders. Returns how many photos."""
    done = 0
    for note in sorted((cfg.data_dir / "tmp").glob("writing-*.json")):
        con.commit()
        try:
            con.execute("BEGIN IMMEDIATE")  # another process may be writing just now: it holds this until its files agree
        except sqlite3.OperationalError as e:  # busy for long: no reason not to start
            print(f"{note.name}: what was being written into a photo's file is still to be put right ({e})", flush=True)
            continue
        try:
            try:
                left = json.loads(note.read_text(encoding="utf-8"))
            except FileNotFoundError:
                continue
            except ValueError:  # cut off as it was written: no file had been touched yet
                left = {"image": None, "sha256": "", "files": {}}
            for rel, digest in left["files"].items():
                path = cfg.source_path(rel)
                new, original = _beside(path)
                row = con.execute("SELECT i.sha256 FROM file f JOIN image i ON i.id = f.image_id WHERE f.path = ?",
                                  (rel,)).fetchone()
                known = (row[0] if row else _sha(con, left["image"])) == digest  # the catalog has the change
                # a file that is neither, nor gone, wasn't swapped yet, or another program changed it since: it stays
                if not known and original.exists() and (
                        not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() == digest):
                    os.replace(original, path)
                for made in (new, original):
                    made.unlink(missing_ok=True)
            note.unlink()
            _drop_unused(con, cfg, left["sha256"])
            done += 1
        except OSError as e:  # the photo folders away, or not to be written to: again at the next start
            print(f"{note.name}: what was being written into a photo's file is still to be put right "
                  f"({e.strerror or e})", flush=True)
        finally:
            con.rollback()
    return done


def _drop_unused(con: sqlite3.Connection, cfg: Config, sha: str) -> None:
    """The preview and thumbnail made for a change that didn't happen, unless another photo has those bytes."""
    if not con.execute("SELECT 1 FROM image WHERE sha256 = ?", (sha,)).fetchone():
        for made in (cfg.preview_path(sha), cfg.thumb_path(sha)):
            made.unlink(missing_ok=True)


def turn_faces(con: sqlite3.Connection, image_id: int, turn: int) -> None:
    """Turn the faces' boxes and landmarks (fractions of the picture's width and height) with the picture."""
    def point(x, y):  # where (x, y) is after the turn, clockwise
        return {90: (1 - y, x), 180: (1 - x, 1 - y), 270: (y, 1 - x)}[turn]

    for f in con.execute("SELECT id, x1, y1, x2, y2, landmarks FROM face WHERE image_id = ?", (image_id,)).fetchall():
        (ax, ay), (bx, by) = point(f["x1"], f["y1"]), point(f["x2"], f["y2"])
        landmarks = f["landmarks"]
        if landmarks is not None:
            k = np.frombuffer(landmarks, np.float32).reshape(-1, 2)
            landmarks = np.array([point(x, y) for x, y in k], np.float32).tobytes()
        con.execute("UPDATE face SET x1 = ?, y1 = ?, x2 = ?, y2 = ?, landmarks = ? WHERE id = ?",
                    (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by), landmarks, f["id"]))

