"""Stage 2: read each pending file once, dedupe by SHA-256, extract metadata, write preview and thumbnail.

A video is read once to hash it (in chunks: some are 4 GB), then ffmpeg takes frames from it: one every 10 s or so,
leaving out blank and near-identical ones. The clearest frame becomes its preview and thumbnail, so every page shows
videos like photos; faces and descriptions use all the frames. A Live Photo's clip (live.py) gets one frame, and is
paired with its still at the end of each pass, before the stages that leave it out.

A sound file (a digitized cassette, a voice memo; also a "video" file with no picture in it) is a recording: hashed
like a video, with a picture of its sound wave as its preview and thumbnail, and nothing for the faces and describing
stages to look at (their bits are set at once). One tagged as a song from an album (video.SONG_TAGS) is music, not a
family recording: it is recorded as an image with an error starting "song:", so it is never read again and never
shown, and it is left off the list of files that could not be read (catalog.undecodable).

A paper that is a file of its own (a PDF, a Word or text file, an email: papers.py) is hashed like a video and read for
its words and a picture of its first page; it becomes a document (media 'document') with its pages (paper_page), and
nothing for the faces and describing stages. A text file or web page with too few words to be a paper is left out the
way a song is ("not a paper:").

A file another program saved again (file.changed, set by the scan) is read again. The catalog knows a photo by its
contents, so by those it would be a new one, without the names, date, tags and albums people gave it. So when the
picture is the same (media.same_picture: written into, turned, brighter, smaller), the photo's row takes the new contents
and everything stays (_carry_on), its faces turned with it. When it is another picture (a scanner that starts again from
scan001), it is a photo of its own, hidden if the old one was; the old one's row stays as it is, without a file. So it is
too while another file of the photo is as it was: that one is the photo. The same goes for videos, recordings and papers,
each by what tells them apart. A changed file that can't be read whole may still be being written: it is tried again, and is
then its photo's damaged file (_not_whole), never a new photo.
"""
import contextlib
import errno
import hashlib
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timedelta
from typing import Callable

from PIL import Image
from tqdm import tqdm

from lineagebox import (camera_clock, clock, dates, live, media, papers, quality, renamed_folders, retry, settings,
                        video, writeback)
from lineagebox.catalog import ON_SHARE, UNREAD, under
from lineagebox.config import Config

STAGE_INGEST = 1
MAX_PHOTO_BYTES = 500 << 20  # a photo is read whole into memory, several at a time; no camera makes one this big
COLORS_KEY = "preview_colors"  # settings: photos with a lower id may have a preview in the wrong colors (recolor)
COLOR_MINUTES = 5  # recolor() goes on this long a pass
SAVE_EVERY, SAVE_SECONDS = 200, 3  # read files are recorded together, at most this many or this often
# image.format of a photo that can't be read, by its extension; raw files' are their extensions (media.RAW_FORMATS)
_FORMATS = {**{ext: "jpeg" for ext in media.JPEG_EXTENSIONS}, ".png": "png",
            **{ext: "heic" for ext in media.HEIF_EXTENSIONS}}
NOTHING_TO_SEE = 2 | 4  # faces.STAGE_FACES | describe.STAGE_LLM: a recording has no picture for them (they import this)
SONG = "song: tagged as a song from an album (its artist, album and track), so left out as music"
BLANK_FRAME = 5.0  # sharpness below this: a black, white or completely blurred frame (see quality.py)
SAME_FRAME = 4     # frames whose fingerprints are this close show the same thing; only the first is kept
SAME_PRINT = 2     # and a photo saved again, when its fingerprint is all there is: two filled-in forms are 4 apart
CUT_SHORT = 2      # a changed file that looks half written is tried again this many times before it is called damaged
SAME_LENGTH = 0.5  # seconds a video's or recording's length may differ and it still be the same one
ENDED = "LineageBox stopped while it was reading this file"  # twice, so it is the file's doing (_Reading)
SAME_WORDS = 0.6   # how much of a paper's words must be left for it to be the same paper, changed


@dataclass
class IngestStats:
    pending: int = 0
    processed: int = 0
    new_images: int = 0
    kept: int = 0  # photos another program saved again, which go on as themselves
    # files that hold another picture than the photo they were, which has no other file but has work of people's on it
    replaced: list[str] = field(default_factory=list)
    newest: int = 0  # the last photo there was when it began: those after it are new
    duplicates: int = 0
    decode_errors: int = 0
    read_errors: int = 0
    interrupted: bool = False
    stopped: bool = False  # stop() asked to (a setting was saved, ...); the rest is read on the next pass
    seconds: float = 0.0
    rebuilt: int = 0  # photos back on the share whose preview had been deleted (cleanup.drop_derivatives)
    no_ffmpeg: int = 0  # videos left for now: ffmpeg isn't there to read them
    renamed: int = 0  # folders renamed on the share, which keep what was set for them (renamed_folders.py)
    live: int = 0  # Live Photos' clips paired with their stills, or let go of (live.pair)


class _Reading:
    """Which photos and papers are being decoded, noted in a file of the data folder. A damaged one can end the whole
    process, in a decoder's own code, where Python can't catch it; without this, every start would come to that file
    again, and none after it would ever be read. What the note says when the next one starts were being read as it ended:
    those are read one at a time first, so the one it ends in again is known, and waits longer after every time
    (retry.py). Videos aren't noted: ffmpeg is a process of its own."""

    def __init__(self, con: sqlite3.Connection, cfg: Config):
        self.path = cfg.data_dir / "tmp" / "reading"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.careful = set()  # file ids to read one at a time
        with contextlib.suppress(FileNotFoundError):
            self._after_an_end(con, self.path.read_text("ascii", "replace").splitlines())
        # each line written as one piece, straight to the system: it is there when the process ends the next moment
        self.file = open(self.path, "wb", buffering=0)

    def _after_an_end(self, con: sqlite3.Connection, lines: list[str]) -> None:
        opened = {}  # file id -> whether it was read alone
        for mark, file_id in ((s[:1], int(s[1:])) for s in lines if s[1:].isdigit()):
            if mark == "-":
                opened.pop(file_id, None)
            else:
                opened[file_id] = mark == "!"
        self.careful = {i for i, alone in opened.items() if not alone}
        for file_id in opened.keys() - self.careful:
            if con.execute("UPDATE file SET error = ? WHERE id = ?", (ENDED, file_id)).rowcount:
                retry.note(con, "ingest", file_id, ENDED)
        con.commit()

    def begin(self, file_id: int, alone: bool) -> None:
        self.file.write(f"{'!' if alone else '+'}{file_id}\n".encode())

    def end(self, file_id: int) -> None:
        self.file.write(f"-{file_id}\n".encode())

    def close(self) -> None:
        self.file.close()
        with contextlib.suppress(OSError):  # Windows, while another program looks at it: it names nothing begun by now
            self.path.unlink(missing_ok=True)


