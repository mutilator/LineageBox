"""Stage 1: walk the watched folders and record folders, photos, videos, sound recordings and papers (PDFs, Word
files...: papers.py). No file contents are read.

Paths are relative to the share, so every watched folder's files sit in one folder tree: the share is the root folder
(''), with the watched folders, and any folders on the way to them, below it.

How a path is tied to its photo:
- A file known by its size and time is the photo it was read as.
- One whose size or time changed (another program saved it again) is only marked changed: it goes on as its photo, with
  the size and time it was read with, until ingest has read it again and can tell whether the picture is the same.
- A file gone from its path is marked missing and keeps its photo, for when it comes back. A path found under another
  name is a new file: ingest knows its photo by its contents, and a folder renamed whole by its photos
  (renamed_folders.py).
- A file Cleanup removed that is back at its path was put back by hand. While what was removed is still in the Removed
  folder, though, the one found is another file of the same name (a scanner that starts again from scan001): it gets a
  row of its own, and the removed one will be put back beside it, under the next free name.
- What happened to a file while the folders were being walked (Cleanup removed it, or put it back) is as that left it.

Folders ending in -Removed hold what cleanup removed (cleanup.removed_folder) and are never walked, nor are the
system's own (SYSTEM_FOLDERS). A folder that can't be listed keeps its files as they were, and so does a watched folder
that had files and now lists none, or hardly any: it is taken to be offline (an unmounted drive or share looks like an
empty folder, and a file put there while it was gone must not make all the others look deleted). Everywhere else, what
is gone is marked missing. A name that isn't readable text (an old Windows or Mac wrote it in letters of its own) can't
be kept in the catalog: that file or folder is left out and named.

While a reorganization moves the files (reorganize.py), the folders are left alone; a scan that was looking through
them when it began throws away what it found, which no longer is where it found it.
"""
import fnmatch
import json
import os
import sqlite3
import stat
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from lineagebox import papers, video
from lineagebox.catalog import under
from lineagebox.config import Config

# The same file time read on a Linux server (nanoseconds) and on a Windows PC over the network (100 ns) differs in the
# last digits; measured on the library LineageBox was developed on, over a hundred photos looked changed when the
# catalog moved from one to the other.
MTIME_SLACK = 0.001
# Folders systems keep on a disk for themselves, which hold nothing of anyone's and often can't be listed
SYSTEM_FOLDERS = {"lost+found", "system volume information", "$recycle.bin"}


@dataclass
class ScanStats:
    folders: int = 0
    files: int = 0
    new: int = 0
    changed: int = 0
    missing: int = 0
    errors: list[str] = field(default_factory=list)  # what couldn't be looked at: what the catalog has there stays
    away: bool = False  # a watched folder is missing or offline, or the files are being moved: what is gone can't be told
    unnamed: list[str] = field(default_factory=list)  # files and folders left out: their names aren't readable text
    left_alone: bool = False  # a reorganization is moving the files: nothing was looked through this time
    refused: list[str] = field(default_factory=list)  # folders LineageBox may not read, each with whose it is
    unreached: list[str] = field(default_factory=list)  # what else kept a folder from being looked through, in words

    @property
    def trouble(self) -> str | None:
        """Why photo folders weren't looked through, for the red note on the Status page; None when they all were."""
        said = [may_not_read(self.refused)] if self.refused else []
        said += self.unreached[:MOST_SAID]
        if (more := len(self.unreached) - MOST_SAID) > 0:
            said.append(f"The same goes for {more:,} more folders.")
        return " ".join(said) or None


MOST_SAID = 3  # folders named in one note: a whole tree nobody may read would fill the page
# settings: the watched folders that had photos and now list none, or hardly any, each with whether someone has said
# that they emptied it (settings.emptied). An emptied folder and a disk that is away look the same from here
EMPTY_KEY = "folders_empty"


