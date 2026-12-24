"""Cleanup: move photos, or single copies of them, to the Removed folder next to their watched folder; restore; empty.

A removed file keeps its path under the Removed folder (Photos/2012/x.jpg -> Photos-Removed/2012/x.jpg, see
removed_folder for watched folders that are a mount of their own) and is marked missing, so it drops out of every page,
the search and People. It can be restored until the Removed folders are emptied: empty_removed() is the only thing in
LineageBox that deletes a photo. Nothing here runs on its own; every removal is something the user selected on a cleanup
page.

What LineageBox made from a photo (preview, thumbnail, video frames, face crops, a video's 720p copy) is deleted once
the photo is gone for good: emptied from Removed, or deleted on the share by hand (drop_derivatives, after each scan).
The scan never walks the Removed folders, so a file deleted there by hand is noticed by forget_deleted() instead,
which the worker runs after each clean scan.

A video's 720p copy (copies.py) goes wherever its video goes, unless another copy of the video stays in the library:
then the 720p copy moves next to that one, so the video still plays.
"""
import hashlib
import json
import os
import re
import stat
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from lineagebox import check, clock, dates, dedup, live, media, mounts, scan, search, sidecars, video
from lineagebox.catalog import VISIBLE, under
from lineagebox.config import Config
from lineagebox.faces import usable_faces_sql
from lineagebox.folders import FolderIndex
from lineagebox.ingest import STAGE_INGEST

CHUNK = 200  # files per write transaction
REMOVED_INSIDE = "LineageBox-Removed"  # the Removed folder of a watched folder that is a mount of its own


@dataclass
class Moved:
    moved: int = 0  # files
    photos: set[int] = field(default_factory=set)  # whose files those are
    errors: list[str] = field(default_factory=list)


# ---- removing and restoring ----------------------------------------------------------------------------------------

def remove_files(con: sqlite3.Connection, cfg: Config, file_ids: list[int], reason: str,
                 keep_last_copy: bool = True, pages_in: str | None = "") -> Moved:
    """Move these files to the Removed folder. With keep_last_copy, a photo's only remaining copy is never moved, and
    only a copy that is on the disk now, whole, counts as another (_whole_copies): the catalog goes on listing files
    of a disk that died or a folder renamed since. A Live Photo's clip beside a file (live.py) goes with it, but for
    its only copy with keep_last_copy.

    The later pages of a paper scanned page by page (historical.py) go with its first page once no copy of that stays:
    they are in no list of their own, and nothing would lead to them. pages_in: the folder those pages have to be in
    (a member's uploads; "" for anywhere, None for none to go): with any elsewhere, the first page stays.

    Where each file is about to go is written down (removed_path, without removed_at) before the files of a chunk
    move: if the web app is stopped half way (an update, the power), settle() still knows what is in the Removed
    folder."""
    settle(con, cfg)
    batch, result, images = time.time_ns() // 1_000_000, Moved(), set()
    con.commit()
    for start in range(0, len(file_ids), CHUNK):
        chunk = list(file_ids[start:start + CHUNK])
        whole = _whole_copies(con, cfg, chunk) if keep_last_copy else None  # the disk is asked before the lock is held
        con.execute("BEGIN IMMEDIATE")
        try:
            going = _going(con, cfg, chunk, reason, batch, whole, pages_in, result)
            con.commit()
        except BaseException:
            con.rollback()
            raise
        con.execute("BEGIN IMMEDIATE")  # the last-copy check and the move happen while no one else can write
        stayed = set()
        try:
            for f, target, goes_with in going:
                row = con.execute("SELECT path, missing FROM file WHERE id = ?", (f["id"],)).fetchone()
                problem = None
                if goes_with in stayed:
                    problem = ""
                elif row is None or row["missing"] or row["path"] != f["path"]:
                    problem = "it was moved or changed just now"
                elif whole is not None and not _stay(con, whole.get(f["id"])):
                    problem = _why_kept(con, f, whole.get(f["id"]))
                else:
                    try:
                        move_file(cfg.share_root / f["path"], cfg.share_root / target,
                                  like=cfg.share_root / watched_folder(cfg, f["path"]))
                    except OSError as e:
                        problem = e.strerror or str(e)
                if problem is not None:
                    stayed.add(f["id"])
                    _stays_after_all(con, f["id"], target)
                    if problem:
                        result.errors.append(f"{f['path']}: {problem}")
                    continue
                _what_goes_with_it(con, cfg, f, target, result)
                con.execute("""UPDATE file SET missing = 1, removed_at = ?, removed_path = ?, removed_reason = ?,
                                               removed_batch = ? WHERE id = ?""",
                            (_batch_time(batch), target, reason, batch, f["id"]))
                images.add(f["image_id"])
                if f["live_of"] is None:  # a Live Photo's clip is part of its photo
                    result.moved += 1
                    result.photos.add(f["image_id"])
        finally:
            con.commit()  # whatever was moved is recorded, even if something unexpected stopped the loop
    _after_change(con, images)
    return result


def _going(con: sqlite3.Connection, cfg: Config, file_ids: list[int], reason: str, batch: int,
           whole: dict[int, dict[int, str | None] | None] | None, pages_in: str | None, result: Moved) -> list[tuple]:
    """Write down where each of these files, and what goes with it, is about to go. Returns (file, its new path, the
    file it goes with or None) in the order to move them; what stays is in result's errors. whole: _whole_copies, to
    keep the last copy of each."""
    going, taken, removed_to = [], set(), {}
    todo = [(fid, None) for fid in file_ids]
    while todo:
        fid, goes_with = todo.pop(0)
        f = con.execute("""SELECT f.id, f.path, f.image_id, i.live_of FROM file f
                           LEFT JOIN image i ON i.id = f.image_id
                           WHERE f.id = ? AND NOT f.missing AND f.removed_path IS NULL""", (fid,)).fetchone()
        if f is None:
            continue
        if whole is not None and not _stay(con, whole.get(fid)):
            # a clip's only copy stays too: its still has a copy elsewhere, so the photo is kept, and emptying the
            # Removed folders would delete the clip for good
            if goes_with is None:
                result.errors.append(f"{f['path']}: {_why_kept(con, f, whole.get(f['id']))}")
            continue
        pages = _later_pages(con, f)
        if any(p["id"] not in file_ids and (pages_in is None or pages_in and not p["path"].startswith(pages_in + "/"))
               for p in pages):
            result.errors.append(f"{f['path']}: kept, as the other pages of its document would be lost from view: "
                                 "take them out of the document first")
            continue
        watched = watched_folder(cfg, f["path"])
        if watched not in removed_to:
            removed_to[watched] = removed_folder(cfg, watched)
        target = _free_name(cfg.share_root, f"{removed_to[watched]}{f['path'][len(watched):]}", taken)
        taken.add(target.lower())
        con.execute("UPDATE file SET removed_path = ?, removed_reason = ?, removed_batch = ? WHERE id = ?",
                    (target, reason, batch, fid))
        going.append((f, target, goes_with))
        todo[:0] = [(i, fid) for i in (*live.clips_beside(con, fid), *(p["id"] for p in pages))]
    return going


def _later_pages(con: sqlite3.Connection, f: sqlite3.Row) -> list[sqlite3.Row]:
    """The files of a paper's later pages, when this is the last file of its first page in the library."""
    return con.execute("""SELECT p.id, p.path FROM file p JOIN image i ON i.id = p.image_id
                          WHERE i.page_of = :image AND NOT p.missing AND p.removed_path IS NULL
                          AND NOT EXISTS (SELECT 1 FROM file o WHERE o.image_id = :image AND o.id != :file
                                          AND NOT o.missing AND o.removed_path IS NULL) ORDER BY p.path""",
                       {"image": f["image_id"], "file": f["id"]}).fetchall()


def _stays_after_all(con: sqlite3.Connection, file_id: int, target: str) -> None:
    con.execute("""UPDATE file SET removed_path = NULL, removed_reason = NULL, removed_batch = NULL
                   WHERE id = ? AND removed_path = ? AND removed_at IS NULL""", (file_id, target))


def _batch_time(batch: int) -> str:
    """When a cleanup step was made: its number is the time in milliseconds."""
    return datetime.fromtimestamp(batch / 1000).isoformat(timespec="seconds")


