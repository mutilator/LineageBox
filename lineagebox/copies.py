"""720p copies of the videos browsers cannot play, next to the original on the share (00005.MTS.720p.mp4).

They are made by their own Docker service (`python -m lineagebox copies`), which can be held to a few CPUs (`cpus:` in a
compose.override.yaml), because on a small ARM board a copy takes about as long as the video lasts (about half the
hours of video in the library LineageBox was developed on need one), and the worker must not wait on that.

A copy is never a catalog entry of its own: the scan skips its name (video.is_copy), so it is in no folder, count,
duplicate list or similar-shot group. While a reorganization moves the files (reorganize.py), no copy is started; one
finished as its video was moved goes after it. image.playable says what the web page plays:
- original: the file itself (H.264 with AAC or MP3 in MP4/MOV, VP8 or VP9 with Opus or Vorbis in WebM);
- needed: a copy is still to be made; copy: one is next to one of the video's files; failed: <why> ffmpeg could not.
Cleanup moves a copy along with its video (see cleanup._move_copy).
"""
import errno
import os
import sqlite3
import time
import traceback
from pathlib import Path
from typing import Callable

from lineagebox import activity, retry, video
from lineagebox.catalog import ON_SHARE
from lineagebox.config import Config

IDLE = 300  # seconds between looks for videos that need a copy
BUSY_WAIT = 30  # seconds between looks while a reorganization moves the files
BATCH = 25
SIDECAR_MINUTES = 3  # each round writes XMP sidecars for this long at most, between the copies
CANT_WRITE = "copies_cant_write"  # settings key: how many videos are in folders LineageBox may not write in (make)


def present_files(con: sqlite3.Connection, image_id: int) -> list[str]:
    return [r[0] for r in con.execute("""SELECT path FROM file WHERE image_id = ? AND NOT missing
                                         ORDER BY length(path), path""", (image_id,))]


def find_copy(con: sqlite3.Connection, cfg: Config, image_id: int) -> Path | None:
    """The copy next to one of the video's files on the share, if there is one."""
    for rel in present_files(con, image_id):
        if (copy := video.copy_path(cfg.share_root / rel)).is_file():
            return copy
    return None


def check(con: sqlite3.Connection, cfg: Config) -> int:
    """Videos marked as having a copy whose copy is gone (deleted by hand) need one again. Returns how many. When the
    video itself can't be seen either, its disk or share is offline: it is left as it is."""
    gone = [r["id"] for r in con.execute(f"SELECT i.id FROM image i WHERE i.playable = 'copy' AND {ON_SHARE}")
            if find_copy(con, cfg, r["id"]) is None
            and any((cfg.share_root / rel).is_file() for rel in present_files(con, r["id"]))]
    con.executemany("UPDATE image SET playable = 'needed' WHERE id = ?", ((i,) for i in gone))
    con.commit()
    return len(gone)


def count_pending(con: sqlite3.Connection) -> int:
    return con.execute(f"""SELECT count(*) FROM image i WHERE i.playable = 'needed' AND {ON_SHARE}
                           AND {retry.waiting("copies")}""").fetchone()[0]


def _may_write(folder: str, asked: dict[str, bool]) -> bool:
    """Whether a copy may go in this folder: not in a source mounted read-only, so that LineageBox never writes there,
    nor in another user's folder. A folder that isn't there doesn't count: its disk or share is away, and its videos
    wait for it. asked: the answers of this round."""
    if folder not in asked:
        asked[folder] = os.access(folder, os.W_OK | os.X_OK) or not os.path.isdir(folder)
    return asked[folder]


def _turned_away(e: Exception) -> bool:
    """Whether something failed because LineageBox may not write (or read) there."""
    return (str(e).endswith(("Permission denied", "Read-only file system"))
            or getattr(e, "errno", None) in (errno.EACCES, errno.EPERM, errno.EROFS))