def may_not_read(folders: list[str]) -> str:
    """The commonest mistake with Docker, in plain words: the photos belong to another user than LineageBox's."""
    me = f"runs as user {os.geteuid()}:{os.getegid()}, which may not read" if hasattr(os, "geteuid") else "may not read"
    named = ", ".join(folders[:MOST_SAID])
    if (more := len(folders) - MOST_SAID) > 0:
        named += f" and {more:,} more folders"
    user = " (PUID and PGID)" if hasattr(os, "geteuid") else ""
    return f"LineageBox {me} {named}. Run it as the user the photos belong to{user}, or let its user read them."


def whose(path: Path) -> str:
    """A folder's path with the user it belongs to, as numbers: "/photos/local (it belongs to 1026:100)"."""
    try:
        st = os.stat(path)
    except OSError:
        return path.as_posix()
    return f"{path.as_posix()} (it belongs to {st.st_uid}:{st.st_gid})" if hasattr(os, "geteuid") else path.as_posix()


def why_unread(path: Path) -> str | None:
    """Why a folder can't be listed now, in plain words; None when it can."""
    try:
        with os.scandir(path):
            return None
    except PermissionError:
        return may_not_read([whose(path)])
    except OSError as e:
        return f"{path.as_posix()} can't be read ({e.strerror or e})."


def _there(root: Path, watched: str) -> Path | None:
    """None when the watched folder is there to be read, or isn't there at all; else the folder on the way to it that
    LineageBox may not go into. Raises FileNotFoundError when it isn't there."""
    path = root
    for part in watched.split("/"):
        try:
            if not stat.S_ISDIR(os.stat(path / part).st_mode):
                raise FileNotFoundError(path / part)
        except PermissionError:
            return path
        except OSError:
            raise FileNotFoundError(path / part) from None
        path /= part
    return None


def is_ignored(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns)


def own_folders(cfg: Config) -> set[str]:
    """LineageBox's own folders as paths of the photo folders ('/' separated), when they are inside them: never
    scanned, or its previews, frames and face crops would become photos (settings.folder_path refuses to watch them)."""
    out = set()
    root = cfg.share_root.resolve()
    for own in (cfg.data_dir, cfg.models_dir):
        try:
            out.add(Path(own).resolve().relative_to(root).as_posix())
        except ValueError:  # elsewhere, as it should be
            pass
    return out


def _own_ids(cfg: Config) -> set[tuple[int, int]]:
    """The same folders as (device, inode). In Docker the catalog is /data, and the folder holding it can be mounted as
    a photo folder too (PHOTOS set to one that holds everything): there it has another path, but is the same folder."""
    out = set()
    for own in (cfg.data_dir, cfg.models_dir):
        try:
            st = os.stat(own)
        except OSError:
            continue
        if st.st_ino:  # a file system without inode numbers can't tell folders apart this way
            out.add((st.st_dev, st.st_ino))
    return out


def _is_own(entry: os.DirEntry, ids: set[tuple[int, int]]) -> bool:
    if not ids or entry.inode() not in {ino for _, ino in ids}:  # inode() is free on Linux, so only a match costs a stat
        return False
    st = os.stat(entry.path, follow_symlinks=False)
    return (st.st_dev, st.st_ino) in ids