def settle(con: sqlite3.Connection, cfg: Config) -> int:
    """Finish what a removal wrote down and didn't get to record, as LineageBox was stopped while it moved the files:
    those in the Removed folder are removed ones like any other (put back or emptied there), and those still in their
    folder stay. Done before each removal, as the web app starts and after each of the worker's scans. Returns how
    many turned out to be removed."""
    rows = con.execute("""SELECT id, path, size, mtime, damage, image_id, removed_path, removed_batch FROM file
                          WHERE removed_path IS NOT NULL AND removed_at IS NULL""").fetchall()
    if not rows:
        return 0
    moved, stayed = [], []
    for f in rows:
        if _is_file(cfg, f["removed_path"]) and _on_disk(cfg, f) is None:
            moved.append(f)
        elif _is_file(cfg, f["path"]) or scan.reachable(con, cfg, watched_folder(cfg, f["path"])):
            stayed.append(f)
        # else its disk is away just now: looked at again next time
    images = set()
    con.commit()
    con.execute("BEGIN IMMEDIATE")
    try:
        for f in moved:  # unless the removal was still going, and recorded it itself meanwhile
            if con.execute("""UPDATE file SET missing = 1, removed_at = ?
                              WHERE id = ? AND removed_path = ? AND removed_at IS NULL""",
                           (_batch_time(f["removed_batch"]), f["id"], f["removed_path"])).rowcount:
                _what_goes_with_it(con, cfg, f, f["removed_path"], Moved())
                images.add(f["image_id"])
        for f in stayed:  # unless the removal going on moved it since, and was stopped before it recorded that
            if not _is_file(cfg, f["removed_path"]) or _on_disk(cfg, f) is not None:
                _stays_after_all(con, f["id"], f["removed_path"])
    finally:
        con.commit()
    _after_change(con, images - {None})
    return len(images)


def _what_goes_with_it(con: sqlite3.Connection, cfg: Config, f: sqlite3.Row, target: str, result: Moved) -> None:
    """Move what lies beside a file that went to the Removed folder: its sidecar, and a video's 720p copy, which goes
    next to another copy of the video that stays."""
    if video.copy_path(cfg.share_root / f["path"]).is_file():
        staying = con.execute("""SELECT path FROM file WHERE image_id = ? AND id != ? AND NOT missing
                                 AND removed_path IS NULL ORDER BY length(path), path""", (f["image_id"], f["id"]))
        _move_copy(cfg, f["path"], next((p for (p,) in staying.fetchall() if _is_file(cfg, p)), target), result)
    _move_sidecar(cfg, f["path"], target, result)


# ---- whether another copy is really there ----------------------------------------------------------------------------

def _is_file(cfg: Config, path: str) -> bool:
    return os.path.isfile(cfg.share_root / path)  # no, too, for one that can't be looked at


def _on_disk(cfg: Config, f: sqlite3.Row) -> os.stat_result | None:
    """The file as the disk has it, when it is there as the catalog lists it: the same size and time. A changed one
    isn't known to hold the same picture until the worker has read it."""
    try:
        st = os.stat(cfg.share_root / f["path"])
    except OSError:
        return None
    same = stat.S_ISREG(st.st_mode) and st.st_size == f["size"] and abs(st.st_mtime - f["mtime"]) <= scan.MTIME_SLACK
    return st if same else None


def _as_read(cfg: Config, path: str, sha256: str) -> bool:
    """Whether a file found damaged holds the very bytes it was cataloged with: the photo came here damaged (cut short
    by the disk or the program it was copied from), every copy of it is so, and none is better than another. Not
    asked of a big file, a video say: it would be read whole while someone waits."""
    try:
        file = cfg.share_root / path
        return file.stat().st_size <= check.WHOLE and hashlib.sha256(file.read_bytes()).hexdigest() == sha256
    except OSError:
        return False


def _whole(con: sqlite3.Connection, cfg: Config, image_id: int, but: int | None = None,
           as_read: bool = True) -> dict[int, tuple[str | None, os.stat_result]]:
    """The files of a photo that are on the disk now, whole as far as is known, and aren't on their way to the Removed
    folder, each with its damage and what the disk says of it. One check.py found damaged isn't whole, unless (as_read)
    it is as it was read. but: leaving out this file."""
    rows = con.execute("""SELECT f.id, f.path, f.size, f.mtime, f.damage, i.sha256 FROM file f
                          JOIN image i ON i.id = f.image_id WHERE f.image_id = ? AND f.id IS NOT ? AND NOT f.missing
                          AND f.removed_path IS NULL AND NOT f.changed""", (image_id, but)).fetchall()
    return {f["id"]: (f["damage"], st) for f in rows if (f["damage"] is None or as_read)
            and (st := _on_disk(cfg, f)) is not None
            and (f["damage"] is None or _as_read(cfg, f["path"], f["sha256"]))}


def _whole_copies(con: sqlite3.Connection, cfg: Config, file_ids: list[int]) -> dict[int, dict[int, str | None] | None]:
    """For each of these files, and the Live Photo clips beside them, the other copies of it that are on the disk
    now, whole, each with its damage (_stay). One file listed under two paths (a folder mounted twice) is no copy of
    itself: both go when it goes, where of two names for one file on the disk (hard links) the other stays. None for a
    file saved again since it was read: it may be the only one of another picture now."""
    out = {}
    for fid in dict.fromkeys(i for f in file_ids for i in (f, *live.clips_beside(con, f))):
        f = con.execute("SELECT id, path, size, mtime, image_id FROM file WHERE id = ? AND image_id IS NOT NULL",
                        (fid,)).fetchone()
        if f is None:
            continue
        others = _whole(con, cfg, f["image_id"], but=fid)
        try:
            own = os.stat(cfg.share_root / f["path"]) if others else None
        except OSError:  # gone itself: the move will say so
            own = None
        if own is not None and _on_disk(cfg, f) is None:
            out[fid] = None
            continue
        out[fid] = {i: damage for i, (damage, st) in others.items()
                    if own is None or not (own.st_ino and own.st_nlink < 2 and os.path.samestat(own, st))}
    return out


def _stay(con: sqlite3.Connection, copies: dict[int, str | None] | None) -> bool:
    """Whether one of these copies (_whole_copies), seen on the disk just now, is still to stay in the library, with
    no damage found since."""
    return bool(copies) and any(r["damage"] == copies[r["id"]] for r in con.execute(
        """SELECT id, damage FROM file WHERE id IN (SELECT value FROM json_each(?)) AND NOT missing
           AND removed_path IS NULL""", (json.dumps(sorted(copies)),)).fetchall())


def _why_kept(con: sqlite3.Connection, f: sqlite3.Row, copies: dict[int, str | None] | None) -> str:
    if copies is None:
        return "kept, as it is new or was changed, and hasn't been read again yet"
    other = con.execute("SELECT 1 FROM file WHERE image_id = ? AND id != ? AND NOT missing AND removed_path IS NULL",
                        (f["image_id"], f["id"])).fetchone()
    return ("kept, as its other copy is damaged or no longer there" if other else "kept, it is the only copy")


def remove_images(con: sqlite3.Connection, cfg: Config, image_ids: list[int], reason: str,
                  similar: bool = False) -> Moved:
    """Remove photos entirely: every copy of each. similar: as similar shots, of which another stays; one is kept when
    those that would stay of its group aren't on the disk any more, or are damaged (_nothing_stays_for)."""
    kept = _nothing_stays_for(con, cfg, image_ids) if similar else {}
    ids = [r[0] for r in _in(con, "SELECT id FROM file WHERE NOT missing AND image_id IN ({})",
                             [i for i in image_ids if i not in kept])]
    result = remove_files(con, cfg, ids, reason, keep_last_copy=False)
    result.errors[:0] = [f"{path}: kept, as the photo that would stay instead is damaged or no longer there"
                         for path in kept.values()]
    return result


def remove_copies(con: sqlite3.Connection, cfg: Config, remove_from: int, keep_in: int) -> Moved:
    """Remove the copies in folder remove_from of photos that also have a copy in folder keep_in. With both the same
    folder, remove its extra copies (one is kept per photo: the shortest name of those not damaged)."""
    rows = con.execute("""SELECT a.id, a.image_id FROM file a WHERE a.folder_id = ? AND NOT a.missing
                          AND EXISTS (SELECT 1 FROM file b WHERE b.image_id = a.image_id AND b.id != a.id
                                      AND b.folder_id = ? AND NOT b.missing)
                          ORDER BY a.image_id, a.damage IS NOT NULL, length(a.path), a.path""",
                       (remove_from, keep_in)).fetchall()
    if remove_from == keep_in:
        seen, ids = set(), []
        for r in rows:
            if r["image_id"] in seen:
                ids.append(r["id"])
            seen.add(r["image_id"])
    else:
        ids = [r["id"] for r in rows]
    a, b = _folder_path(con, remove_from), _folder_path(con, keep_in)
    reason = f"extra copies in {a}" if remove_from == keep_in else f"copies in {a} (kept in {b})"
    return remove_files(con, cfg, ids, reason)