def make(con: sqlite3.Connection, cfg: Config, limit: int | None = None, stop: Callable[[], bool] | None = None,
         failed: Callable[[str], None] = print) -> int:
    """Make the copies that are needed (limit of them at most), newest video first, one at a time; Live Photos' clips
    (live.py), a few seconds each and played only from their still's page, after the videos. Returns how many were
    made. Each copy is printed (the container's log); failures also go to failed(). Videos in folders LineageBox may
    not write in are left out, and looked at again on every round; when a disk or share is away or full, the others on
    it wait for the next one. None of them keeps the videos elsewhere waiting."""
    rows = con.execute(f"""SELECT i.id, i.taken_at, i.duration FROM image i WHERE i.playable = 'needed' AND {ON_SHARE}
                           AND {retry.waiting("copies")}
                           ORDER BY i.live_of IS NOT NULL, i.id DESC""").fetchall()
    from lineagebox import reorganize, scan, settings  # these need more of LineageBox than this service does
    made, asked, todo, cant = 0, {}, [], 0
    for r in rows:
        files = present_files(con, r["id"])
        rel = next((f for f in files if _may_write(os.path.dirname(cfg.share_root / f), asked)), None)
        if rel is not None:
            todo.append((r, rel))
        cant += rel is None and bool(files)
    if cant != settings.get(con, CANT_WRITE, 0):  # for the Status page
        settings.put(con, CANT_WRITE, cant)
    gone: set[str] = set()  # watched folders whose disk or share is away, or full
    refused: dict[str, str] = {}  # folders that turned a copy away, and what they said: Windows, or a share signed in
    # to for reading only, doesn't tell before (_may_write)
    for r, rel in todo:
        if made == limit or (stop is not None and stop()) or reorganize.busy(con):
            break
        if any(rel.startswith(f"{folder}/") for folder in gone):
            continue
        if why := refused.get(os.path.dirname(rel)):  # it would say the same
            retry.later(con, "copies", r["id"], why)
            continue
        target = video.copy_path(cfg.share_root / rel)
        t0 = time.monotonic()
        try:
            video.make_copy(cfg.source_path(rel), r["taken_at"], cfg.copy_threads, target)
        except (video.Unavailable, video.TimedOut, OSError) as e:  # not the video: ffmpeg, the disk, the share
            retry.later(con, "copies", r["id"], str(e))
            failed(f"720p copy of {rel} waits for a later try: {e}")
            if not video.available():
                break
            if folder := scan.watched_folder(cfg, rel) if video.disk_full(e) else scan.away(con, cfg, rel):
                gone.add(folder)  # the other videos there would fail the same way
            elif _turned_away(e) and video.readable(cfg.source_path(rel)):
                refused[os.path.dirname(rel)] = str(e)
            continue
        except video.Error as e:  # ffmpeg can't read this one
            con.execute("UPDATE image SET playable = ? WHERE id = ?", (f"failed: {str(e)[:200]}", r["id"]))
            con.commit()
            failed(f"720p copy of {rel} failed: {e}")
            continue
        _follow(con, cfg, r["id"], rel, target)
        con.execute("UPDATE image SET playable = 'copy' WHERE id = ?", (r["id"],))
        retry.done(con, "copies", [r["id"]])
        con.commit()
        made += 1
        seconds = time.monotonic() - t0
        print(f"720p copy of {activity.one_line(rel)}: {seconds / 60:.1f} min"
              + (f" for {r['duration'] / 60:.1f} min of video" if r["duration"] else ""), flush=True)
    return made


def _follow(con: sqlite3.Connection, cfg: Config, image_id: int, made_for: str, copy: Path) -> None:
    """A copy made for a video that a reorganization moved meanwhile (reorganize.py) goes next to it, where
    find_copy() looks; else it would be made again."""
    files = present_files(con, image_id)
    if not files or made_for in files or not copy.is_file():
        return
    to = video.copy_path(cfg.share_root / files[0])
    if to.exists():
        return
    from lineagebox import cleanup
    try:
        cleanup.move_file(copy, to, like=cfg.share_root / files[0])
    except OSError as e:
        print(f"720p copy of {activity.one_line(made_for)} stays where it was made: {e}", flush=True)


def run_forever(con: sqlite3.Connection, base: Config) -> None:
    from lineagebox import photo_backs, reorganize, settings, sidecars, writeback
    from lineagebox.activity import log, note_problem

    def write_sidecars(cfg: Config) -> None:
        """XMP sidecars beside the photos (sidecars.py): in Docker this service writes them, as the worker only reads
        the photo folders. They need no ffmpeg, and go between rounds of copies, which can take days on a first run."""
        side = sidecars.run(con, cfg, minutes=SIDECAR_MINUTES)
        if side.written or side.removed:
            log(con, f"sidecars: wrote {side.written}, took away {side.removed}"
                + (f"; {side.left} photos left" if side.left else ""))
        if side.read_only or side.written:
            note_problem(con, "sidecars", sidecars.READ_ONLY if side.read_only else None)
        # and the dates the backs of prints gave their fronts, into the fronts' files (photo_backs.py)
        until = time.monotonic() + SIDECAR_MINUTES * 60
        if cfg.photo_backs and (n := photo_backs.write_waiting(con, cfg, stop=lambda: time.monotonic() > until)):
            log(con, f"backs of prints: wrote the date into {n} photo{'' if n == 1 else 's'}")

    log(con, "720p copies: started")
    writeback.settle(con, base)  # a photo's file it was writing into when it was stopped
    while True:
        try:
            cfg = settings.current(con, base)
            if reorganize.busy(con):  # files are being moved: nothing is written beside them meanwhile
                time.sleep(BUSY_WAIT)
                continue
            if not video.available():  # the worker says so on the Status page too
                note_problem(con, "ffmpeg", video.MISSING)
                write_sidecars(cfg)
                time.sleep(IDLE)
                continue
            check(con, cfg)
            t0 = time.monotonic()
            # in rounds of BATCH, so the Status page hears how it is going without one line per copy
            while made := make(con, cfg, limit=BATCH, failed=lambda m: log(con, m)):
                log(con, f"720p copies: made {made} in {(time.monotonic() - t0) / 60:.0f} min; "
                         f"{count_pending(con)} still to make")
                write_sidecars(cfg)
                t0 = time.monotonic()
            write_sidecars(cfg)
        except sqlite3.OperationalError:  # the database stayed busy; try again on the next round
            con.rollback()
        except Exception:
            con.rollback()
            print(traceback.format_exc(), flush=True)
            log(con, f"720p copies failed: {traceback.format_exc().strip().splitlines()[-1]}")
        time.sleep(IDLE)