@dataclass
class _Result:
    file_id: int
    sha256: str | None = None
    image: dict | None = None  # columns for a new image row; None when the content is already known
    frames: list[tuple[int, float]] = field(default_factory=list)  # a new video's frames: (idx, seconds)
    paper: papers.Read | None = None  # a new paper's words and what it says of itself (papers.py)
    read_error: str | None = None
    later: bool = False  # the read_error may pass (a slow ffmpeg, a share away): tried again after a while (retry.py)
    size: int | None = None  # the file's as it was read, for the scan to tell whether it changed since
    mtime: float | None = None
    was_sha: str | None = None  # a changed file's: the contents its photo had when this was read
    turn: int | None = None  # its picture is that photo's still, turned this much since; None: another one
    shot_at: str | None = None  # when a photo's camera says it was taken, not when a program last saved it
    damage: str | None = None  # why a changed file can't be read, now or a while ago: its photo's, damaged


def ingest(con: sqlite3.Connection, cfg: Config, limit: int | None = None, retry_errors: bool = False,
           show_progress: bool = True, stop: Callable[[], bool] | None = None,
           folder: str | None = None) -> IngestStats:
    """Read every pending file (only those under folder, if given), cfg.ingest_threads at a time. stop() is asked as
    files finish; once it says so, the files already being read are finished and recorded, and no more are started."""
    # files left out as songs under an older rule (SONG changes with it) are read again once: the rule may now know
    # them for the family's recordings they are
    old_songs = "SELECT id FROM image WHERE error LIKE 'song:%' AND error != ?"
    if con.execute(old_songs + " LIMIT 1", (SONG,)).fetchone():
        con.execute(f"UPDATE file SET image_id = NULL WHERE image_id IN ({old_songs})", (SONG,))
        con.execute(f"DELETE FROM image WHERE id IN ({old_songs})", (SONG,))
        con.commit()
    if retry_errors:  # e.g. after a decoder fix: forget undecodable images so their files are read again
        con.execute("UPDATE file SET image_id = NULL WHERE image_id IN (SELECT id FROM image WHERE error IS NOT NULL)")
        con.execute("DELETE FROM video_frame WHERE image_id IN (SELECT id FROM image WHERE error IS NOT NULL)")
        con.execute("DELETE FROM image WHERE error IS NOT NULL")
        con.commit()
    reading = _Reading(con, cfg)
    try:
        return _ingest(con, cfg, reading, limit, show_progress, stop, folder)
    finally:
        reading.close()


def _ingest(con: sqlite3.Connection, cfg: Config, reading: _Reading, limit: int | None, show_progress: bool,
            stop: Callable[[], bool] | None, folder: str | None) -> IngestStats:
    only = ""
    if folder:
        folder = folder.replace("\\", "/").strip("/")
        only = "AND f.path LIKE ? ESCAPE '!'"
    # was, was_*: the photo a changed file has been until now
    rows = con.execute(f"""SELECT f.id, f.path, i.id AS was, i.sha256 AS was_sha, i.media AS was_media,
                                  i.width AS was_width, i.height AS was_height, i.phash AS was_phash,
                                  i.duration AS was_duration, i.error AS was_error, i.taken_at AS was_taken_at,
                                  {camera_clock.OWN_SQL} AS was_own_date,
                                  i.page_of IS NOT NULL OR EXISTS (SELECT 1 FROM document p
                                    WHERE p.image_id = i.id) AS was_paper,
                                  r.attempts AS tries, r.error AS last_error
                           FROM file f JOIN folder d ON d.id = f.folder_id LEFT JOIN image i ON i.id = f.image_id
                             LEFT JOIN retry r ON r.stage = 'ingest' AND r.item_id = f.id
                           WHERE {UNREAD} AND f.missing = 0 AND d.ignored = 0 {only}
                             AND {retry.waiting("ingest", "f.id")}
                           ORDER BY f.path""", (under(folder),) if folder else ()).fetchall()
    left = 0
    timed = {*cfg.video_extensions, *cfg.audio_extensions}  # videos and recordings: read through ffmpeg
    paper_files = set(cfg.document_extensions) - set(cfg.image_extensions)  # papers.py
    if not video.available():  # each video would be read whole for nothing: they wait until ffmpeg is installed
        kept = [r for r in rows if os.path.splitext(r["path"])[1].lower() not in timed]
        rows, left = kept, len(rows) - len(kept)
    if limit is not None:
        rows = rows[:limit]
    stats = IngestStats(pending=len(rows), no_ffmpeg=left,
                        newest=con.execute("SELECT coalesce(max(id), 0) FROM image").fetchone()[0])
    if not rows:
        if limit is None and not folder:
            stats.renamed = renamed_folders.carry_over(con)
        stats.rebuilt = _rebuild(con, cfg, stop)
        stats.live = live.pair(con)
        return stats
    # Content hashes already in the catalog or being decoded by a worker. Claiming under the lock means each
    # unique image is decoded once even when copies of it are in flight on several threads at the same time.
    claimed = {r[0] for r in con.execute("SELECT sha256 FROM image")}
    # one that couldn't be read and is to be read again is decoded again, though its contents are known
    claimed -= {r["was_sha"] for r in rows if r["was_error"]}
    lock = threading.Lock()
    waiting: dict[str, list[int]] = {}  # copies whose image row has not been recorded yet
    rows = [{**r, "alone": r["id"] in reading.careful or r["last_error"] == ENDED} for r in rows]
    rows.sort(key=lambda r: not r["alone"])  # those first, one at a time (_Reading)
    todo, carefully = iter(rows), sum(r["alone"] for r in rows)
    window = cfg.ingest_threads * 4
    results: list[_Result] = []  # read, waiting to be saved
    saved_at = t0 = time.monotonic()
    # videos have their own few threads: a photo is read in a second, a video can take minutes
    with ThreadPoolExecutor(cfg.ingest_threads) as pool, ThreadPoolExecutor(cfg.video_threads) as videos, \
            tqdm(total=len(rows), unit="file", disable=not show_progress) as bar:
        running = set()
        try:
            while True:
                if not stats.stopped and stop is not None and stop():
                    stats.stopped = True
                while (not stats.stopped and len(running) < (1 if carefully else window)
                       and (row := next(todo, None)) is not None):
                    ext = os.path.splitext(row["path"])[1].lower()
                    if ext in timed:
                        running.add(videos.submit(_read, _process_video, cfg, claimed, lock, row))
                    elif ext in paper_files:  # a long PDF takes a while: beside the videos, not the photos
                        running.add(videos.submit(_read_noted, reading, _process_paper, cfg, claimed, lock, row))
                    else:
                        running.add(pool.submit(_read_noted, reading, _process, cfg, claimed, lock, row))
                if not running:
                    break
                done, running = wait(running, return_when=FIRST_COMPLETED)
                for fut in done:
                    results.append(fut.result())
                    bar.update()
                carefully -= min(carefully, len(done))
                if len(results) >= SAVE_EVERY or time.monotonic() - saved_at >= SAVE_SECONDS:
                    if _save(con, cfg, results, waiting, stats):
                        results = []
                    saved_at = time.monotonic()
        except KeyboardInterrupt:
            stats.interrupted = True
            for fut in running:
                fut.cancel()
        finally:
            if results:
                _save(con, cfg, results, waiting, stats)  # if even this fails, those files are read again next time
    stats.seconds = time.monotonic() - t0
    if limit is None and not (folder or stats.interrupted or stats.stopped):  # every file found was read
        stats.renamed = renamed_folders.carry_over(con)
    # after the files read above are linked to their photos, not before: a photo whose files all went away at once (a
    # folder moved, so cleanup.drop_derivatives deleted its preview) and came back under another name has only now
    # got a file on the share again; before, it waited a whole pass with no picture
    if not stats.interrupted:
        stats.rebuilt = _rebuild(con, cfg, stop)
    stats.live = live.pair(con)  # before the next stages, which leave a paired clip out
    stats.replaced = [path for path, image_id in stats.replaced
                      if _has_work(con, image_id) and not _other_file(con, image_id)]
    return stats