def restore(con: sqlite3.Connection, cfg: Config, file_ids: list[int] | None = None, batch: int | None = None) -> Moved:
    """Move removed files back to where they were in the library, each with the Live Photo clip, or the pages of its
    paper, removed with it (from one of those pages: the whole paper, which it is found by)."""
    if batch is not None:
        file_ids = [r[0] for r in con.execute("SELECT id FROM file WHERE removed_batch = ? AND removed_at IS NOT NULL",
                                              (batch,))]
    result, images = Moved(), set()
    con.commit()
    for start in range(0, len(file_ids or []), CHUNK):
        con.execute("BEGIN IMMEDIATE")
        try:
            todo = list(file_ids[start:start + CHUNK])
            while todo:
                fid = todo.pop(0)
                f = con.execute("""SELECT f.id, f.path, f.image_id, f.removed_path, f.removed_batch, i.live_of,
                                          coalesce(i.page_of, i.id) AS paper FROM file f
                                   LEFT JOIN image i ON i.id = f.image_id
                                   WHERE f.id = ? AND f.removed_at IS NOT NULL""", (fid,)).fetchone()
                if f is None:
                    continue
                beside = live.clips_beside(con, fid, removed=True)
                pages = [r[0] for r in con.execute("SELECT id FROM image WHERE page_of = ?", (f["paper"],))]
                if pages and not con.execute("SELECT 1 FROM file WHERE image_id = ? AND NOT missing",
                                             (f["paper"],)).fetchone():
                    beside += [r[0] for r in _in(con, """SELECT id FROM file WHERE image_id IN ({}) AND id != ?
                                                         AND removed_at IS NOT NULL AND removed_batch IS ?""",
                                                 [f["paper"], *pages], fid, f["removed_batch"])]
                try:
                    move_file(cfg.share_root / f["removed_path"], cfg.share_root / f["path"],
                          like=cfg.share_root / watched_folder(cfg, f["path"]))
                except OSError as e:
                    result.errors.append(f"{f['path']}: {e.strerror or e}")
                    continue
                _move_copy(cfg, f["removed_path"], f["path"], result)
                _move_sidecar(cfg, f["removed_path"], f["path"], result)
                con.execute("""UPDATE file SET missing = 0, removed_at = NULL, removed_path = NULL, removed_reason = NULL,
                                               removed_batch = NULL WHERE id = ?""", (fid,))
                images.add(f["image_id"])
                if f["live_of"] is None:
                    result.moved += 1
                    result.photos.add(f["image_id"])
                todo[:0] = beside
        finally:
            con.commit()
    _after_change(con, images)
    return result


def empty_removed(con: sqlite3.Connection, cfg: Config) -> Moved:
    """Delete everything cleanup moved to the Removed folders. This cannot be undone. What can't be reached now stays
    listed, and so does a photo that went as a copy, or as a similar shot, when what was to stay isn't there after all
    (_last_of_all)."""
    settle(con, cfg)
    result, deleted, images, emptied, away, near = Moved(), [], set(), set(), {}, _Near(con)
    for r in con.execute("""SELECT f.id, f.path, f.image_id, f.removed_path, f.removed_reason, f.damage, i.sha256
                            FROM file f LEFT JOIN image i ON i.id = f.image_id
                            WHERE f.removed_at IS NOT NULL ORDER BY f.id""").fetchall():
        watched = watched_folder(cfg, r["path"])
        if watched not in away and not _is_file(cfg, r["removed_path"]):  # deleted by hand, or not to be seen now
            away[watched] = _removed_away(con, cfg, watched, r["removed_path"])
            if away[watched]:
                result.errors.append(f"{watched}: its disk or share isn't connected just now, so what was removed "
                                     "from it is still there")
        if away.get(watched) and not _is_file(cfg, r["removed_path"]):
            continue
        if _last_of_all(con, cfg, r, near):
            result.errors.append(f"{r['removed_path']}: kept, as the photo that was to stay in the library is damaged "
                                 "or no longer there: restore this one")
            continue
        try:
            (cfg.share_root / r["removed_path"]).unlink(missing_ok=True)
            video.copy_path(cfg.share_root / r["removed_path"]).unlink(missing_ok=True)
            sidecars.path_for(cfg.share_root / r["removed_path"]).unlink(missing_ok=True)  # it was the photo's
            deleted.append(r["id"])
            images.add(r["image_id"])
            emptied.add((cfg.share_root / r["removed_path"]).parent)
        except OSError as e:
            result.errors.append(f"{r['removed_path']}: {e.strerror or e}")
    result.moved = _forget(con, deleted)
    _pages_apart(con, images)
    for folder in sorted(emptied, key=lambda p: -len(p.parts)):  # leave no empty folders behind, but keep X-Removed
        while not folder.name.lower().endswith("-removed") and folder.is_dir() and not os.listdir(folder):
            folder.rmdir()
            folder = folder.parent
    drop_derivatives(con, cfg)
    return result


def _forget(con: sqlite3.Connection, file_ids: list[int], cfg: Config | None = None) -> int:
    """Drop the rows of removed files that are deleted now; one put back meanwhile keeps its row, and with cfg so does
    one that is in its Removed folder after all (put back and removed again since it was looked for). Returns how
    many."""
    gone = 0
    for start in range(0, len(file_ids), CHUNK):
        chunk = file_ids[start:start + CHUNK]
        if cfg is not None:
            con.commit()
            con.execute("BEGIN IMMEDIATE")  # nothing is moved in or out of Removed until they are dropped
            chunk = [r["id"] for r in _in(con, "SELECT id, removed_path FROM file WHERE removed_path IS NOT NULL "
                                               "AND id IN ({})", chunk)
                     if not (cfg.share_root / r["removed_path"]).exists()]
        gone += con.execute(f"DELETE FROM file WHERE removed_at IS NOT NULL AND id IN ({','.join('?' * len(chunk))})",
                            chunk).rowcount
        con.commit()
    return gone


def _pages_apart(con: sqlite3.Connection, images: set[int]) -> None:
    """Papers whose first page is gone for good (one of images, just deleted, or with no file left of it), and later
    pages still in the library: each of those is a document of its own again, with its words. Nothing else in the site
    would lead to them."""
    from lineagebox import historical
    apart = set()
    for (paper_id,) in con.execute("""
            SELECT DISTINCT i.page_of FROM image i JOIN file f ON f.image_id = i.id AND NOT f.missing
            WHERE i.page_of IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM file o WHERE o.image_id = i.page_of AND (NOT o.missing OR o.removed_at IS NOT NULL
                    OR i.page_of NOT IN (SELECT value FROM json_each(?))))""",
                                   (json.dumps(sorted(images - {None})),)).fetchall():
        for page in con.execute("""SELECT n, image_id FROM paper_page WHERE paper_id = ? AND n > 1
                                   AND image_id IS NOT NULL ORDER BY n DESC""", (paper_id,)).fetchall():
            apart.add(historical.take_out(con, paper_id, page["n"]))
        con.execute("UPDATE image SET page_of = NULL WHERE page_of = ?", (paper_id,))
        con.commit()
    _after_change(con, apart)


def _removed_away(con: sqlite3.Connection, cfg: Config, watched: str, removed_path: str) -> bool:
    """Whether a watched folder's Removed folder can't be seen now: its disk or share isn't connected, and every file
    would look deleted already."""
    if watched in cfg.folders:
        return not scan.reachable(con, cfg, watched)
    parts = removed_path.split("/")  # no longer watched: its Removed folder itself has to be there
    top = next((n for n, p in enumerate(parts, 1) if p.lower().endswith("-removed")), len(parts) - 1)
    return not cfg.share_root.joinpath(*parts[:top]).is_dir()


# What a removal says of copies, of which another stayed: Empty looks once more whether it is still there. Similar
# shots' reasons begin with SIMILAR (cleanup_similar.html too).
COPIES = ("copies in ", "extra copies in ", "a copy removed ")
SIMILAR = "similar shots"