def _readable(name: str) -> bool:
    """Whether a name is text the catalog can hold: a name in another encoding than the system's (Latin-1 from an old
    Windows) comes from the disk with stand-ins for its bytes, which no database takes."""
    try:
        name.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def scan(con: sqlite3.Connection, cfg: Config) -> ScanStats:
    if not cfg.share_root.is_dir():
        raise FileNotFoundError(f"the photo folders can't be reached: {cfg.share_root}")
    if not cfg.folders:
        raise ValueError("no folders are watched")
    # they need more of LineageBox than the scan does, or this module first
    from lineagebox import renamed_folders, reorganize, settings
    now = datetime.now().isoformat(timespec="seconds")
    stats = ScanStats()
    if reorganize.busy(con):
        stats.errors.append(reorganize.BUSY)
        stats.away = stats.left_alone = True
        return stats
    moves = reorganize.mark(con)
    # as they were before the walk: what is missing or removed after it and wasn't then went while it ran, and the other
    # way round
    missing_before = {r[0] for r in con.execute("SELECT id FROM file WHERE missing")}
    con.commit()
    # Walk first, then write: a walk of a slow disk takes minutes, and writing as it went held the database (and
    # every change made on the web pages) for all of that time.
    found_folders = [("", None, "", False)]  # (path with '/' on every system, parent path, name, ignored)
    own = own_folders(cfg)  # the catalog's and the face models' folders, if they are in the photo folders
    own_ids = _own_ids(cfg)
    found_files = []                         # (path, folder path, size, mtime)
    unseen = []                              # folders and files that couldn't be looked at
    wanted = {*cfg.image_extensions, *cfg.video_extensions, *cfg.audio_extensions, *cfg.document_extensions}
    said_empty = settings.get(con, EMPTY_KEY, {})
    empty, let_go = [], []                   # watched folders that look empty, and those someone said they emptied
    for watched in cfg.folders:
        parent, parts = "", watched.split("/")
        for depth in range(1, len(parts)):  # folders between the share and the watched folder
            found_folders.append(("/".join(parts[:depth]), parent, parts[depth - 1], False))
            parent = "/".join(parts[:depth])
        where = (cfg.share_root / watched).as_posix()
        try:
            closed = _there(cfg.share_root, watched)
        except FileNotFoundError:
            stats.errors.append(f"{watched}: not found")
            stats.away = True
            unseen.append(watched)
            stats.unreached.append(f"{where} isn't there. Was it moved or renamed, or is its disk or share not "
                                   "connected? If it is gone for good, stop watching it in Settings → Watched folders.")
            continue
        if closed is not None:
            stats.errors.append(f"{watched}: no permission to go into {closed.as_posix()}")
            stats.refused.append(whose(closed))
            stats.away = True
            unseen.append(watched)
            continue
        before, unread = len(found_files), len(stats.refused) + len(stats.unreached)
        stack = [(watched, parent, False)]  # (path, parent path, parent ignored)
        while stack:
            rel, parent, parent_ignored = stack.pop()
            name = rel.rpartition("/")[2]
            ignored = parent_ignored or (rel != watched and is_ignored(name, cfg.ignore_dirs))
            found_folders.append((rel, parent, name, ignored))
            stats.folders += 1
            try:
                entries = list(os.scandir(cfg.share_root / rel))
            except OSError as e:
                stats.errors.append(f"{rel}: {e}")
                unseen.append(rel)
                if ignored or name.lower() in settings.SKIP_ON_SHARE:
                    pass  # holds no photos of anyone's, so nobody has to do anything about it
                elif isinstance(e, PermissionError):
                    stats.refused.append(whose(cfg.share_root / rel))
                else:
                    stats.unreached.append(f"{(cfg.share_root / rel).as_posix()} can't be read ({e.strerror or e}).")
                continue
            closed = False
            for entry in entries:
                try:
                    if not _readable(entry.name):
                        if os.path.splitext(entry.name)[1].lower() in wanted or entry.is_dir(follow_symlinks=False):
                            stats.unnamed.append(f"{rel}/{entry.name}".encode("utf-8", "replace").decode())
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if (not entry.name.lower().endswith("-removed") and f"{rel}/{entry.name}" not in own
                                and entry.name.lower() not in SYSTEM_FOLDERS and not _is_own(entry, own_ids)):
                            stack.append((f"{rel}/{entry.name}", rel, ignored))
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if os.path.splitext(entry.name)[1].lower() not in wanted or video.is_copy(entry.name):
                        continue  # not a photo, video or paper, or the 720p copy LineageBox made of a video
                    st = entry.stat()
                except OSError as e:
                    stats.errors.append(f"{entry.path}: {e}")
                    unseen.append(f"{rel}/{entry.name}")
                    if isinstance(e, PermissionError) and not closed and not ignored:
                        closed = True  # a folder that may be listed but not gone into: all its files say the same
                        stats.refused.append(whose(cfg.share_root / rel))
                    continue
                if papers.too_small(entry.name, st.st_size):
                    continue  # a text file too small to be a paper: as if it were no paper's kind of file
                stats.files += 1
                found_files.append((f"{rel}/{entry.name}", rel, st.st_size, st.st_mtime))
        found = len(found_files) - before
        listed = len(stats.refused) + len(stats.unreached) == unread  # else why it lists nothing is said already
        offline = looks_offline(found, known := _known_files(con, watched))
        if offline and listed and said_empty.get(watched):
            let_go.append(watched)
        elif offline:
            seen = (f"only {found:,} of the {known:,} photos and videos it had" if found
                    else f"no photos or videos found, but {known:,} were there before")
            stats.errors.append(f"{watched}: {seen}. Is its disk or share connected? Nothing in it is marked missing "
                                "until it is back.")
            stats.away = True
            unseen.append(watched)
            if listed:
                empty.append(watched)
                stats.unreached.append(f"{where}: {seen}. Is its disk or share connected? Nothing in it is marked "
                                       "missing until it is back. If you emptied it yourself, say so in Settings → "
                                       "Watched folders.")

    con.commit()
    con.execute("BEGIN IMMEDIATE")  # files moved by a reorganization after this wait for what follows to be written
    if reorganize.mark(con) != moves:
        con.rollback()
        stats.errors.append(reorganize.MOVED)
        stats.away = stats.left_alone = True
        return stats
    # read under the lock: Cleanup or a turned photo may have changed any of them since the walk began
    folders = {r["path"]: r for r in con.execute("SELECT id, path, ignored, source FROM folder")}
    files = {r["path"]: r for r in con.execute("""SELECT id, path, image_id, size, mtime, changed, damage, missing,
                                                         removed_at, removed_path FROM file""")}
    paths = {f[0] for f in found_files}
    folder_ids, seen, back, changed = {}, set(), [], []
    for path, parent, name, ignored in found_folders:  # parents come before their folders
        folder_ids[path] = _upsert_folder(con, folders, path, folder_ids.get(parent), name, ignored)
    for path, folder, size, mtime in found_files:
        row = files.get(path)
        if row is not None and row["removed_at"] is not None:
            if row["id"] not in missing_before:  # Cleanup removed it after the walk had seen it
                continue
            if os.path.exists(cfg.share_root / row["removed_path"]):  # still there: this is another file of its name
                _step_aside(con, cfg, row, files, paths)
                row = None
        if row is None:
            con.execute("INSERT INTO file(path, folder_id, size, mtime, last_seen) VALUES (?, ?, ?, ?, ?)",
                        (path, folder_ids[folder], size, mtime, now))
            stats.new += 1
            continue
        seen.add(row["id"])
        if row["missing"] or row["removed_at"] is not None:
            back.append(row["id"])
        if ((row["size"] != size or abs(row["mtime"] - mtime) > MTIME_SLACK)
                and not (row["changed"] and row["damage"] is None)):  # waiting to be read already
            if row["image_id"] is None:  # not read yet, or its folder is one of ignore_dirs: nothing to go on as
                con.execute("UPDATE file SET size = ?, mtime = ? WHERE id = ?", (size, mtime, row["id"]))
            changed.append(row["id"])

    # A file missing or removed that is back at its path (put back by hand) is simply in the library again. Only those
    # rows are written: rewriting every row each pass, for when it was last seen, wrote megabytes for nothing.
    con.executemany("""UPDATE file SET last_seen = ?, missing = 0, removed_at = NULL, removed_path = NULL,
                       removed_reason = NULL, removed_batch = NULL WHERE id = ?""", ((now, i) for i in back))
    _mark_changed(con, changed)
    stats.changed = len(changed)
    # Files of a folder that is no longer watched go missing too: they leave the catalog's pages, and come back if it
    # is watched again.
    under_unseen = tuple(f"{u}/" for u in unseen)
    gone = [r["id"] for r in files.values()
            if not r["missing"] and r["id"] not in seen and r["path"] not in unseen
            and not r["path"].startswith(under_unseen)
            and r["id"] not in missing_before]  # put back from Removed after the walk had passed its folder
    con.executemany("UPDATE file SET missing = 1 WHERE id = ?", ((i,) for i in gone))
    stats.missing = len(gone)
    renamed_folders.note(con, gone, now)
    said_empty = settings.get(con, EMPTY_KEY, {})  # someone may have said so while the folders were walked
    if said_empty != (now_empty := {w: bool(said_empty.get(w)) for w in empty}):
        settings.put(con, EMPTY_KEY, now_empty, commit=False)
    con.commit()
    return stats