def _save(con: sqlite3.Connection, cfg: Config, results: list[_Result], waiting: dict[str, list[int]],
          stats: IngestStats) -> bool:
    """Record a batch of read files in one short transaction: reading holds no lock, so the web app never waits on
    a slow disk. False, with nothing recorded, if the database stayed locked: the caller keeps the batch."""
    waiting_before = {k: list(v) for k, v in waiting.items()}
    stats_before = replace(stats, replaced=list(stats.replaced))
    old = []  # what was made from photos' contents before they were saved again
    try:
        for r in results:
            _record(con, cfg, r, waiting, stats, old)
        con.commit()
        for path, to in old:
            if to is not None and path.exists():
                os.replace(path, to)
            else:
                path.unlink(missing_ok=True)
        return True
    except sqlite3.OperationalError as e:
        con.rollback()
        if "locked" not in str(e):
            raise
        waiting.clear()
        waiting.update(waiting_before)
        for f in fields(stats):
            setattr(stats, f.name, getattr(stats_before, f.name))
        return False


def _read_noted(reading: _Reading, kind: Callable, cfg: Config, claimed: set[str], lock: threading.Lock,
                row) -> _Result:
    reading.begin(row["id"], row["alone"])
    try:
        return _read(kind, cfg, claimed, lock, row)
    finally:
        reading.end(row["id"])


def _read(kind: Callable, cfg: Config, claimed: set[str], lock: threading.Lock, row) -> _Result:
    """One file read as its kind is (_process...), with the size and time it had when that began: saved again while it
    was read, it differs from those at the next scan. Runs in a worker thread: no database access."""
    path = cfg.source_path(row["path"])
    try:
        st = path.stat()
    except OSError as e:
        return _Result(row["id"], read_error=f"{type(e).__name__}: {e}")
    r = kind(cfg, claimed, lock, {**row, "mtime": st.st_mtime})
    if kind is _process_video and (r.image or r.damage):
        try:  # ffmpeg opened it again and again: what it said of a file that went away meanwhile doesn't count
            path.stat()
        except OSError as e:
            with lock:
                claimed.discard(r.sha256)
            return _Result(row["id"], read_error=f"{type(e).__name__}: {e}")
    r.size, r.mtime, r.was_sha = st.st_size, st.st_mtime, row["was_sha"]
    return r


def _half_written(row) -> bool:
    """Whether what a changed file holds is looked at for being whole: its photo goes on as it was, rather than lose what
    people gave it to half a file (_not_whole)."""
    return row["was"] is not None and not row["was_error"]


def _process(cfg: Config, claimed: set[str], lock: threading.Lock, row) -> _Result:
    """Runs in a worker thread: no database access."""
    try:
        path = cfg.source_path(row["path"])
        if path.stat().st_size > MAX_PHOTO_BYTES:  # read whole into memory, on several threads at once
            return _Result(row["id"], read_error=f"over {MAX_PHOTO_BYTES >> 20} MB: too large to be read as a photo")
        data = path.read_bytes()
    except OSError as e:
        return _Result(row["id"], read_error=f"{type(e).__name__}: {e}")
    sha = hashlib.sha256(data).hexdigest()
    with lock:
        if sha in claimed:
            return _Result(row["id"], sha)
        claimed.add(sha)
    ext = os.path.splitext(row["path"])[1].lower()
    fmt = _FORMATS.get(ext, ext.lstrip("."))
    try:
        d, problem = media.decode(data, ext, cfg.preview_size), None
    except Exception as e:
        d, problem = None, f"{type(e).__name__}: {e}"
    if _half_written(row):
        from lineagebox import check  # it needs this module
        if problem or check.cut_short(data, fmt):
            return _not_whole(row, claimed, lock, sha, problem or "it is cut short")
    if d is None:  # corrupt or unsupported content; recorded on the image so it is not retried
        return _Result(row["id"], sha, {"format": fmt, "error": problem})
    # Write failures (disk full, permissions) are not caught: they should stop the run, not mark the image bad.
    thumb = media.save_derivatives(d.image, cfg.preview_path(sha), cfg.thumb_path(sha), cfg.thumb_size)
    taken_at, source = d.taken_at, "exif"
    if not taken_at:
        taken_at, source = dates.from_filename(os.path.basename(row["path"])), "filename"
    if not taken_at:
        taken_at, source = dates.from_mtime(row["mtime"]), "mtime"
    phash = media.phash(thumb)
    # the camera says it was taken at another moment (the next shot of a group; or the date was put right by another
    # program), or it is a scanned paper: people don't retouch those, and the next one may be the same printed form
    surely = row["was_paper"] or None not in (d.shot_at, row["was_own_date"]) and d.shot_at not in (
        row["was_own_date"], row["was_taken_at"])
    return _Result(row["id"], sha, {
        "format": d.format, "width": d.width, "height": d.height, "phash": phash,
        "taken_at": taken_at, "taken_at_source": source, "camera": d.camera,
        "gps_lat": d.gps[0] if d.gps else None, "gps_lon": d.gps[1] if d.gps else None,
    }, turn=_same_picture(cfg, row, "photo", d.image, (d.width, d.height), phash, surely), shot_at=d.shot_at)