def _last_of_all(con: sqlite3.Connection, cfg: Config, r: sqlite3.Row, near: "_Near") -> bool:
    """Whether emptying the Removed folders would delete the only whole file of a photo the family means to have: the
    catalog still lists it in the library, or it was removed as a copy or a similar shot, and what was to stay is
    damaged or gone without having been removed here. A damaged file isn't kept for a damaged one, only when it is all
    there is."""
    if r["image_id"] is None or _whole(con, cfg, r["image_id"]):
        return False
    others = con.execute("SELECT path, missing, removed_at, removed_reason FROM file WHERE image_id = ? AND id != ?",
                         (r["image_id"], r["id"])).fetchall()
    if any(not o["missing"] for o in others):
        return (r["damage"] is None or _as_read(cfg, r["removed_path"], r["sha256"])
                or not any(_is_file(cfg, o["path"]) for o in others if not o["missing"]))
    reason = r["removed_reason"] or ""
    if reason.startswith(COPIES):
        on_purpose = any(o["removed_at"] and not (o["removed_reason"] or "").startswith(COPIES) for o in others)
        return any(o["removed_at"] is None for o in others) and not on_purpose
    if reason.startswith(SIMILAR):
        stayed = [i for i in near.to(r["image_id"]) if con.execute(
            "SELECT count(*) > 0 AND count(removed_at) = 0 FROM file WHERE image_id = ?", (i,)).fetchone()[0]]
        return bool(stayed) and not any(_whole(con, cfg, i, as_read=r["damage"] is not None) for i in stayed)
    return False


class _Near:
    """The photos that look like a photo and were taken the same day, as dedup.py groups them, those no longer in the
    library too: the groups themselves are made anew once a photo is gone. Read once, when first asked."""

    def __init__(self, con: sqlite3.Connection):
        self.con, self.rows, self.at = con, None, {}

    def to(self, image_id: int) -> list[int]:
        if self.rows is None:
            self.rows = self.con.execute("""SELECT id, phash, CASE WHEN taken_at_source IS NOT 'mtime'
                                                                   THEN substr(taken_at, 1, 10) END AS day
                                            FROM image WHERE phash IS NOT NULL AND media = 'photo'""").fetchall()
            self.at = {r["id"]: n for n, r in enumerate(self.rows)}
            self.hashes = np.array([r["phash"] for r in self.rows], dtype=np.int64).view(np.uint64)
        if (n := self.at.get(image_id)) is None:
            return []
        day = self.rows[n]["day"]
        close = np.nonzero(np.bitwise_count(self.hashes ^ self.hashes[n]) <= dedup.MAX_DISTANCE)[0]
        return [self.rows[m]["id"] for m in close
                if m != n and (day is None or self.rows[m]["day"] is None or self.rows[m]["day"] == day)]


def forget_deleted(con: sqlite3.Connection, cfg: Config) -> int:
    """Forget the files someone deleted from a Removed folder themselves, over the share or with the drive in another
    machine. The scan never walks those folders, so nothing else notices they are gone: their rows would go on
    claiming room on the storage meter, Cleanup would go on offering to put them back, and what was made from the
    photos would be kept for a file that can never come back. The rows are dropped as Empty drops them, and the
    worker's drop_derivatives then deletes the previews and the rest. Nothing on the share is touched.

    Only the Removed folders of the watched folders, and only while every watched folder can be reached: an unmounted
    share is an empty folder, where every file would look deleted. A file removed from a folder that is no longer
    watched is left alone, since the disk it was on may simply be away. Returns how many files were forgotten."""
    settle(con, cfg)
    if not cfg.folders or not all(scan.reachable(con, cfg, w) for w in cfg.folders):
        return 0
    gone = []
    for watched in cfg.folders:
        rows = con.execute("""SELECT id, image_id, removed_path FROM file WHERE removed_at IS NOT NULL
                              AND removed_path LIKE ? ESCAPE '!'""", (under(removed_folder(cfg, watched)),)).fetchall()
        gone += [r for r in rows if not (cfg.share_root / r["removed_path"]).exists()]
    n = _forget(con, [r["id"] for r in gone], cfg)
    _pages_apart(con, {r["image_id"] for r in gone})
    return n


def drop_derivatives(con: sqlite3.Connection, cfg: Config) -> int:
    """Delete what LineageBox made from photos gone for good: preview, thumbnail, video frames, face crops, a
    video's 720p copy and a paper file's drawn pages. Gone means no file of the photo is in the library, in a Removed folder (it can be put back) or
    still on disk (a folder no longer watched). Nothing is deleted while a watched folder can't be reached. The
    photo's faces, tags and description stay; if a file of it comes back, ingest makes the rest again. Returns how
    many photos."""
    if not all((cfg.share_root / w).is_dir() for w in cfg.folders):
        return 0
    settle(con, cfg)  # a file moved to Removed without its record, as LineageBox stopped, isn't gone
    rows = con.execute(f"""SELECT i.id, i.sha256, i.media FROM image i WHERE i.stage & {STAGE_INGEST}
                           AND NOT EXISTS (SELECT 1 FROM file f WHERE f.image_id = i.id
                                           AND (NOT f.missing OR f.removed_at IS NOT NULL))""").fetchall()
    gone = []
    for r in rows:
        paths = [cfg.share_root / p for (p,) in con.execute("SELECT path FROM file WHERE image_id = ?", (r["id"],))]
        if any(_still_there(p) for p in paths):
            continue
        made = [cfg.preview_path(r["sha256"]), cfg.thumb_path(r["sha256"]), cfg.sharp_thumb_path(r["sha256"])]
        made += [cfg.frame_path(r["sha256"], idx) for (idx,) in con.execute(
            "SELECT idx FROM video_frame WHERE image_id = ?", (r["id"],))]
        for (face_id,) in con.execute("SELECT id FROM face WHERE image_id = ?", (r["id"],)):
            made += cfg.face_crops(face_id)
        if r["media"] == "document":  # a paper file's pages, drawn as they were shown (historical.py)
            made += [cfg.page_path(r["sha256"], n) for (n,) in con.execute(
                "SELECT n FROM paper_page WHERE paper_id = ? AND n > 1", (r["id"],))]
        elif r["media"] != "photo":  # a video's 720p copy, or a recording's copy that browsers play
            made += [video.copy_path(p) for p in paths]
        for path in made:
            path.unlink(missing_ok=True)
        gone.append(r["id"])
    con.executemany(f"UPDATE image SET stage = stage & ~{STAGE_INGEST} WHERE id = ?", ((i,) for i in gone))
    con.commit()
    return len(gone)


def _still_there(path) -> bool:
    """Whether a file is on the disk; one in a folder LineageBox may not open may be."""
    try:
        return path.exists()
    except OSError:
        return True


def watched_folder(cfg: Config, path: str) -> str:
    """The watched folder a file is in ('Photos' for 'Photos/2012/x.jpg'); its Removed folder is next to it."""
    return next((w for w in cfg.folders if path.startswith(w + "/")), path.split("/")[0])


def removed_folder(cfg: Config, watched: str) -> str:
    """Where cleanup puts what it removes from a watched folder (share-relative): next to it, Photos-Removed for
    Photos. A file can only be renamed within one mount, so when the watched folder is a mount of its own (a NAS
    share or a folder of this machine, mounted into the container) it goes inside instead: Photos/LineageBox-Removed.
    Either way its name ends in -Removed, which the scan never walks."""
    if mounts.is_mount(cfg.share_root / watched):
        return f"{watched}/{REMOVED_INSIDE}"
    return f"{watched}-Removed"


def move_file(src: Path, dst: Path, like: Path) -> None:
    """Move a file within the share (cleanup, reorganize.py, the copies service), never over another; folders it
    makes on the way get those of `like` (the watched folder)'s owner and permissions."""
    if dst.exists():
        raise FileExistsError(0, "something else is already at that path")  # rename would silently replace it
    missing = [p for p in reversed(dst.parents) if not p.exists()]
    owner = like.stat()
    for d in missing:  # new folders get the library's owner and permissions, so the share can still manage them
        d.mkdir()
        try:
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                os.chown(d, owner.st_uid, owner.st_gid)
            d.chmod(stat.S_IMODE(owner.st_mode))
        except OSError:  # an SMB share without Unix permissions, or not running as root: the folder works as it is
            pass
    os.rename(src, dst)  # same file system: instant, and the file keeps its dates and owner


def _move_sidecar(cfg: Config, from_rel: str, to_rel: str, result: Moved) -> None:
    """Move the photo's XMP sidecar (IMG_1234.JPG.xmp, LineageBox's or another program's) with it."""
    like = cfg.share_root / watched_folder(cfg, to_rel)
    if problem := sidecars.move_along(cfg, from_rel, to_rel, lambda src, dst: move_file(src, dst, like=like)):
        result.errors.append(problem)