def _mark_changed(con: sqlite3.Connection, file_ids: list[int]) -> None:
    """These files were saved again by another program: read again by ingest, and checked again for damage. What was
    said or tried of the old contents (damaged, fine as it is, ffmpeg took too long) says nothing of the new."""
    if not file_ids:
        return
    from lineagebox import check, retry, settings  # settings looks things up with this module
    con.executemany("""UPDATE file SET changed = 1, error = NULL, checked_at = NULL, damage = NULL WHERE id = ?""",
                    ((i,) for i in file_ids))
    for stage in ("ingest", "check"):
        retry.done(con, stage, file_ids)
    fine = settings.get(con, check.OK_KEY, [])
    if not set(fine).isdisjoint(file_ids):
        settings.put(con, check.OK_KEY, sorted(set(fine) - set(file_ids)), commit=False)


def _step_aside(con: sqlite3.Connection, cfg: Config, row, files: dict, paths: set[str]) -> None:
    """A removed file's old path is taken by another file: it will go back beside that one, as "scan001 (2).jpg", with
    its Live Photo's clip under the same name (live.clips_beside finds it by that)."""
    from lineagebox import live
    beside = [row["path"], *(r[0] for r in con.execute(
        "SELECT path FROM file WHERE id IN (SELECT value FROM json_each(?))",
        (json.dumps(live.clips_beside(con, row["id"], removed=True)),)))]

    def named(path: str, n: int) -> str:
        stem, ext = os.path.splitext(path)
        return f"{stem} ({n}){ext}"

    def taken(path: str) -> bool:
        return path in files or path in paths or os.path.exists(cfg.share_root / path)
    n = 2
    while any(taken(named(p, n)) for p in beside):
        n += 1
    for path in beside:
        con.execute("UPDATE file SET path = ? WHERE path = ?", (named(path, n), path))
        files[named(path, n)] = files.pop(path)