def _not_whole(row, claimed: set[str], lock: threading.Lock, sha: str, problem: str) -> _Result:
    """A changed file that can't be read whole: another program may still be writing it, so it is tried again after a
    while (retry.py). Still so after CUT_SHORT times, it is its photo's file, damaged (Cleanup → Damaged files), until it
    is saved again."""
    with lock:
        claimed.discard(sha)
    if (row["tries"] or 0) >= CUT_SHORT:
        return _Result(row["id"], damage=f"changed, and can't be read whole since: {problem}")
    return _Result(row["id"], read_error=f"it changed, and can't be read whole now: {problem}", later=True)


def _same_picture(cfg: Config, row, kind: str, picture: Image.Image | None, size: tuple[int, int] | None = None,
                  phash: int | None = None, surely: bool = False) -> int | None:
    """How a changed file's picture was turned since it was its photo's (media.same_picture), or None when it is
    another one, or the file is new. By the photo's preview, or when that is gone by its fingerprint and proportions.
    surely: something says it is another one, so it must be all but identical."""
    if row["was"] is None or row["was_error"] or row["was_media"] != kind or picture is None:
        return None
    try:
        with Image.open(cfg.preview_path(row["was_sha"])) as old:
            old.draft("RGB", (2 * media.SAME_SIDE, 2 * media.SAME_SIDE))
            return media.same_picture(old.convert("RGB"), picture, surely)
    except OSError:
        if surely or None in (phash, size, row["was_phash"], row["was_width"]):
            return None
        shape = row["was_width"] * size[1] / (row["was_height"] * size[0])
        return 0 if abs(shape - 1) <= media.SAME_SHAPE and _bits(row["was_phash"] ^ phash) <= SAME_PRINT else None


def _process_video(cfg: Config, claimed: set[str], lock: threading.Lock, row) -> _Result:
    """Runs in a worker thread: no database access."""
    path = cfg.source_path(row["path"])
    digest, head = hashlib.sha256(), bytearray()
    try:
        with open(path, "rb") as f:
            while chunk := f.read(4 << 20):
                digest.update(chunk)
                if len(head) < video.HEAD_BYTES:
                    head += chunk[:video.HEAD_BYTES - len(head)]
    except OSError as e:
        return _Result(row["id"], read_error=f"{type(e).__name__}: {e}")
    sha = digest.hexdigest()
    with lock:
        if sha in claimed:
            return _Result(row["id"], sha)
        claimed.add(sha)
    ext = os.path.splitext(row["path"])[1].lower()
    try:
        p = video.probe(path)
        if p.sound_only:
            return _sound(cfg, row, sha, ext, path, p, bytes(head))
        # a Live Photo's clip is shown with its still: one frame of it, from the middle, is enough
        clip = live.looks_like_clip(path, p.duration)
        frames = _video_frames(cfg, path, p, sha, [round(p.duration / 2, 3)] if clip else None)
        taken_at, source = video.taken_at(p, bytes(head), os.path.basename(row["path"]))
    except (video.Unavailable, video.TimedOut) as e:  # nothing known to be wrong with it: read again after a while
        with lock:
            claimed.discard(sha)
        return _Result(row["id"], read_error=f"video: {e}", later=True)
    except video.Error as e:  # damaged, or not a video ffmpeg knows: recorded on the image so it is not read again
        if _half_written(row):
            return _not_whole(row, claimed, lock, sha, str(e))
        return _Result(row["id"], sha, {"format": ext.lstrip("."), "media": "video", "error": f"video: {e}"})
    except OSError:  # the disk its frames go on (full, not writable): the run stops, as for photos
        raise
    except Exception as e:  # something in the file this code doesn't expect: recorded on it, never stopping a pass
        return _Result(row["id"], sha, {"format": ext.lstrip("."), "media": "video",
                                        "error": f"video: {type(e).__name__}: {e}"})
    if not taken_at:
        taken_at, source = dates.from_mtime(row["mtime"]), "mtime"
    return _Result(row["id"], sha, {
        "format": ext.lstrip("."), "media": "video", "width": p.width, "height": p.height, "duration": p.duration,
        "codecs": p.codecs, "playable": "original" if video.plays_in_browsers(ext, p) else "needed",
        "taken_at": taken_at, "taken_at_source": source, "camera": p.camera,
        "gps_lat": p.gps[0] if p.gps else None, "gps_lon": p.gps[1] if p.gps else None,
    }, frames, turn=_same_length(cfg, row, "video", sha, p.duration))


def _same_length(cfg: Config, row, kind: str, sha: str, duration: float | None) -> int | None:
    """_same_picture for a video or a recording: by its length, and its clearest frame or its sound wave."""
    if row["was"] is None or row["was_media"] != kind or None in (duration, row["was_duration"]) \
            or abs(duration - row["was_duration"]) > SAME_LENGTH:
        return None
    try:
        with Image.open(cfg.preview_path(sha)) as new:
            if kind == "audio":
                with Image.open(cfg.preview_path(row["was_sha"])) as old:
                    return 0 if media.same_wave(old, new) else None
            return _same_picture(cfg, row, kind, new.convert("RGB"))
    except OSError:
        return None