def _move_copy(cfg: Config, from_rel: str, to_rel: str, result: Moved) -> None:
    """Move the 720p copy next to from_rel (if there is one) next to to_rel. A copy already there stays."""
    src, dst = video.copy_path(cfg.share_root / from_rel), video.copy_path(cfg.share_root / to_rel)
    if not src.is_file() or dst.exists():
        return
    try:
        move_file(src, dst, like=cfg.share_root / watched_folder(cfg, to_rel))
    except OSError as e:
        result.errors.append(f"{src.name}: {e.strerror or e}")


def _free_name(root: Path, rel: str, taken: set[str] = frozenset()) -> str:
    """rel, or 'name (2).jpg' and so on if the Removed folder already has a file there, or one is about to go there
    (taken, in lower case)."""
    if ".." in rel.split("/"):
        raise ValueError(f"unexpected path {rel!r}")
    stem, dot, ext = rel.rpartition(".") if "." in rel.rpartition("/")[2] else (rel, "", "")
    candidate, n = rel, 1
    while candidate.lower() in taken or (root / candidate).exists():
        n += 1
        candidate = f"{stem} ({n}){dot}{ext}"
    return candidate


# ---- keeping ------------------------------------------------------------------------------------------------------

def keep_images(con: sqlite3.Connection, image_ids: list[int], keep: bool = True) -> int:
    """Mark photos as wanted: the blurry, papers/screens/repairs and similar-shot lists stop suggesting them.
    keep=False puts them back on those lists."""
    n = 0
    for start in range(0, len(image_ids), CHUNK):
        chunk = image_ids[start:start + CHUNK]
        if keep:
            n += con.execute(f"UPDATE image SET kept_at = ? WHERE kept_at IS NULL AND id IN ({','.join('?' * len(chunk))})",
                             (clock.now(), *chunk)).rowcount
        else:
            n += con.execute(f"UPDATE image SET kept_at = NULL WHERE id IN ({','.join('?' * len(chunk))})",
                             chunk).rowcount
    con.commit()
    return n


def remove_similar(con: sqlite3.Connection, cfg: Config, kind: str, keep_raw: bool = True) -> Moved:
    """Move what this kind of similar-shot group ticks, in every group at once (copies of one picture only)."""
    if kind not in COPY_KINDS:
        raise ValueError(f"{kind}: only copies of one picture are removed in bulk")
    label = SIMILAR_KINDS[kind] + (" (kept the RAW)" if kind == "raw" and keep_raw else
                                   " (kept the JPEG)" if kind == "raw" else "")
    return remove_images(con, cfg, similar_ticked(con, kind, keep_raw), f"similar shots: {label.lower()}",
                         similar=True)


def keep_group(con: sqlite3.Connection, group_id: int) -> int:
    """Keep every photo of a similar-shot group, so the group is not listed again (until a new shot joins it)."""
    ids = [r[0] for r in con.execute(f"SELECT i.id FROM image i WHERE i.dup_group_id = ? AND {VISIBLE}", (group_id,))]
    return keep_images(con, ids)


def keep_copies(con: sqlite3.Connection, a: int, b: int, keep: bool = True) -> None:
    """Stop (or start again) listing this pair of folders under Duplicate copies."""
    a, b = min(a, b), max(a, b)
    if keep:
        con.execute("INSERT OR IGNORE INTO kept_copies(folder_a, folder_b, kept_at) VALUES (?, ?, ?)",
                    (a, b, clock.now()))
    else:
        con.execute("DELETE FROM kept_copies WHERE folder_a = ? AND folder_b = ?", (a, b))
    con.commit()


def kept(con: sqlite3.Connection) -> tuple[list[sqlite3.Row], list[dict]]:
    """Photos and folder pairs marked to keep, most recent first."""
    images = con.execute(f"""SELECT i.id, i.sha256, i.taken_at, i.taken_at_source, i.kept_at FROM image i
                             WHERE i.kept_at IS NOT NULL AND {VISIBLE} ORDER BY i.kept_at DESC, i.id""").fetchall()
    pairs = [{"a": r["folder_a"], "b": r["folder_b"], "kept_at": r["kept_at"],
              "a_path": _folder_path(con, r["folder_a"]), "b_path": _folder_path(con, r["folder_b"])}
             for r in con.execute("SELECT * FROM kept_copies ORDER BY kept_at DESC")]
    return images, pairs


def _after_change(con: sqlite3.Connection, image_ids: set[int]) -> None:
    """Keep near-duplicate groups, face groups and the search index right after photos leave or return."""
    if not image_ids:
        return
    gone = [r[0] for r in _in(con, f"SELECT i.id FROM image i WHERE i.id IN ({{}}) AND NOT ({VISIBLE})", image_ids)]
    _in(con, "UPDATE face SET cluster_id = NULL WHERE image_id IN ({})", gone)  # out of the People page's groups
    folders = FolderIndex(con)
    groups = {r[0] for r in _in(con, "SELECT dup_group_id FROM image WHERE id IN ({}) AND dup_group_id IS NOT NULL",
                                image_ids)}
    for rep in groups:
        # Search shows a group once, through its representative; if that photo was removed, promote the largest
        # photo left. Descriptions are shared by the whole group, so nothing needs describing again.
        members = con.execute(f"""SELECT i.id FROM image i WHERE i.dup_group_id = ? AND {VISIBLE}
                                  ORDER BY coalesce(i.width * i.height, 0) DESC, i.sharpness DESC, i.id""",
                              (rep,)).fetchall()
        if members and members[0][0] != rep and not any(m[0] == rep for m in members):
            con.execute("UPDATE image SET dup_group_id = ? WHERE dup_group_id = ?", (members[0][0], rep))
            rep = members[0][0]
        search.index_group(con, rep, folders)
    for image_id in image_ids:
        search.index_image(con, image_id, folders)
    con.commit()


def _in(con: sqlite3.Connection, sql: str, ids, *more) -> list[sqlite3.Row]:
    ids = list(ids)
    return con.execute(sql.format(",".join("?" * len(ids))), (*ids, *more)).fetchall() if ids else []


def _folder_path(con: sqlite3.Connection, folder_id: int) -> str:
    row = con.execute("SELECT path FROM folder WHERE id = ?", (folder_id,)).fetchone()
    return (row[0] or "the top folder") if row else "?"


# ---- what to review ------------------------------------------------------------------------------------------------

def summary(con: sqlite3.Connection, blurry_below: float, only: set[str] | None = None) -> dict:
    """The Cleanup page's numbers, or only those named: its cards each ask for their own, as some take seconds on a
    big library (the similar groups, the reference photos)."""
    one = lambda sql, *a: con.execute(sql, a).fetchone()[0]
    counts = {
        "redundant_copies": lambda: _extra_copies(con),
        # as the page lists them: a group whose every photo but the suggested keep was kept has nothing to clear
        "similar_groups": lambda: similar_groups(con, "all", limit=0)[1],
        "blurry": lambda: one(f"""SELECT count(*) FROM image i WHERE i.sharpness >= 0 AND i.sharpness < ?
                                  AND i.kept_at IS NULL AND i.media = 'photo' AND {VISIBLE}""", blurry_below),
        "unmeasured": lambda: one(f"""SELECT count(*) FROM image i WHERE i.sharpness IS NULL AND i.media = 'photo'
                                      AND {VISIBLE}"""),
        "reference": lambda: {k: len(v) for k, v in reference_photos(con).items()},
        "removed": lambda: one("SELECT count(*) FROM file WHERE removed_at IS NOT NULL"),
        "kept": lambda: one(f"SELECT count(*) FROM image i WHERE i.kept_at IS NOT NULL AND {VISIBLE}")
                        + one("SELECT count(*) FROM kept_copies"),
    }
    return {k: count() for k, count in counts.items() if only is None or k in only}


def _extra_copies(con: sqlite3.Connection) -> int:
    """How many files are one copy too many, as copy_pairs lists them: those of folders someone chose to keep both of
    aren't, nor one saved again since it was read."""
    extra = con.execute("""SELECT coalesce(sum(n - 1), 0) FROM (SELECT count(*) n FROM file WHERE NOT missing
                           AND NOT changed AND image_id IS NOT NULL GROUP BY image_id HAVING n > 1)""").fetchone()[0]
    kept = {(r[0], r[1]) for r in con.execute("SELECT folder_a, folder_b FROM kept_copies")}
    if not kept or not extra:
        return extra
    folders: dict[int, list[int]] = {}  # of the photos with files in two folders that are both kept
    for image_id, folder in con.execute("""
            SELECT image_id, folder_id FROM file WHERE NOT missing AND NOT changed AND image_id IN (
                SELECT a.image_id FROM kept_copies k JOIN file a ON a.folder_id = k.folder_a AND NOT a.missing
                JOIN file b ON b.folder_id = k.folder_b AND b.image_id = a.image_id AND b.id != a.id AND NOT b.missing)"""):
        folders.setdefault(image_id, []).append(folder)
    for of_photo in folders.values():
        most = 1  # files that can all stay, every two of them being kept together
        for n in range(len(of_photo)):
            stay: list[int] = []
            for f in of_photo[n:] + of_photo[:n]:
                if all((min(f, o), max(f, o)) in kept for o in stay):
                    stay.append(f)
            most = max(most, len(stay))
        extra -= most - 1
    return extra