def looks_offline(found: int, known: int) -> bool:
    """A watched folder whose disk or share is gone: none of the files it had, or under a tenth of many."""
    return known > 0 and (found == 0 or (known >= 50 and found < known // 10))


def reachable(con: sqlite3.Connection, cfg: Config, watched: str) -> bool:
    """Whether a watched folder that had files can be written to now: an unmounted drive or share is an empty folder,
    and what is written there is hidden once it is mounted again."""
    try:
        with os.scandir(cfg.share_root / watched) as entries:
            empty = next(entries, None) is None
    except OSError:
        return False
    return not (empty and _known_files(con, watched))


def away(con: sqlite3.Connection, cfg: Config, rel: str) -> str | None:
    """The watched folder a cataloged file is in, when its disk or share is gone just now (reachable()): no other file
    in it can be read either, so a stage leaves them all for its next pass. None while it is there."""
    watched = watched_folder(cfg, rel)
    return watched if watched and not reachable(con, cfg, watched) else None


def watched_folder(cfg: Config, rel: str) -> str | None:
    """The watched folder a cataloged file is in."""
    return max((w for w in cfg.folders if f"{rel}/".startswith(f"{w}/")), key=len, default=None)


def _known_files(con, folder: str) -> int:
    return con.execute("SELECT count(*) FROM file WHERE NOT missing AND path LIKE ? ESCAPE '!'",
                       (under(folder),)).fetchone()[0]


def _upsert_folder(con, folders: dict, path, parent_id, name, ignored) -> int:
    row = folders.get(path)
    if row is None:
        folder_id = con.execute("INSERT INTO folder(path, parent_id, name, ignored) VALUES (?, ?, ?, ?)",
                                (path, parent_id, name, int(ignored))).lastrowid
        folders[path] = {"id": folder_id, "path": path, "ignored": int(ignored), "source": "auto"}
        return folder_id
    if row["source"] != "user" and bool(row["ignored"]) != ignored:
        con.execute("UPDATE folder SET ignored = ? WHERE id = ?", (int(ignored), row["id"]))
    return row["id"]