def _hash_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(4 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _process_paper(cfg: Config, claimed: set[str], lock: threading.Lock, row) -> _Result:
    """A paper that is a file of its own (papers.py). Runs in a worker thread: no database access."""
    path = cfg.source_path(row["path"])
    try:
        sha = _hash_file(path)
    except OSError as e:
        return _Result(row["id"], read_error=f"{type(e).__name__}: {e}")
    with lock:
        if sha in claimed:
            return _Result(row["id"], sha)
        claimed.add(sha)
    ext = os.path.splitext(row["path"])[1].lower()
    fmt = papers.format_of(ext) or ext.lstrip(".")
    try:
        read = papers.read_file(path, ext)
    except OSError as e:  # unreadable just now (a share hiccup): read again on the next pass
        with lock:
            claimed.discard(sha)
        return _Result(row["id"], read_error=f"{type(e).__name__}: {e}")
    except papers.Damaged as e:  # recorded on it, as a photo that can't be decoded is
        if _half_written(row):
            return _not_whole(row, claimed, lock, sha, str(e))
        return _Result(row["id"], sha, {"format": fmt, "media": "document", "error": f"paper: {e}"})
    except Exception as e:  # something in the file this code doesn't expect: recorded on it, never stopping a pass
        return _Result(row["id"], sha, {"format": fmt, "media": "document",
                                        "error": f"paper: {type(e).__name__}: {e}"})
    if read.not_a_paper:
        return _Result(row["id"], sha, {"format": fmt, "media": "document", "error": papers.NOT_A_PAPER})
    taken_at, source = dates.from_filename(os.path.basename(row["path"])), "filename"
    if not taken_at:
        taken_at, source = dates.from_mtime(row["mtime"]), "mtime"
    width = height = None
    if read.picture is not None:
        picture = read.picture
        picture.thumbnail((cfg.preview_size, cfg.preview_size), Image.Resampling.LANCZOS)
        media.save_derivatives(picture, cfg.preview_path(sha), cfg.thumb_path(sha), cfg.thumb_size)
        width, height = picture.size
    # a scan without words is known by its first page alone, and the next one may be the same printed form
    same = _same_picture(cfg, row, "document", read.picture, surely=not any(read.pages))
    read.picture = None  # saved: not kept in memory with the batch
    # no fingerprint (phash): printed pages look alike, and near-duplicate groups would put different papers together
    return _Result(row["id"], sha, {
        "format": fmt, "media": "document", "width": width, "height": height,
        "taken_at": taken_at, "taken_at_source": source, "stage": STAGE_INGEST | NOTHING_TO_SEE,
    }, paper=read, turn=same)


def remake_paper(cfg: Config, sha: str, path) -> None:
    """A paper file's preview and thumbnail made again from it, as ingest made them. Raises what reading it raises."""
    read = papers.read_file(path, os.path.splitext(str(path))[1].lower())
    if read.picture is None:
        raise papers.Damaged("it has no picture to show")
    read.picture.thumbnail((cfg.preview_size, cfg.preview_size), Image.Resampling.LANCZOS)
    media.save_derivatives(read.picture, cfg.preview_path(sha), cfg.thumb_path(sha), cfg.thumb_size)


def _sound(cfg: Config, row, sha: str, ext: str, path, p: video.Probe, head: bytes) -> _Result:
    """A recording: its sound wave as its picture, its length and dates. Runs in a worker thread."""
    if p.song:
        return _Result(row["id"], sha, {"format": ext.lstrip("."), "media": "audio", "error": SONG})
    _sound_picture(cfg, path, sha)
    taken_at, source = video.taken_at(p, head, os.path.basename(row["path"]))
    if not taken_at:
        taken_at, source = dates.from_mtime(row["mtime"]), "mtime"
    return _Result(row["id"], sha, {
        "format": ext.lstrip("."), "media": "audio", "duration": p.duration, "codecs": p.codecs,
        "playable": "original" if video.plays_in_browsers(ext, p) else "needed",
        "taken_at": taken_at, "taken_at_source": source, "camera": p.camera,
        "gps_lat": p.gps[0] if p.gps else None, "gps_lon": p.gps[1] if p.gps else None,
        "stage": STAGE_INGEST | NOTHING_TO_SEE,
    }, turn=_same_length(cfg, row, "audio", sha, p.duration))


def _sound_picture(cfg: Config, path, sha: str) -> None:
    """A recording's preview and thumbnail: its sound wave, or a plain picture when it can't be drawn."""
    try:
        picture = video.waveform(path)
    except (video.Unavailable, video.TimedOut):  # nothing known to be wrong with it: read again later
        raise
    except video.Error:  # its sound plays, but ffmpeg can't draw it: the tile still says it is a recording
        picture = Image.new("RGB", (1600, 600), (238, 241, 245))
    media.save_derivatives(picture, cfg.preview_path(sha), cfg.thumb_path(sha), cfg.thumb_size)


def _video_frames(cfg: Config, path, p: video.Probe, sha: str,
                  times: list[float] | None = None) -> list[tuple[int, float]]:
    """Take and save a video's frames; the clearest becomes its preview and thumbnail. Returns (idx, seconds)."""
    kept: list[tuple[float, int]] = []  # (seconds, fingerprint) of the frames saved
    first = poster = None
    for at in times or video.sample_times(p.duration):
        try:
            im = video.frame(path, at, cfg.preview_size, p)
        except video.Unavailable:  # the file can't be read just now: the whole of it is read again later
            raise
        except video.TimedOut:  # a tape with no index decoded from its start: every later frame would take longer
            if first is None:   # still (120 on a two-hour tape), so it keeps those it has; none: read again later
                raise
            break
        except video.Error:
            continue  # past the real end (durations are estimates), or a damaged stretch
        first = first or (at, im)
        sharp, fingerprint = quality.sharpness_of(im), media.phash(im)
        if sharp < BLANK_FRAME or any(_bits(fingerprint ^ k[1]) <= SAME_FRAME for k in kept):
            continue
        media.atomic_save(im, cfg.frame_path(sha, len(kept)), "JPEG", quality=85)
        if poster is None or sharp > poster[0]:
            poster = (sharp, im)
        kept.append((at, fingerprint))
    if first is None and times:  # the frames asked for (a Live Photo's clip) couldn't be read: the usual ones
        return _video_frames(cfg, path, p, sha)
    if not kept:  # only blank frames: keep one anyway, so the video can be seen and played
        if first is None:
            raise video.Error("no frame could be read")
        media.atomic_save(first[1], cfg.frame_path(sha, 0), "JPEG", quality=85)
        kept, poster = [(first[0], 0)], (0.0, first[1])
    media.save_derivatives(poster[1], cfg.preview_path(sha), cfg.thumb_path(sha), cfg.thumb_size)
    return [(idx, at) for idx, (at, _) in enumerate(kept)]


def _rebuild(con: sqlite3.Connection, cfg: Config, stop: Callable[[], bool] | None) -> int:
    """Make the preview, thumbnail and video frames again for photos that were gone (their files deleted, see
    cleanup.drop_derivatives) and are back on the share. Returns how many. A file that can't be read is tried again
    on the next pass."""
    rows = con.execute(f"""SELECT i.id, i.sha256, i.media, (SELECT min(f.path) FROM file f
                                                         WHERE f.image_id = i.id AND NOT f.missing AND NOT f.changed)
                                                         AS path
                           FROM image i WHERE NOT (i.stage & {STAGE_INGEST}) AND {ON_SHARE}""").fetchall()
    rows = [r for r in rows if r["path"] is not None]  # only a changed file: read again as one
    done = 0

    def again(r) -> bool:
        try:
            remake_photo(cfg, r["sha256"], cfg.source_path(r["path"]))
            return True
        except Exception:  # unreadable just now (a share hiccup, a file being copied): left for the next pass
            return False
    photos = [r for r in rows if r["media"] == "photo"]
    with ThreadPoolExecutor(cfg.ingest_threads) as pool:  # a whole library's, after its previews were lost
        for start in range(0, len(photos), window := cfg.ingest_threads * 4):
            if stop is not None and stop():
                return done
            chunk = photos[start:start + window]
            made = [(r["id"],) for r, ok in zip(chunk, pool.map(again, chunk)) if ok]
            con.executemany(f"UPDATE image SET stage = stage | {STAGE_INGEST} WHERE id = ?", made)
            con.commit()
            done += len(made)
    for r in rows:
        if r["media"] == "photo":
            continue
        if stop is not None and stop():
            break
        path = cfg.source_path(r["path"])
        try:
            if r["media"] == "audio":
                path.stat()  # gone for now (a share hiccup): not drawn as a blank, which would be kept
                _sound_picture(cfg, path, r["sha256"])
            elif r["media"] == "document":
                remake_paper(cfg, r["sha256"], path)
            elif r["media"] == "video":
                p = video.probe(path)
                poster = None
                for idx, at in con.execute("SELECT idx, at FROM video_frame WHERE image_id = ? ORDER BY idx",
                                           (r["id"],)).fetchall():
                    im = video.frame(path, at, cfg.preview_size, p)
                    media.atomic_save(im, cfg.frame_path(r["sha256"], idx), "JPEG", quality=85)
                    sharp = quality.sharpness_of(im)
                    if poster is None or sharp > poster[0]:
                        poster = (sharp, im)
                if poster is None:
                    raise video.Error("no frame could be read")
                media.save_derivatives(poster[1], cfg.preview_path(r["sha256"]), cfg.thumb_path(r["sha256"]),
                                       cfg.thumb_size)
        except Exception:  # unreadable just now (a share hiccup, a file being copied): left for the next pass
            continue
        con.execute(f"UPDATE image SET stage = stage | {STAGE_INGEST} WHERE id = ?", (r["id"],))
        con.commit()
        done += 1
    return done


def remake_photo(cfg: Config, sha: str, path) -> None:
    """A photo's preview and thumbnail made again from its original (path, on the share), as ingest made them. Raises
    what reading or decoding it raises. Also the web app's, for a picture asked for and found gone (web/remake.py)."""
    if path.stat().st_size > MAX_PHOTO_BYTES:
        raise ValueError(f"over {MAX_PHOTO_BYTES >> 20} MB: too large to be read as a photo")
    d = media.decode(path.read_bytes(), os.path.splitext(str(path))[1].lower(), cfg.preview_size)
    media.save_derivatives(d.image, cfg.preview_path(sha), cfg.thumb_path(sha), cfg.thumb_size)


def recolor(con: sqlite3.Connection, cfg: Config, stop: Callable[[], bool] | None = None) -> int:
    """Previews made before photos' color profiles were read (media.color_profile) show an iPhone's colors duller than they
    are: those of such photos are made again, the newest first, for COLOR_MINUTES a pass. COLORS_KEY, set by a migration,
    says how far it is; only the start of the other photos' files is read. Those of a watched folder whose disk is away
    keep theirs, rather than hold up all the others. Returns how many were made again."""
    below = settings.get(con, COLORS_KEY)
    if below is None:
        return 0
    from lineagebox import scan  # it needs more of LineageBox than ingest does
    there = tuple(f"{w}/" for w in cfg.folders if scan.reachable(con, cfg, w))
    if not there:
        return 0
    rows = con.execute(f"""SELECT i.id, i.sha256, (SELECT min(f.path) FROM file f WHERE f.image_id = i.id
                                                     AND NOT f.missing AND NOT f.changed) AS path
                           FROM image i WHERE i.id < ? AND i.media = 'photo' AND i.stage & {STAGE_INGEST} AND {ON_SHARE}
                           ORDER BY i.id DESC""", (below,)).fetchall()
    rows = [r for r in rows if r["path"] and r["path"].startswith(there)]
    until, made = time.monotonic() + COLOR_MINUTES * 60, 0

    def again(r) -> bool | None:
        try:
            path = cfg.source_path(r["path"])
            with media.open_picture(path) as im:
                if media.color_profile(im) is None:
                    return False
            remake_photo(cfg, r["sha256"], path)
            return True
        except OSError as e:  # not a picture Pillow opens (most raw files), or one LineageBox may not read
            return False if e.errno in (None, errno.EACCES, errno.EPERM) else None  # or gone, by itself or its disk
        except Exception:
            return False
    with ThreadPoolExecutor(cfg.ingest_threads) as pool:
        for start in range(0, len(rows), window := cfg.ingest_threads * 8):
            if time.monotonic() > until or (stop is not None and stop()):
                return made
            chunk = rows[start:start + window]
            results = list(pool.map(again, chunk))
            if results.count(None) > len(chunk) // 2:  # the disk went away: from here again on the next pass
                return made
            for r, done in zip(chunk, results):
                if done:  # what was made from the preview goes with it, and is made again when it is shown
                    for path in (cfg.sharp_thumb_path(r["sha256"]), *(crop for (face_id,) in con.execute(
                            "SELECT id FROM face WHERE image_id = ?", (r["id"],)) for crop in cfg.face_crops(face_id))):
                        path.unlink(missing_ok=True)
            made += sum(map(bool, results))
            settings.put(con, COLORS_KEY, chunk[-1]["id"])
    settings.forget(con, COLORS_KEY)
    con.commit()
    return made


def _bits(x: int) -> int:
    return bin(x & 0xFFFFFFFFFFFFFFFF).count("1")


def _record(con: sqlite3.Connection, cfg: Config, r: _Result, waiting: dict[str, list[int]], stats: IngestStats,
            old: list) -> None:
    """One file read, written down. old: gets the files made from a photo's contents before it was saved again."""
    stats.processed += 1
    if r.read_error:
        con.execute("UPDATE file SET error = ? WHERE id = ?", (r.read_error, r.file_id))
        if r.later:  # left out of the next passes for a while: ffmpeg would take as long again
            retry.note(con, "ingest", r.file_id, r.read_error)
        stats.read_errors += 1
        return
    retry.done(con, "ingest", [r.file_id])
    if r.size is not None:
        con.execute("UPDATE file SET size = ?, mtime = ? WHERE id = ?", (r.size, r.mtime, r.file_id))
    if r.damage:
        con.execute("UPDATE file SET damage = ?, checked_at = ?, error = NULL WHERE id = ?",
                    (r.damage, clock.now(), r.file_id))
        stats.read_errors += 1
        return
    if r.image is None:
        stats.duplicates += 1
        found = con.execute("SELECT id FROM image WHERE sha256 = ?", (r.sha256,)).fetchone()
        if found is None:  # the copy that claimed this content is still being decoded
            waiting.setdefault(r.sha256, []).append(r.file_id)
            return
        if _replaced(con, found[0], [r.file_id], stats) and found[0] > stats.newest:
            con.execute("UPDATE image SET hidden = 1 WHERE id = ?", found)  # its other copy was read a moment ago
        _link(con, found[0], [r.file_id])
        return
    row = {"media": "photo", "width": None, "height": None, "phash": None, "taken_at": None, "taken_at_source": None,
           "camera": None, "gps_lat": None, "gps_lon": None, "duration": None, "codecs": None, "playable": None,
           "error": None, "stage": STAGE_INGEST, **r.image, "sha256": r.sha256}
    was = _was(con, r.file_id)
    if was is not None and _carry_on(con, cfg, r, row, was, old):
        stats.kept += 1
        files = [r.file_id, *waiting.pop(r.sha256, [])]
        _replaced(con, was["id"], files, stats)
        _link(con, was["id"], files)
        return
    if was is not None and was["sha256"] == r.sha256:  # contents that couldn't be read before, read once more
        image_id = was["id"]
        con.execute("""UPDATE image SET media = :media, format = :format, width = :width, height = :height, phash = :phash,
                              taken_at = :taken_at, taken_at_source = :taken_at_source, camera = :camera,
                              gps_lat = :gps_lat, gps_lon = :gps_lon, duration = :duration, codecs = :codecs,
                              playable = :playable, stage = :stage, error = :error WHERE id = :id""",
                    {**row, "id": image_id})
        con.execute("DELETE FROM video_frame WHERE image_id = ?", (image_id,))
    else:
        image_id = con.execute("""
            INSERT INTO image(sha256, media, format, width, height, phash, taken_at, taken_at_source, camera,
                              gps_lat, gps_lon, duration, codecs, playable, stage, error)
            VALUES (:sha256, :media, :format, :width, :height, :phash, :taken_at, :taken_at_source, :camera,
                    :gps_lat, :gps_lon, :duration, :codecs, :playable, :stage, :error)""", row).lastrowid
    con.executemany("INSERT INTO video_frame(image_id, idx, at) VALUES (?, ?, ?)",
                    ((image_id, idx, at) for idx, at in r.frames))
    if r.paper is not None and row["error"] is None:
        from lineagebox import historical  # it needs more of LineageBox than ingest does
        historical.add_file_paper(con, image_id, r.paper)
    camera_clock.apply_new(con, image_id, row["camera"])  # a camera's clock put right before: this photo too
    stats.new_images += 1
    stats.decode_errors += row["error"] is not None
    files = [r.file_id, *waiting.pop(r.sha256, [])]
    if _replaced(con, image_id, files, stats):  # under the name of a hidden photo: hidden too, until someone shows it
        con.execute("UPDATE image SET hidden = 1 WHERE id = ?", (image_id,))
    _link(con, image_id, files)


def _replaced(con: sqlite3.Connection, image_id: int, file_ids: list[int], stats: IngestStats) -> bool:
    """Note those of a photo's files (copies of each other) that were other photos until now. Whether one was hidden."""
    old = [was for f in file_ids if (was := _was(con, f)) is not None and was["id"] != image_id]
    stats.replaced += [(was["path"], was["id"]) for was in old]
    return any(was["hidden"] for was in old)


def _was(con: sqlite3.Connection, file_id: int) -> sqlite3.Row | None:
    """The photo a changed file has been until now, with the file's path."""
    return con.execute("""SELECT i.*, f.path FROM file f JOIN image i ON i.id = f.image_id
                          WHERE f.id = ? AND f.changed""", (file_id,)).fetchone()


def _other_file(con: sqlite3.Connection, image_id: int, file_id: int | None = None) -> bool:
    """Whether a file of the photo on the share, besides this one, still holds what the catalog read."""
    return con.execute("SELECT 1 FROM file WHERE image_id = ? AND id IS NOT ? AND NOT missing AND NOT changed LIMIT 1",
                       (image_id, file_id)).fetchone() is not None


def _has_work(con: sqlite3.Connection, image_id: int) -> bool:
    """Whether people gave the photo anything: a name, a date, a tag, words, a place in an album..."""
    return con.execute("""
        SELECT 1 FROM image i WHERE i.id = :i AND (i.hidden OR i.taken_at_source = 'user'
          OR EXISTS (SELECT 1 FROM face WHERE image_id = :i AND assigned_by = 'user')
          OR EXISTS (SELECT 1 FROM image_person WHERE image_id = :i)
          OR EXISTS (SELECT 1 FROM image_tag WHERE image_id = :i AND source = 'user')
          OR EXISTS (SELECT 1 FROM image_place WHERE image_id = :i)
          OR EXISTS (SELECT 1 FROM comment WHERE image_id = :i) OR EXISTS (SELECT 1 FROM story WHERE image_id = :i)
          OR EXISTS (SELECT 1 FROM album_photo WHERE image_id = :i)
          OR EXISTS (SELECT 1 FROM tour_photo WHERE image_id = :i)
          OR EXISTS (SELECT 1 FROM favourite WHERE image_id = :i))""", {"i": image_id}).fetchone() is not None


def _carry_on(con: sqlite3.Connection, cfg: Config, r: _Result, new: dict, was: sqlite3.Row, old: list) -> bool:
    """A photo another program saved again goes on as itself: its row (was) takes the file's new contents (new), and
    everything people gave it and LineageBox found in it stays, its faces turned as the picture was. False, with
    nothing done, when it isn't the same picture, when another file of it is as it was (that one is the photo), or when
    LineageBox itself wrote into it since."""
    image_id = was["id"]
    same = _same_paper(con, image_id, r) if r.paper is not None else r.turn is not None
    if (not same or was["media"] != new["media"] or was["sha256"] != r.was_sha
            or _other_file(con, image_id, r.file_id)):
        return False
    turn = r.turn or 0
    frames = {idx: at for idx, at in con.execute("SELECT idx, at FROM video_frame WHERE image_id = ?", (image_id,))}
    if any(idx not in frames or abs(frames.pop(idx) - at) > 0.1 for idx, at in r.frames) or (turn and frames):
        return False  # its faces are on other frames than these
    con.execute("""UPDATE image SET sha256 = :sha256, format = :format, width = :width, height = :height, phash = :phash,
                          duration = :duration, codecs = :codecs, camera = coalesce(:camera, camera),
                          gps_lat = coalesce(:gps_lat, gps_lat), gps_lon = coalesce(:gps_lon, gps_lon),
                          playable = CASE WHEN playable = 'copy' AND :turn = 0 THEN 'copy' ELSE :playable END,
                          sharpness = NULL, stage = stage | :stage WHERE id = :id""",
                {**new, "id": image_id, "turn": turn})
    _new_date(con, was, new, r)
    if turn:
        writeback.turn_faces(con, image_id, turn)
    if r.paper is not None:
        _new_words(con, image_id, r.paper)
    # its files that are gone hold what it was: read again, should they come back
    con.execute("UPDATE file SET changed = 1 WHERE image_id = ? AND missing", (image_id,))
    con.execute("DELETE FROM metadata_read WHERE image_id = ?", (image_id,))  # what the other program wrote in it
    con.execute("INSERT OR IGNORE INTO search_stale(image_id) VALUES (?)", (image_id,))
    sha = was["sha256"]
    old += [(cfg.preview_path(sha), None), (cfg.thumb_path(sha), None), (cfg.sharp_thumb_path(sha), None)]
    old += [(cfg.frame_path(sha, idx), None) for idx, _ in r.frames]
    old += [(cfg.frame_path(sha, idx), cfg.frame_path(r.sha256, idx)) for idx in frames]  # taken later (chapters.py)
    if r.paper is not None:
        old += [(cfg.page_path(sha, n), None) for (n,) in con.execute(
            "SELECT n FROM paper_page WHERE paper_id = ?", (image_id,))]
    return True


def _new_date(con: sqlite3.Connection, was: sqlite3.Row, new: dict, r: _Result) -> None:
    """A photo saved again takes the camera's date its file has now, when another program put it right there; a file
    that lost its date leaves the photo the one it had, and so does one whose only date is when it was saved, as
    editors note it. A date set by hand stays: only the automatic one to go back to changes, and not to the date set by
    hand that was written into the file (writeback.write_date)."""
    date, source = new["taken_at"], new["taken_at_source"]
    if source not in camera_clock.OWN or date in (camera_clock.own_date(was), was["taken_at"]):
        return
    if new["media"] == "photo" and date != r.shot_at:
        return
    saved = dates.from_mtime(r.mtime)
    if saved and abs(datetime.fromisoformat(date) - datetime.fromisoformat(saved)) < timedelta(days=1):
        return
    column = "auto_taken_at" if was["taken_at_source"] == "user" else "taken_at"
    con.execute(f"UPDATE image SET {column} = ?, {column}_source = ?, camera_taken_at = NULL WHERE id = ?",
                (date, source, was["id"]))
    camera_clock.apply_new(con, was["id"], new["camera"] or was["camera"])


_WORDS = re.compile(r"\w+")


def _same_paper(con: sqlite3.Connection, paper_id: int, r: _Result) -> bool:
    """Whether a paper that is a file (a letter in Word, a PDF) is still the same one: most of its words are left in it
    (of the shorter of the two: more may have been written on), or, a scan without words, its first page looks the
    same and it has as many."""
    def runs(pages) -> set:
        words = _WORDS.findall(" ".join(t for t in pages if t).lower())
        return {tuple(words[k:k + 3]) for k in range(max(1, len(words) - 2))} if words else set()
    had = con.execute("SELECT text, text_source FROM paper_page WHERE paper_id = ? ORDER BY n", (paper_id,)).fetchall()
    before, now = runs(t for t, source in had if source == "file"), runs(r.paper.pages)
    if not now or not before:
        return r.turn == 0 and len(had) == max(1, len(r.paper.pages))
    return len(before & now) >= SAME_WORDS * min(len(before), len(now))


def _new_words(con: sqlite3.Connection, paper_id: int, read: papers.Read) -> None:
    """The pages of a paper saved again, as the file says them now; words a person corrected stay. Its title, its date
    and whom it names stay as they are; what it says is summed up again (paper_cards.py)."""
    now = {n: text for n, text in enumerate(read.pages, 1) if text is not None}
    had = {n: (text, source) for n, text, source in con.execute(
        "SELECT n, text, text_source FROM paper_page WHERE paper_id = ?", (paper_id,))}
    if (len(had) == max(1, len(read.pages))
            and all(now.get(n) == t for n, (t, source) in had.items() if source == "file")):
        return
    con.execute("DELETE FROM paper_page WHERE paper_id = ? AND text_source IS NOT 'user'", (paper_id,))
    from lineagebox import historical  # it needs more of LineageBox than ingest does
    historical.add_file_paper(con, paper_id, read)  # only what isn't there: its document row is
    con.execute("UPDATE document SET card_at = NULL WHERE image_id = ?", (paper_id,))


def _link(con: sqlite3.Connection, image_id: int, file_ids: list[int]) -> None:
    con.executemany("UPDATE file SET image_id = ?, changed = 0, error = NULL WHERE id = ?",
                    ((image_id, f) for f in file_ids))