def copy_pairs(con: sqlite3.Connection, offset: int = 0, limit: int = 30) -> tuple[list[dict], int]:
    """Pairs of folders holding identical copies of the same photos, most shared first."""
    pairs = con.execute("""
        WITH present AS (SELECT id, image_id, folder_id FROM file WHERE NOT missing AND NOT changed
                         AND image_id IS NOT NULL)
        SELECT min(a.folder_id, b.folder_id) AS fa, max(a.folder_id, b.folder_id) AS fb,
               count(DISTINCT a.image_id) AS shared
        FROM present a JOIN present b ON b.image_id = a.image_id AND b.id > a.id
        GROUP BY fa, fb ORDER BY shared DESC, fa, fb""").fetchall()
    dismissed = {(r[0], r[1]) for r in con.execute("SELECT folder_a, folder_b FROM kept_copies")}
    pairs = [p for p in pairs if (p["fa"], p["fb"]) not in dismissed]
    sizes = dict(con.execute("SELECT folder_id, count(DISTINCT image_id) FROM file WHERE NOT missing GROUP BY 1"))
    out = []
    for p in pairs[offset:offset + limit]:
        samples = [r[0] for r in con.execute("""
            SELECT DISTINCT i.sha256 FROM file a JOIN file b ON b.image_id = a.image_id AND b.id != a.id
            JOIN image i ON i.id = a.image_id
            WHERE a.folder_id = ? AND b.folder_id = ? AND NOT a.missing AND NOT b.missing AND NOT a.changed
              AND NOT b.changed LIMIT 8""",
                                             (p["fa"], p["fb"]))]
        damaged = [con.execute("""SELECT count(DISTINCT a.image_id) FROM file a JOIN file b ON b.image_id = a.image_id
                                  AND b.id != a.id WHERE a.folder_id = ? AND b.folder_id = ? AND NOT a.missing
                                  AND NOT b.missing AND a.damage IS NOT NULL""", side).fetchone()[0]
                   for side in ((p["fa"], p["fb"]), (p["fb"], p["fa"]))]
        out.append({"a": p["fa"], "b": p["fb"], "shared": p["shared"], "samples": samples,
                    "a_damaged": damaged[0], "b_damaged": damaged[1],
                    "a_path": _folder_path(con, p["fa"]), "b_path": _folder_path(con, p["fb"]),
                    "a_size": sizes.get(p["fa"], 0), "b_size": sizes.get(p["fb"], 0)})
    return out, len(pairs)


# Kinds of similar-shot group, as filters on the Similar shots page. Measured on the groups of the library LineageBox
# was developed on: over 40% hold a smaller copy of a picture (web, email and phone-app copies), about 30% the same
# picture saved twice at the same size, a quarter burst shots, about 1 in 6 a copy that lost its camera date and 1 in 7
# a RAW file and its JPEG. Most groups are more than one kind. Each kind ticks only the photos it is about, so a
# burst shot in the same group stays unticked.
SIMILAR_KINDS = {
    "all": "All groups",
    "smaller": "Smaller copies",
    "same": "Same-size copies",
    "raw": "RAW + JPEG",
    "undated": "Copies without the camera date",
    "burst": "Burst shots",
    "big": "4 or more photos",
}
SIMILAR_HINTS = {
    "all": "Every group. The suggested photo to keep (the sharpest of the largest, with the best date) is unticked "
           "and the rest are ticked.",
    "smaller": "The same picture again at a lower resolution, such as copies from email, Facebook or a phone app. "
               "The smaller copies are ticked; other shots in the group are not. Look at the folders: the small copy "
               "is often the one filed in a named album (and folder names feed the search), while the original sits "
               "in a camera or date folder.",
    "same": "The same picture saved twice at the same size: re-saved, renamed or copied without its camera date. "
            "One is kept (the one with the best date, then the sharpest); the others are ticked.",
    "raw": "A camera's RAW file (such as .NEF, .CR2 or .ARW) and a JPEG of the same shot. Choose which to keep; the "
           "other is ticked.",
    "undated": "Copies that lost the camera's date (they are dated by folder, file name or file time) next to one "
               "that has it. The undated copies are ticked, unless they are larger or dated by hand.",
    "burst": "Shots taken seconds apart. The sharpest of the largest is suggested; look before you move.",
    "big": "Groups of 4 or more photos, usually bursts.",
}
COPY_KINDS = ("smaller", "same", "raw", "undated")  # copies of one picture: safe to clear on every page at once


def similar_groups(con: sqlite3.Connection, kind: str = "all", keep_raw: bool = True, offset: int = 0,
                   limit: int = 20, only: set[int] | None = None,
                   members: list[dict] | None = None) -> tuple[list[dict], int]:
    """Near-duplicate groups of this kind, each member marked "keep" (the suggested photo to keep) and "tick" (what
    this kind suggests removing), with "why" saying what each ticked photo is, and "only" what a photo left unticked
    holds that no photo staying has (_only). only: of these photos alone (a member's own uploads), groups of two or
    more of them. members: every group (similar_members), read already; the marks are written on them, so what a page
    shows is asked for last."""
    groups = [g for g in (similar_members(con, only) if members is None else members)
              if _mark(kind, g["members"], keep_raw)]
    shown = groups[offset:offset + limit]
    for m in (m for g in shown for m in g["members"] if "date" in m["only"]):
        m["date_box"] = dates.box_text(m["taken_at"], m["taken_at_source"], m["date_text"])  # to give to the keeper
    return shown, len(groups)


def similar_counts(con: sqlite3.Connection, only: set[int] | None = None,
                   members: list[dict] | None = None) -> dict[str, int]:
    groups = similar_members(con, only) if members is None else members
    return {kind: sum(1 for g in groups if _mark(kind, g["members"], True)) for kind in SIMILAR_KINDS}


def similar_ticked(con: sqlite3.Connection, kind: str, keep_raw: bool = True,
                   members: list[dict] | None = None) -> list[int]:
    """Every photo this kind ticks, in every group: what "Move all of them" removes."""
    return [m["id"] for g in (similar_members(con) if members is None else members)
            if _mark(kind, g["members"], keep_raw)
            for m in g["members"] if m["tick"]]


def _nothing_stays_for(con: sqlite3.Connection, cfg: Config, image_ids: list[int]) -> dict[int, str]:
    """Of photos about to go as similar shots, those whose group would be left without a good one, with their paths:
    what stays is looked for on the disk (_whole), as the catalog goes on listing files that are gone until a scan
    has seen every folder. What has to be there is a copy of the same picture, or of a burst another shot, as large
    as the photo that goes or as the best that stays. A damaged one will do for one that is damaged itself. A group
    whose every photo goes leaves nothing on purpose; but a photo on its own has no group any more: what was to stay
    went since the page was opened (removed on another page, or on this one before going back to it)."""
    leaving, kept, grouped = set(image_ids), {}, set()
    for g in similar_members(con, groups_of=leaving):
        grouped |= {m["id"] for m in g["members"]}
        staying = [m for m in g["members"] if m["id"] not in leaving]
        there: dict[tuple[int, bool], bool] = {}
        for m in (m for m in g["members"] if m["id"] in leaving and staying):
            same = [s for s in staying if _copy_of(m, s)] or staying
            enough = 0.95 * min(m["pixels"], _best(same)["pixels"])
            for s in (s for s in same if s["pixels"] >= enough):
                if (key := (s["id"], bool(m["damaged"]))) not in there:
                    there[key] = bool(_whole(con, cfg, s["id"], as_read=key[1]))
                if there[key]:
                    break
            else:
                kept[m["id"]] = m["path"]
    alone = con.execute("""SELECT i.id, i.dup_group_id, min(f.path) AS path FROM image i
                           LEFT JOIN file f ON f.image_id = i.id AND NOT f.missing
                           WHERE i.id IN (SELECT value FROM json_each(?)) GROUP BY i.id""",
                        (json.dumps(sorted(leaving - grouped)),)).fetchall()
    went = Counter(r["dup_group_id"] for r in alone if r["dup_group_id"] is not None)
    kept |= {r["id"]: r["path"] for r in alone if r["path"] is not None and went[r["dup_group_id"]] < 2}
    return kept


def similar_members(con: sqlite3.Connection, only: set[int] | None = None,
                    groups_of: set[int] | None = None) -> list[dict]:
    """The groups with something to clear, each with its photos: reading and comparing them takes a second or more on
    a big library, so a page reads them once. only: of these photos alone (similar_groups);
    groups_of: only the groups these photos are in."""
    where, args = "", ()
    if groups_of is not None:
        where = """AND i.dup_group_id IN (SELECT dup_group_id FROM image
                                          WHERE id IN (SELECT value FROM json_each(?)))"""
        args = (json.dumps(sorted(groups_of)),)
    rows = con.execute(f"""
        SELECT i.id, i.dup_group_id, i.sha256, i.width, i.height, i.format, i.phash, i.sharpness, i.taken_at,
               i.taken_at_source, i.date_text, i.kept_at, i.gps_lat IS NOT NULL AS gps,
               (SELECT f.path FROM file f WHERE f.image_id = i.id AND NOT f.missing
                ORDER BY length(f.path), f.path LIMIT 1) AS path,
               (SELECT max(f.size) FROM file f WHERE f.image_id = i.id AND NOT f.missing) AS bytes,
               NOT EXISTS (SELECT 1 FROM file f WHERE f.image_id = i.id AND NOT f.missing
                           AND f.damage IS NULL) AS damaged
        FROM image i WHERE i.dup_group_id IS NOT NULL AND {VISIBLE} {where} ORDER BY i.taken_at, i.id""",
                       args).fetchall()
    by_group: dict[int, dict[int, dict]] = {}
    for r in rows:
        if only is not None and r["id"] not in only:
            continue
        m = dict(r)
        m["pixels"] = (m["width"] or 0) * (m["height"] or 0)
        m["dated"] = m["taken_at_source"] == "exif"
        m["raw"] = m["format"] in media.RAW_FORMATS  # for the page
        # keyed by id: a damaged index (lost writes on the share's disk) returned photos twice
        by_group.setdefault(r["dup_group_id"], {})[m["id"]] = m
    by_group = {g: list(ms.values()) for g, ms in by_group.items()}
    groups = [{"id": g, "members": ms} for g, ms in by_group.items()
              if len(ms) > 1 and (groups_of is not None or any(m["kept_at"] is None for m in ms))]
    groups.sort(key=lambda g: (min(m["taken_at"] or "" for m in g["members"]), g["id"]))
    _held(con, groups)
    return groups


def _held(con: sqlite3.Connection, groups: list[dict]) -> None:
    """Note on each member what goes with it if it is removed, besides its date: the people named on it ("people", by
    hand: on a face, or added to the photo) and the tags given it by hand ("tags"), each {id: name}; the albums it is
    in; its place on the map by hand, a caption, comments and hearts; and the back of its print (photo_backs.py). In a
    group where one has people or tags by hand, "named" and "tagged" are every name and tag each has at all: a copy
    that stays with the same name or tag, however it got it, loses nothing. On a member's connection, of what they see.

    Each query starts from the photos (json_each first, CROSS JOIN): left to choose, SQLite read every named face in
    the library through face_assigned, ten times slower on the router's."""
    members = {m["id"]: m for g in groups for m in g["members"]}
    for m in members.values():
        m.update(people={}, named=set(), tags={}, tagged=set(), albums={}, placed=False, caption=False, comments=0,
                 favorite=False, back=False)

    def rows(sql: str, ids) -> list[tuple]:
        """sql's rows for these photos: each {photos} is their ids (json_each), joined first."""
        ids, n = json.dumps(sorted(ids)), sql.count("{photos}")
        return con.execute(sql.replace("{photos}", "json_each(?) j CROSS JOIN"), (ids,) * n).fetchall()

    if not members:
        return
    for image_id, pid, name in rows("""
            SELECT f.image_id, p.id, p.name FROM {photos} face f ON f.image_id = j.value
            JOIN person p ON p.id = f.person_id WHERE f.assigned_by = 'user'
            UNION SELECT ip.image_id, p.id, p.name FROM {photos} image_person ip ON ip.image_id = j.value
            JOIN person p ON p.id = ip.person_id""", members):
        members[image_id]["people"][pid] = name
    for image_id, tid, name in rows("""
            SELECT it.image_id, t.id, t.name FROM {photos} image_tag it ON it.image_id = j.value
            JOIN tag t ON t.id = it.tag_id WHERE it.source = 'user'""", members):
        members[image_id]["tags"][tid] = name
    with_names = {m["id"] for g in groups if any(m["people"] for m in g["members"]) for m in g["members"]}
    for image_id, pid in rows("""
            SELECT f.image_id, f.person_id FROM {photos} face f ON f.image_id = j.value
            WHERE f.assigned_by IN ('user', 'auto')
            UNION SELECT ip.image_id, ip.person_id FROM {photos} image_person ip ON ip.image_id = j.value""",
                              with_names):
        members[image_id]["named"].add(pid)
    with_tags = {m["id"] for g in groups if any(m["tags"] for m in g["members"]) for m in g["members"]}
    for image_id, tid in rows("""
            SELECT it.image_id, it.tag_id FROM {photos} image_tag it ON it.image_id = j.value
            WHERE it.source != 'not'""", with_tags):
        members[image_id]["tagged"].add(tid)
    for image_id, aid, name in rows("""
            SELECT ap.image_id, a.id, a.name FROM {photos} album_photo ap ON ap.image_id = j.value
            JOIN album a ON a.id = ap.album_id""", members):
        members[image_id]["albums"][aid] = name
    for (image_id,) in rows("SELECT pl.image_id FROM {photos} image_place pl ON pl.image_id = j.value", members):
        members[image_id]["placed"] = True
    for image_id, kind in rows("SELECT c.image_id, c.kind FROM {photos} comment c ON c.image_id = j.value", members):
        if kind == "caption":
            members[image_id]["caption"] = True
        else:
            members[image_id]["comments"] += 1
    for (image_id,) in rows("SELECT fv.image_id FROM {photos} favourite fv ON fv.image_id = j.value", members):
        members[image_id]["favorite"] = True
    for (image_id,) in rows("SELECT b.front_id FROM {photos} photo_back b ON b.front_id = j.value", members):
        members[image_id]["back"] = True


# How far a photo's date can be trusted, to pick the photo to keep among copies of one size: one set by hand first (a
# person's word wins), then the camera's, a copy's camera date (dedup.share_dates), another app's, and the guesses.
DATE_RANK = {"user": 6, "exif": 5, "camera": 5, "copy": 4, "import": 3, "filename": 2, "folder": 1}
CAMERA_DATES = ("exif", "camera", "copy")


def _preference(m: dict) -> tuple:
    """Of two photos of the same size: the one that isn't damaged (check.py), then the one with the better date, then
    the sharper, then the larger file."""
    return (not m.get("damaged"), DATE_RANK.get(m.get("taken_at_source"), 0),
            m["sharpness"] if m["sharpness"] is not None else -1, m["bytes"] or 0)


def _only(m: dict, staying: list[dict]) -> dict:
    """What this photo holds that none of the photos staying does: what would be lost with it. A date set by hand,
    the camera's date or another app's (not a guess from a name or a file's time), GPS, and what people gave it."""
    only = {}
    source, sources = m.get("taken_at_source"), {s.get("taken_at_source") for s in staying}
    if source == "user":
        if not any(s.get("taken_at_source") == "user" and s.get("date_text") == m.get("date_text") for s in staying):
            only["date"] = "user"
    elif source in CAMERA_DATES:
        if not sources & {"user", *CAMERA_DATES}:
            only["date"] = "camera"
    elif source == "import":
        if not sources & {"user", "import", *CAMERA_DATES}:
            only["date"] = "import"
    if m.get("gps") and not any(s.get("gps") or s.get("placed") for s in staying):
        only["gps"] = True
    named = set().union(*(s.get("named", ()) for s in staying))
    tagged = set().union(*(s.get("tagged", ()) for s in staying))
    albums = set().union(*(s.get("albums", {}) for s in staying))
    if people := [name for pid, name in m.get("people", {}).items() if pid not in named]:
        only["people"] = sorted(people)
    if tags := [name for tid, name in m.get("tags", {}).items() if tid not in tagged]:
        only["tags"] = sorted(tags)
    if in_albums := [name for aid, name in m.get("albums", {}).items() if aid not in albums]:
        only["albums"] = sorted(in_albums)
    for what in ("placed", "caption", "favorite", "back"):
        if m.get(what) and not any(s.get(what) for s in staying):
            only[what] = True
    if m.get("comments"):
        only["comments"] = m["comments"]  # what was said about this one: the others' comments are about them
    return only


def _best(members: list[dict]) -> dict:
    """The photo to keep: the most preferred of the largest (within 5%), of those that aren't damaged if there are
    any."""
    members = [m for m in members if not m.get("damaged")] or members
    biggest = max(m["pixels"] for m in members)
    return max((m for m in members if m["pixels"] >= 0.95 * biggest), key=_preference)


def _copy_of(a: dict, b: dict) -> bool:
    """The same picture, not two shots of a burst: the camera times agree to the second or, when one has no camera time,
    the fingerprints are within 4 bits (97% of the resized copies and RAW/JPEG pairs in the library LineageBox was
    developed on are; most burst shots are 4 to 10 apart)."""
    if a["dated"] and b["dated"]:
        return a["taken_at"] == b["taken_at"]
    return None not in (a["phash"], b["phash"]) and bin((a["phash"] ^ b["phash"]) & 0xFFFFFFFFFFFFFFFF).count("1") <= 4


def _mark(kind: str, members: list[dict], keep_raw: bool) -> bool:
    """Set keep/tick/why on the members for this kind; False if the group is not of this kind. Each kind compares
    every photo with every other, so in a group mixing a burst with copies, only the copies are ticked. A photo is
    never ticked for one that is damaged: that isn't one to be left with."""
    ticks: dict[int, str] = {}
    good = [m for m in members if not m.get("damaged")]
    if kind in ("all", "burst", "big"):
        if kind == "burst" and len({m["taken_at"] for m in members if m["dated"]}) < 2:
            return False
        if kind == "big" and len(members) < 4:
            return False
        best = _best(members)
        ticks = {m["id"]: "" for m in members if m is not best} if good else {}
    elif kind == "smaller":
        for m in members:
            larger = [b for b in good if b is not m and 0 < m["pixels"] <= b["pixels"] * 2 / 3 and _copy_of(m, b)]
            if larger:
                ticks[m["id"]] = f"smaller copy ({m['pixels'] / max(b['pixels'] for b in larger):.0%} of the pixels)"
    elif kind == "same":
        kept: list[dict] = []
        for m in sorted(members, key=_preference, reverse=True):
            if any(abs(m["pixels"] - k["pixels"]) <= k["pixels"] / 100 and _copy_of(m, k) for k in kept):
                ticks[m["id"]] = "same picture, same size"
            elif not m.get("damaged"):
                kept.append(m)
    elif kind == "raw":
        raw = {m["id"]: m["format"] in media.RAW_FORMATS for m in members}
        keeps = [m for m in good if raw[m["id"]] == keep_raw]
        ticks = {m["id"]: "the JPEG" if keep_raw else "the RAW file" for m in members
                 if raw[m["id"]] != keep_raw and any(_copy_of(m, k) for k in keeps)}
    elif kind == "undated":
        dated = [m for m in good if m["dated"]]
        ticks = {m["id"]: "no camera date" for m in members
                 if not m["dated"] and any(m["pixels"] <= d["pixels"] * 1.05 and _copy_of(m, d) for d in dated)}
    else:
        return False
    ticks = {i: why for i, why in ticks.items() if not any(m["id"] == i and m["kept_at"] for m in members)}
    if not ticks:  # nothing of this kind, or only photos someone chose to keep
        return False
    unticked = [m for m in members if m["id"] not in ticks]
    keep = _best(unticked) if unticked else None
    # A photo holding what none staying has (a date set by hand, people named, an album...) is left unticked, with
    # what it holds, for someone to look at: the group is still of this kind. Looked at best first, so that of two
    # copies holding the same, one stays.
    only, staying = {}, list(unticked)
    for m in sorted((m for m in members if m["id"] in ticks), key=_preference, reverse=True):
        if held := _only(m, staying):
            only[m["id"]] = held
            staying.append(m)
            ticks.pop(m["id"], None)
    for m in members:
        m["keep"], m["tick"], m["why"] = m is keep, m["id"] in ticks, ticks.get(m["id"], "")
        m["only"] = only.get(m["id"], {})
    return True


def blurry(con: sqlite3.Connection, below: float, offset: int = 0, limit: int = 120,
           only: set[int] | None = None) -> tuple[list[sqlite3.Row], int]:
    """Photos below the sharpness cut-off, worst first; only: of these alone (a member's own uploads)."""
    where = f"i.sharpness >= 0 AND i.sharpness < ? AND i.kept_at IS NULL AND i.media = 'photo' AND {VISIBLE}"
    args = [below]
    if only is not None:
        where += " AND i.id IN (SELECT value FROM json_each(?))"
        args.append(json.dumps(sorted(only)))
    total = con.execute(f"SELECT count(*) FROM image i WHERE {where}", args).fetchone()[0]
    rows = con.execute(f"""SELECT i.id, i.sha256, i.taken_at, i.taken_at_source, i.sharpness FROM image i
                           WHERE {where} ORDER BY i.sharpness, i.id LIMIT ? OFFSET ?""",
                       (*args, limit, offset)).fetchall()
    return rows, total


# Phrases in the AI descriptions that mark pictures taken to remember something rather than to keep. Checked against
# a few thousand descriptions: single words like "part", "label", "damage" or "form" ("buds beginning to form")
# mostly hit ordinary photos, so only specific phrases are used, and only on photos without people.
REFERENCE = {
    "papers": ["receipt", "receipts", "invoice", "paperwork", "printed page", "printed document", "document",
               "documents", "handwritten note", "sticky note", "whiteboard", "business card", "price tag",
               "instruction manual", "user manual", "shipping label", "packing slip", "bill of sale"],
    "screens": ["screenshot", "computer screen", "laptop screen", "phone screen", "tablet screen", "tv screen",
                "television screen", "monitor showing", "monitor displaying", "screen showing", "screen displaying",
                "error message", "blue screen"],
    "repairs": ["wiring", "exposed wires", "circuit board", "circuit boards", "electrical panel", "electrical box",
                "electrical outlet", "breaker box", "breaker panel", "fuse box", "junction box", "serial number",
                "model number", "barcode", "server rack", "water heater", "furnace", "thermostat", "plumbing",
                "water damage", "disassembled", "internal components"],
}
REFERENCE_LABELS = {"papers": "Papers and documents", "screens": "Screens and screenshots",
                    "repairs": "Wiring, parts and repairs"}
_REFERENCE_RE = {k: re.compile(r"\b(" + "|".join(map(re.escape, v)) + r")\b") for k, v in REFERENCE.items()}


def reference_photos(con: sqlite3.Connection) -> dict[str, list[dict]]:
    """Described photos without people whose description matches a REFERENCE phrase, by category."""
    out: dict[str, list[dict]] = {k: [] for k in REFERENCE}
    seen = set()
    for r in con.execute(f"""
            SELECT i.id, i.sha256, i.taken_at, i.taken_at_source, a.caption, a.raw_json FROM analysis a
            JOIN image i ON i.id = a.image_id
            WHERE coalesce(a.people_count, 0) = 0 AND i.kept_at IS NULL AND i.media = 'photo' AND {VISIBLE}
              AND NOT EXISTS (SELECT 1 FROM face f WHERE f.image_id = i.id AND {usable_faces_sql()})
            ORDER BY i.taken_at, i.id, a.created_at DESC"""):
        if r["id"] in seen:  # an older description of the same photo
            continue
        seen.add(r["id"])
        raw = json.loads(r["raw_json"])
        text = " ".join([r["caption"] or "", *raw.get("objects", []), *raw.get("tags", [])]).lower()
        for kind, rx in _REFERENCE_RE.items():
            if m := rx.search(text):
                out[kind].append({**{k: r[k] for k in ("id", "sha256", "taken_at", "taken_at_source", "caption")},
                                  "matched": m.group(1)})
                break
    return out


def removed_batches(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute("""SELECT removed_batch AS batch, removed_reason AS reason, min(removed_at) AS at,
                                 count(*) AS files, COALESCE(SUM(size), 0) AS bytes
                          FROM file WHERE removed_at IS NOT NULL
                          GROUP BY removed_batch ORDER BY removed_batch DESC""").fetchall()
    out = []
    for r in rows:
        samples = con.execute("""SELECT DISTINCT i.id, i.sha256 FROM file f JOIN image i ON i.id = f.image_id
                                 WHERE f.removed_batch = ? AND f.removed_at IS NOT NULL LIMIT 12""",
                              (r["batch"],)).fetchall()
        out.append({**dict(r), "samples": samples})
    return out
