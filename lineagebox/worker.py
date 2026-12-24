"""Keeps the catalog up to date on its own (the Docker `worker` service).

A pass runs every stage, and each stage only does what is new, so an idle pass takes seconds. A pass starts:
- every worker_interval_minutes,
- right away when someone presses "Check now" on the Status page or saves a setting (a newly watched folder is
  scanned at once),
- when the describing schedule's window opens, and when Ollama answers again after being unreachable (the machine
  that runs it was asleep or off).

Transcribing videos (the Whisper service) keeps to the describing hours too, as it usually runs on the same machine as
Ollama; a backlog of it takes up to half an interval of each pass, and describing goes on after it. The 720p copies of
videos are made by a service of their own (copies.py).

Describing a backlog takes many hours, so it stops once the pass has gone on for an interval (and when its window
closes, a setting changes or "Check now" is pressed). The next pass then starts at once: it picks up new photos first
and carries on describing. The stages before it can use up a short interval by themselves, so describing always gets
DESCRIBE_LEAST minutes of a pass, and the AI's other stages AI_LEAST.

What the worker is doing goes into the settings table ("worker") and the activity table, for the Status page.
"""
import contextlib
import math
import sqlite3
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from datetime import datetime, timedelta

from lineagebox import (accounts, backup, check, cleanup, dedup, faces, orientation, people, places, quality, search,
                        settings, slideshow, speech, storage, updates, video)
from lineagebox import clock, db, imports, sidecars
from lineagebox import chapters, music, stories
from lineagebox import changes, outbox
from lineagebox import scan_dates  # the dates written on scanned documents, read by the AI
from lineagebox import headcount  # the AI's careful count of the people in a photo, for the lists of faces missed
from lineagebox import paper_reading  # the words of historical papers, copied out by the AI
from lineagebox import paper_cards  # what each historical paper is and whom it names, read from its words
from lineagebox import photo_backs  # the backs of prints scanned front and back: their dates, read by the AI
from lineagebox import progress  # what is left of each kind of work, noted for the Status page's time left
from lineagebox import telemetry  # usage reports, once a day, with the parts an admin ticked
from lineagebox.activity import forget_problem, log, note_problem
from lineagebox.config import Config
from lineagebox.describe import FAILING, describe, failing as describe_failing
from lineagebox.faces import detect
from lineagebox.folders import date_from_folders, parse_folders
from lineagebox.ingest import ingest, recolor
from lineagebox.llm import ModelProblem, Ollama
from lineagebox.scan import scan, why_unread

IN_DOCKER = Path("/.dockerenv").exists()  # the worker only reads the photo folders there (compose.yaml)
TICK = 15            # seconds between looks at the clock, "Check now" and the settings
BEAT = 60            # seconds between heartbeats, whatever it is doing (beating)
OLLAMA_RETRY = 300   # seconds between checks whether an unreachable Ollama is back
UNNAMED_KEY = "scan_unnamed"  # settings: files and folders the scan left out for their names, as last told


@dataclass
class PassResult:
    run_again: bool = False         # a stage was stopped with work left: start the next pass at once
    waiting_for: str | None = None  # why photos are left undescribed: "schedule", "ollama" (not answering) or "model"
                                    # (its model is missing or can't see); "folders": none are watched yet


def set_state(con: sqlite3.Connection, **changes) -> None:
    state = settings.get(con, "worker", {})
    state.update(changes, heartbeat=clock.now())
    settings.put(con, "worker", state)


@contextlib.contextmanager
def beating(base: Config):
    """While the worker works, its heartbeat from a thread of its own, every BEAT seconds: a stage can go on for an
    hour without a word (a long video, a slow disk), and one that died in the middle of a stage would otherwise look
    busy with it for ever."""
    over = threading.Event()

    def beat():
        con = None
        while True:
            try:
                con = con or db.connect(base, migrate_schema=False)
                settings.put(con, "worker_beat", clock.now())
            except Exception:  # the catalog busy for long, or full, or out of reach a moment: again in a minute
                if con is not None:
                    con.rollback()
            if over.wait(BEAT):
                break
        if con is not None:
            con.close()

    thread = threading.Thread(target=beat, daemon=True, name="heartbeat")
    thread.start()
    try:
        yield
    finally:
        over.set()
        thread.join(5)


class Stopper:
    """Asked by the long stages, as they go, whether to stop; looks at the database at most every TICK seconds.

    Reading new photos stops when Check now is pressed or a setting is saved (the next pass starts at once, with the
    new settings). Describing also stops when its hours are over, and once the pass has gone on for an interval.
    """

    def __init__(self, con: sqlite3.Connection, base: Config, budget_seconds: float):
        self.con, self.base = con, base
        self.started, self.started_at = time.monotonic(), clock.now()
        self.budget = budget_seconds
        self.looked = 0.0
        self.told: str | None = None  # someone wants a new pass: every stage stops, and the pass with it
        self.hours_over = False
        self.reason: str | None = None  # why a stage was last told to stop

    def __call__(self, describing: bool = True, not_before: float = 0.0) -> bool:
        """not_before: when (time.monotonic) the end of the interval counts for the stage asking (at_least)."""
        now = time.monotonic()
        if not self.told and now - self.looked >= TICK:
            self.looked = now
            try:
                self._look()
            except sqlite3.OperationalError:  # the web app held the database a long time: look again next time
                pass
        if self.told:
            self.reason = self.told
        elif describing and self.hours_over:
            self.reason = "the describing hours are over"
        elif describing and now >= max(self.started + self.budget, not_before):
            self.reason = "time to look for new photos"
        else:
            return False
        return True

    def _look(self) -> None:
        set_state(self.con)  # heartbeat
        if (settings.get(self.con, "run_requested") or "") > self.started_at:
            self.told = "Check now was pressed"
        elif (settings.get(self.con, slideshow.WAKE) or "") > self.started_at:
            self.told = "someone asked for a slideshow video"
        elif (settings.get(self.con, "saved_at") or "") > self.started_at:
            self.told = "the settings changed"
        self.hours_over = not settings.may_describe(settings.current(self.con, self.base), datetime.now())

    def reading(self) -> bool:
        return self(describing=False)

    def at_least(self, minutes: float):
        """A stop() for a stage of the AI's that starts now: it gets this long, however much of the interval the
        stages before it used."""
        not_before = time.monotonic() + minutes * 60
        return lambda: self(not_before=not_before)


CHECK_MINUTES = 20  # files checked for damage per pass, at most: the first passes work through the whole library
VIDEO_MINUTES = 30  # slideshow videos made in a pass: no new one is started after this long
CHAPTER_MINUTES = 20  # long videos looked at for chapters per pass (chapters.py): none started after this long
# Photos described again as asked, and descriptions read for search by meaning, each per pass at most: a thousand
# asked for take hours, and would otherwise use up the whole pass, leaving the stages after them none of it
ASKED_MINUTES = 20
# every photo given the closer look a photo's page gives (faces.look_again_all): its first pass takes about 16 hours
# on a small router for 38,000 photos, this long a pass at most, so the other stages go on meanwhile
ROUND_MINUTES = 30
# the words of historical papers read per pass at most (paper_reading.py): a box of letters is hundreds of pages, each
# half a minute to a minute on a graphics card, so the other stages go on meanwhile
PAPER_MINUTES = 30
# What the AI's stages get of a pass whose interval the stages before them have used up. The closer look and the check
# for damage alone take 50 minutes, for a day or more on a big library, and a backlog of videos keeps Whisper busy as
# long: with a look for new photos every half hour, today's photos would not be described until all that was done
AI_LEAST = 5
DESCRIBE_LEAST = 20


def _for_minutes(minutes: float, stop: Stopper | None, describing: bool = False):
    """A stop() for a stage that gets this long, or less when the pass is told to stop (describing: or when the
    describing hours or, after AI_LEAST, the pass's interval are over)."""
    until = time.monotonic() + minutes * 60
    told = None if stop is None else stop.at_least(AI_LEAST) if describing else stop.reading
    return lambda: time.monotonic() > until or (told is not None and told())


def run_once(con: sqlite3.Connection, cfg: Config, stop: Stopper | None = None) -> PassResult:
    # what was wrong with a service that is switched off is nobody's problem any more, and only using it would say so
    for service, on in (("ollama", cfg.describe_enabled), ("reading", cfg.describe_enabled and cfg.ollama_read_model),
                        ("meaning", cfg.describe_enabled and cfg.ollama_embed_model),
                        ("whisper", cfg.transcribe_enabled and cfg.whisper_url), ("faces", cfg.faces_enabled),
                        ("places", cfg.places_lookup), ("sidecars", cfg.sidecars_enabled), ("folders", cfg.folders)):
        if not on:
            forget_problem(con, service)
    if not cfg.folders:  # a new catalog: nothing to do until a folder is picked on the Settings page (which starts a pass)
        set_state(con, stage=None, stage_since=None)
        return PassResult(waiting_for="folders")
    result = PassResult()

    def stage(name, fn):
        set_state(con, stage=name, stage_since=clock.now())
        try:
            return fn()
        except Exception as e:  # one broken stage must not stop the others, or the next pass
            con.rollback()
            print(traceback.format_exc(), flush=True)
            log(con, f"{name} failed: {traceback.format_exc().strip().splitlines()[-1]}")
            try:
                telemetry.note_error(con, cfg, name, e)  # its kind and line of code only, if problems are reported
            except sqlite3.Error:
                con.rollback()
            return None

    # People → Find more photos of these people: first of all, as someone is waiting for it (asking starts a pass)
    if people.finding_more(con) and (found := stage("recognize", lambda: people.find_more(con))):
        log(con, f"people: recognized {found[0]} faces, {found[1]} unnamed groups")
    s = stage("scan", lambda: scan(con, cfg))
    if s and not s.left_alone:  # photo folders that can't be read look like empty ones: said on the Status page
        note_problem(con, "folders", s.trouble)
    elif not s and (why := why_unread(cfg.share_root)):
        note_problem(con, "folders", why)
    if s:
        if s.new or s.changed or s.missing or s.errors:
            log(con, f"scan: {s.new} new, {s.changed} changed, {s.missing} newly missing, {len(s.errors)} errors"
                + (f" ({'; '.join(s.errors[:3])})" if s.errors else ""))
        if s.unnamed != settings.get(con, UNNAMED_KEY, []):  # said once, and again when others come
            if s.unnamed:
                log(con, f"scan: left out {len(s.unnamed)} files or folders whose names have characters that can't be "
                         f"read; rename them: {', '.join(s.unnamed[:5])}" + (", ..." if len(s.unnamed) > 5 else ""))
            settings.put(con, UNNAMED_KEY, s.unnamed)
        if s.missing:  # deleted, or in a folder no longer watched: out of the similar-shot and face groups
            stage("dedup", lambda: dedup.group(con))
            stage("group faces", lambda: people.cluster(con))
    # once a day, on the first pass of the day: a copy of the catalog, checked, kept for weeks (backup.py); after the
    # scan, which only notes what is on the share, and before the long stages, so that a backlog doesn't hold it up
    if backup.due(con, cfg):
        stage("back up the catalog", lambda: backup.nightly(con, cfg))
    note_problem(con, "backup", backup.problem(con, cfg))  # taken off the Status page once switched off
    # once a day: previews, thumbnails and video frames that are gone are made again by the ingest stage below
    if settings.get(con, "previews_checked") != (today := datetime.now().date().isoformat()):
        if n := stage("check previews", lambda: check.rebuild_derivatives(con, cfg)):
            log(con, f"previews: {n} photos and videos had theirs gone; making them again from the originals")
        settings.put(con, "previews_checked", today)
    # once a day too: how much room LineageBox's own files take, for the storage on Home and the Status page
    if not (settings.get(con, storage.KEY) or {}).get("measured_at", "").startswith(today):
        stage("measure storage", lambda: storage.measure_data(con, cfg))
        # changes too old to undo any more (changes.KEPT_DAYS): first, as they can keep a story's file from going
        if n := stage("forget old changes", lambda: changes.prune(con)):
            log(con, f"changes: forgot {n} made over {changes.KEPT_DAYS} days ago")
        # and recorded stories taken away a month ago, and sound files no story refers to, deleted (stories.py)
        if n := stage("tidy stories", lambda: stories.purge(con, cfg)):
            log(con, f"stories: deleted {n} recordings taken away or no longer used")
        stage("tidy music", lambda: music.sweep(con, cfg))  # slideshow music nobody has any more (music.py)
    if cfg.update_check:  # GitHub's newest release, once a day, for the Status page (updates.py)
        stage("check for updates", lambda: updates.check(con, cfg))
    if telemetry.due(con, cfg):  # the usage report, once a day, if an admin let it (telemetry.py)
        stage("usage report", lambda: telemetry.send(con, cfg))
    # tours and albums someone asked to have as a video (slideshow.py): before the long stages, so that whoever asked
    # waits minutes, not hours; asking starts a pass, as Check now does. Videos are finished once started, and between
    # them the stage gives way after VIDEO_MINUTES.
    if n := stage("slideshow videos", lambda: slideshow.make_waiting(
            con, cfg, stop=_for_minutes(VIDEO_MINUTES, None), threads=max(1, cfg.ingest_threads))):
        log(con, f"slideshow videos: made {n}")
    # Before reading new files, which can take hours (a folder of videos): when the index was made again (a schema
    # change), searching would otherwise find nothing all that time. Nothing to do on most passes.
    if n := stage("search index", lambda: search.index_new(con)):
        log(con, f"search: indexed {n} photos")
    i = stage("ingest", lambda: ingest(con, cfg, show_progress=False, stop=stop.reading if stop else None))
    if i and i.rebuilt:
        log(con, f"ingest: previews made again for {i.rebuilt} photos back in the photo folders")
    if i and i.renamed:
        log(con, f"ingest: {i.renamed} folders renamed or moved on the share keep what was set for them")
    if i is not None and (i.no_ffmpeg or video.available()):  # the copies service may say so too
        note_problem(con, "ffmpeg", video.MISSING if i.no_ffmpeg else None)
    if i and i.pending:
        log(con, f"ingest: {i.new_images} new images, {i.duplicates} duplicates, {i.decode_errors} undecodable, "
                 f"{cfg.ingest_threads} at a time"
            + (f"; {i.kept} saved again by another program, their names and dates kept" if i.kept else "")
            + (f"; {i.pending - i.processed} left (stopped: {stop.reason})" if i.stopped and stop else ""))
        if i.replaced:  # what people gave the photos these files were is still with those, which have no file now
            log(con, f"ingest: {len(i.replaced)} files hold another picture than before, without the names, dates and "
                     "albums of the old one; put that back in the photo folders, and it has them again: "
                     f"{', '.join(i.replaced[:5])}" + (", ..." if len(i.replaced) > 5 else ""))
        if i.new_images or i.kept:
            stage("dedup", lambda: dedup.group(con))
            stage("uploads", lambda: accounts.claim_uploads(con))  # members' photos stay theirs if moved
        if i.stopped:  # start again straight away, with the new settings
            set_state(con, stage=None, stage_since=None)
            return PassResult(run_again=True)
    if n := stage("preview colors", lambda: recolor(con, cfg, stop=stop.reading if stop else None)):
        log(con, f"previews: made {n} again in their photos' own colors")
    # Only after a scan that could reach every watched folder, files deleted by hand in the Removed folders (which it
    # never walks) are forgotten, and then what was made from photos that are gone for good is deleted: once the new
    # files are read, as a folder renamed on the share is gone from its old path until its photos are found at the new
    if s and not s.away and i is not None:
        if n := stage("forget deleted", lambda: cleanup.forget_deleted(con, cfg)):
            log(con, f"Removed folders: {n} files that were deleted there by hand are forgotten")
        if n := stage("tidy previews", lambda: cleanup.drop_derivatives(con, cfg)):
            log(con, f"previews: deleted those of {n} photos whose files are gone")
    # long videos' chapters, and the frames they lack (chapters.py): before the faces stage, so that a tape read just
    # now has its faces found on those frames too
    if video.available() and chapters.count_pending(con):
        if (ch := stage("chapters", lambda: chapters.find(con, cfg, stop=_for_minutes(CHAPTER_MINUTES, stop)))) \
                and ch.done:
            log(con, f"chapters: {ch.chapters} chapters and {ch.frames} more frames in {ch.done} long videos "
                     f"in {ch.seconds / 60:.0f} min" + (f", {ch.failed} failed" if ch.failed else "")
                + (f", {ch.pending - ch.done - ch.failed} left" if ch.stopped else ""))

    # Ollama: descriptions and folder names, if they are on, Ollama answers and its model can do them
    online, problem, ai_now = None, None, False
    if cfg.describe_enabled:
        ollama = Ollama(cfg)
        online, problem, reads = stage("ollama", lambda: _look_at(cfg, ollama)) or (False, None, None)
        was_online = settings.get(con, "worker", {}).get("ollama")
        set_state(con, ollama=online, ollama_checked=clock.now(), reading="model" if reads else None)
        if not online and was_online is not False:
            log(con, f"Ollama at {cfg.ollama_url} is not answering; descriptions wait for a later pass")
        if online:
            # a model that is there and can see clears its own problem; "Describing failed" is cleared by a description
            if problem or not describe_failing(con):
                note_problem(con, "ollama", problem.message if problem else None)
            note_problem(con, "reading", reads.message if reads and reads is not problem else None)
        ai_now = online and settings.may_describe(cfg, datetime.now())
        if ai_now and (problem is None or problem.text_ok):
            # however long they take: photos are dated by them. But Check now and the end of the describing hours stop it
            if (parsed := stage("folders", lambda: parse_folders(
                    con, ollama, about=cfg.library_about,
                    stop=stop.at_least(math.inf) if stop else None))) and parsed[0]:
                log(con, f"folders: read {parsed[0]} new folder names")
            stage("folder dates", lambda: date_from_folders(con))
        if ai_now:  # what people asked for and their search: before the backlog, which can take the whole interval
            result.run_again = _asked_and_meaning(con, cfg, stage, stop)

    if cfg.faces_enabled:
        def find_faces():
            try:
                found = detect(con, cfg, show_progress=False, **({"stop": stop.reading} if stop else {}))
            except faces.Unavailable as e:  # shown on the Status page, rather than failing on every pass
                note_problem(con, "faces", str(e))
                return None
            note_problem(con, "faces", None)
            return found

        f = stage("faces", find_faces)
        if f and f.pending:
            log(con, f"faces: {f.faces} faces in {f.images} photos ({f.seconds / max(f.images, 1):.1f} s/photo)"
                + (f"; {f.unreadable} previews couldn't be opened and are made again" if f.unreadable else "")
                + (f"; {f.pending - f.images - f.unreadable} photos left (stopped: {stop.reason})"
                   if f.stopped else ""))
            if f.faces:
                recognized = stage("recognize", lambda: people.identify(con))
                groups = stage("group faces", lambda: people.cluster(con))
                log(con, f"people: recognized {recognized} faces, {groups[0] if groups else '?'} unnamed groups")
            if f.stopped:  # Check now, a saved setting, an upload: hours of faces may be left, so the next pass first
                set_state(con, stage=None, stage_since=None)
                return PassResult(run_again=True)
        # photos ticked on Cleanup → No faces found to be looked at again, more closely: ASKED_MINUTES a pass at most
        if (again := stage("look again", lambda: faces.look_again_waiting(con, cfg, stop=_for_minutes(
                ASKED_MINUTES, stop)))) and again[0]:
            recognized = stage("recognize", lambda: people.identify(con, again[1])) if again[1] else 0
            log(con, f"faces: looked again at {again[0]} photo{'' if again[0] == 1 else 's'}, found {len(again[1])} "
                     f"more faces, recognized {recognized or 0}")
        # every photo looked at closely once, and again every few months (Settings → Faces): ROUND_MINUTES a pass
        if (every := stage("look closely at every photo", lambda: faces.look_again_all(
                con, cfg, cfg.faces_again_every, stop=_for_minutes(ROUND_MINUTES, stop)))) and every[0]:
            recognized = stage("recognize", lambda: people.identify(con, every[1])) if every[1] else 0
            if every[1]:
                stage("group faces", lambda: people.cluster(con))
            left = faces.round_progress(con)["left"]
            log(con, f"faces: looked closely at {every[0]} photo{'' if every[0] == 1 else 's'}, found {len(every[1])} "
                     f"more faces, recognized {recognized or 0}" + (f"; {left} photos to go" if left else "; every "
                                                                     "photo looked at closely"))
        # a video's faces that plainly are someone named on its other frames (people.IN_VIDEO_SIMILARITY)
        if n := stage("faces in videos", lambda: people.name_in_videos(con)):
            log(con, f"people: named {n} faces in videos after the same person on other frames")
        # how sure each recognized face is, after the faces named by hand changed (People → Name faces shows it)
        stage("how sure", lambda: people.measure_recognized(con))
        # and who the faces beside people named most likely are, ready for whoever opens Name faces or Confirm faces
        stage("who they may be", lambda: people.keep_beside(con))
    # names, tags and dates other apps left in the photos (imports.py), once their faces are found; then the XMP
    # sidecars of what changed (sidecars.py), each a few minutes a pass at most
    if (m := stage("other apps' names", lambda: imports.run(con, cfg, stop=stop.reading if stop else None))) \
            and (m.found or m.named):
        log(con, f"other apps: read {m.read} photos, {m.found} had names, tags or dates; named {m.named} faces "
                 f"and people in photos" + (f"; {m.left} left to read" if m.left else ""))
    if (x := stage("XMP sidecars", lambda: sidecars.run(con, cfg, stop=stop.reading if stop else None))) \
            and (x.written or x.removed or x.failed):
        log(con, f"sidecars: wrote {x.written}, took away {x.removed}"
            + (f", {x.failed} couldn't be written (tried again later)" if x.failed else "")
            + (f"; {x.left} photos left" if x.left else ""))
    if x and x.read_only and not IN_DOCKER:  # in Docker the copies service writes them (the worker only reads photos)
        note_problem(con, "sidecars", sidecars.READ_ONLY)
    elif x and x.written:
        note_problem(con, "sidecars", None)
    if cfg.places_lookup and (n := stage("places", lambda: places.find_new(con, cfg,
                                                                           stop=stop.reading if stop else None))):
        log(con, f"places: found {n} more place names on the map")
    if n := stage("sharpness", lambda: quality.measure(con, cfg, show_progress=False,
                                                             stop=stop.reading if stop else None)):
        log(con, f"sharpness: measured {n} photos")
    # every file read whole once, for damage a disk did (Cleanup → Damaged files): CHECK_MINUTES a pass at most
    if (c := stage("check files", lambda: check.check(con, cfg, stop=_for_minutes(CHECK_MINUTES, stop),
                                                     threads=cfg.ingest_threads))) and c[0]:
        log(con, f"check files: read {c[0]} files whole" + (f"; {c[1]} damaged (Cleanup → Damaged files)" if c[1]
                                                            else ", none damaged"))
    if n := stage("search index", lambda: search.index_new(con)):
        log(con, f"search: indexed {n} new photos")
    # New for you (outbox.py): the new photos whose faces were just looked for, and admins' alerts
    if n := stage("news", lambda: outbox.after_pass(con, cfg)):
        log(con, f"news: {n} new on New for you")

    # before describing, as what is said in a video goes with its frames; for ASKED_MINUTES or half the interval, so
    # that a day of videos to hear doesn't hold up every photo's description
    unheard = False  # videos wait to be heard: they are described on a later pass, with their words
    if speech.none_left(con):  # the last one it failed on is settled: nothing would say that it works
        forget_problem(con, "whisper")
    if (cfg.transcribe_enabled and settings.may_describe(cfg, datetime.now()) and video.available()
            and speech.Whisper(cfg).reachable() and speech.count_pending(con)):
        share = _for_minutes(max(ASKED_MINUTES, stop.budget / 60 / 2), stop, describing=True) if stop else None
        if (t := stage("transcribe", lambda: speech.transcribe(con, cfg, stop=share))) and t.pending:
            log(con, f"transcribe: {t.done - t.stories} videos and recordings, {t.stories} stories "
                     f"({t.audio_seconds / 60:.0f} min of sound) in "
                     f"{t.seconds / 60:.0f} min, {t.failed} failed, {t.pending - t.done - t.failed} left"
                + (" (Whisper stopped answering)" if t.gave_up else "")
                + (f" (stopped: {stop.told})" if t.stopped and stop and stop.told else ""))
            unheard = t.stopped and t.done + t.failed < t.pending
            result.run_again = result.run_again or unheard
            if t.done or t.last_error:  # it works again, or every video failed
                note_problem(con, "whisper", None if t.done else f"Transcribing failed: {t.last_error}")
        if stop is not None and stop.told:  # the next pass starts at once
            set_state(con, stage=None, stage_since=None)
            return result

    # the AI's second opinion on the photos their faces say are turned: a few dozen, each asked about once
    if ai_now and problem is None and cfg.faces_enabled and cfg.turn_suggest != "off":
        if n := stage("turned photos", lambda: orientation.check_with_ai(
                con, cfg, ollama, cfg.turn_suggest, _for_minutes(ASKED_MINUTES, stop, describing=True))):
            log(con, f"turned photos: the AI looked at {n} that their faces say are turned")
    # the dates written on scanned documents (Cleanup → Suggested dates): each read once, for ASKED_MINUTES at most
    if ai_now and problem is None and cfg.describe_enabled:
        if n := stage("document dates", lambda: scan_dates.read_waiting(
                con, cfg, ollama, stop=_for_minutes(ASKED_MINUTES, stop, describing=True))):
            log(con, f"document dates: the AI read the dates on {n} scanned document{'' if n == 1 else 's'}")
    # the backs of prints scanned front and back (photo_backs.py): paired with their fronts and looked at without the
    # AI, then read by it (with the model that reads papers), ASKED_MINUTES a pass at most; the dates they gave their
    # fronts then go into the fronts' files (in Docker the copies service writes them: the worker only reads photos)
    if cfg.photo_backs:
        if n := stage("backs of prints", lambda: photo_backs.look_waiting(con, cfg, stop=_for_minutes(ASKED_MINUTES,
                                                                                                         stop))):
            log(con, f"backs of prints: looked at {n} back{'' if n == 1 else 's'} for writing")
        if ai_now and cfg.describe_enabled:
            if n := stage("read backs", lambda: photo_backs.read_waiting(
                    con, cfg, paper_reading.client_for(cfg), stop=_for_minutes(ASKED_MINUTES, stop, describing=True))):
                log(con, f"backs of prints: the AI read {n} back{'' if n == 1 else 's'}")
        if not IN_DOCKER and (n := stage("back dates", lambda: photo_backs.write_waiting(
                con, cfg, stop=_for_minutes(ASKED_MINUTES, stop)))):
            log(con, f"backs of prints: wrote the date into {n} photo{'' if n == 1 else 's'}")
    # a careful count of the people in photos whose faces don't add up to their description's, with how sure the AI
    # is of it, for Cleanup's lists of faces missed (headcount.py): each asked once, ASKED_MINUTES a pass at most
    if ai_now and problem is None and cfg.describe_enabled and cfg.faces_enabled:
        if n := stage("count people", lambda: headcount.count_waiting(
                con, cfg, ollama, stop=_for_minutes(ASKED_MINUTES, stop, describing=True))):
            log(con, f"count people: the AI counted the people in {n} photo{'' if n == 1 else 's'}")
    # the words of historical papers, page by page, and which photos described as documents are papers
    if ai_now and cfg.describe_enabled:
        if (r := stage("read papers", lambda: paper_reading.read_waiting(
                con, cfg, stop=_for_minutes(PAPER_MINUTES, stop, describing=True)))) and any(r):
            log(con, f"read papers: {r[0]} page{'' if r[0] == 1 else 's'} read, {r[1]} photo"
                     f"{'' if r[1] == 1 else 's'} looked at for papers")
    # each paper's card once its pages are read: what it is, when written, whom it names (paper_cards.py)
    if ai_now and cfg.describe_enabled and problem is None:
        if n := stage("sum up papers", lambda: paper_cards.make_waiting(
                con, ollama, stop=_for_minutes(ASKED_MINUTES, stop, describing=True))):
            log(con, f"sum up papers: {n} document{'' if n == 1 else 's'} read for what they are")

    if not cfg.describe_enabled:
        pass
    elif not online:
        result.waiting_for = "ollama"
    elif problem is not None:
        result.waiting_for = "model"
    elif not ai_now:
        result.waiting_for = "schedule"
    elif d := stage("describe", lambda: describe(con, cfg, show_progress=False,
                                                 stop=stop.at_least(DESCRIBE_LEAST) if stop else None,
                                                 **({"heard": True} if unheard else {}))):
        if d.pending:
            minutes = d.seconds / 60
            log(con, f"describe: {d.done} photos in {minutes:.0f} min"
                + (f" ({d.seconds / d.done:.1f} s each)" if d.done else "") + f", {d.failed} failed, "
                + f"{d.pending - d.done - d.failed} left"
                + (" (Ollama stopped answering)" if d.gave_up else "")
                + (f" (stopped: {stop.reason})" if d.stopped and stop and stop.reason else ""))
        result.run_again = result.run_again or d.stopped and d.done + d.failed < d.pending
        if not d.done and d.last_error:  # every photo failed: an error Ollama answers each one with
            note_problem(con, "ollama", FAILING + d.last_error)
        elif d.done or not d.pending and describe_failing(con):
            note_problem(con, "ollama", None)
        if d.gave_up and not ollama.reachable():
            result.waiting_for = "ollama"
    set_state(con, stage=None, stage_since=None)
    return result


def _look_at(cfg: Config, ollama: Ollama) -> tuple[bool, ModelProblem | None, ModelProblem | None]:
    """Whether Ollama answers, what keeps its model from describing photos, and what keeps the model for reading
    documents from reading them: the same, unless that is another model."""
    if not ollama.reachable():
        return False, None, None
    problem = ollama.model_problem()
    other = cfg.ollama_read_model and cfg.ollama_read_model != cfg.ollama_model
    return True, problem, paper_reading.client_for(cfg).model_problem() if other else problem


def _asked_and_meaning(con: sqlite3.Connection, cfg: Config, stage, stop: Stopper | None) -> bool:
    """Photos someone asked to have described again (describe.describe_requests), then the descriptions and
    captions search by meaning hasn't read yet (embeddings.embed_new): both while Ollama answers, in the describing
    hours, each for ASKED_MINUTES at most. True when either stopped with some left (the next pass starts at once)."""
    from lineagebox import describe as describing, embeddings  # noqa: I001 (describe() is imported above)

    left = False
    if describing.count_requests(con):
        if (r := stage("describe again", lambda: describing.describe_requests(
                con, cfg, stop=_for_minutes(ASKED_MINUTES, stop, describing=True)))) and r.pending:
            log(con, f"describe again: {r.done} photos as asked, {r.failed} failed"
                + (f"; {r.dropped} asked of a model that can't ({r.last_error})" if r.dropped else "")
                + (f", {r.pending - r.done - r.failed - r.dropped} left" if r.done + r.failed + r.dropped < r.pending
                   else ""))
            left = r.stopped and r.done + r.failed + r.dropped < r.pending
    if not cfg.ollama_embed_model:
        return left
    e = stage("meaning", lambda: embeddings.embed_new(con, cfg, stop=_for_minutes(ASKED_MINUTES, stop,
                                                                                  describing=True)))
    if e is None:
        return left
    left = left or e.stopped
    if e.done:
        log(con, f"search by meaning: read {e.done} descriptions" + (f", {e.failed} failed" if e.failed else ""))
    if e.missing:
        note_problem(con, "meaning", f"Ollama has no model named {cfg.ollama_embed_model}: download it with the "
                                     f"button in Settings → AI. Until then search finds words only.")
    elif e.done:
        note_problem(con, "meaning", None)
    return left


def run_forever(con: sqlite3.Connection, base: Config) -> None:
    cfg = settings.current(con, base)
    log(con, f"worker started: watching {', '.join(cfg.folders) or 'no folders yet (pick one on the Settings page)'}; "
             f"Ollama {cfg.ollama_url}; "
             f"looking for new photos every {cfg.worker_interval_minutes} min")
    next_pass, last_start, waiting_for, ollama_tried = 0.0, "", None, 0.0
    while True:
        try:
            cfg = settings.current(con, base)
            reason = None
            if time.monotonic() >= next_pass:
                reason = "scheduled"
            elif (settings.get(con, "run_requested") or "") > last_start:
                reason = "Check now"
            elif (settings.get(con, slideshow.WAKE) or "") > last_start:
                reason = "a slideshow video was asked for"
            elif (settings.get(con, "saved_at") or "") > last_start:
                reason = "settings changed"
            elif waiting_for == "schedule" and settings.may_describe(cfg, datetime.now()):
                reason = "describing hours started"
            elif waiting_for == "ollama" and time.monotonic() - ollama_tried >= OLLAMA_RETRY:
                ollama_tried = time.monotonic()
                online = Ollama(cfg).reachable()
                set_state(con, ollama=online, ollama_checked=clock.now())
                if online:
                    reason = "Ollama is answering again"
            elif waiting_for == "model" and time.monotonic() - ollama_tried >= OLLAMA_RETRY:
                ollama_tried = time.monotonic()  # the model may have been downloaded, outside LineageBox too
                if Ollama(cfg).reachable() and Ollama(cfg).model_problem() is None:
                    reason = "Ollama's model is ready"
            if reason:
                last_start = clock.now()
                set_state(con, pass_started=last_start, pass_reason=reason, next_pass=None)
                if reason != "scheduled":
                    log(con, f"pass started: {reason}")
                budget = cfg.worker_interval_minutes * 60
                started = time.monotonic()
                _note_progress(con, cfg)
                result = run_once(con, cfg, Stopper(con, base, budget))
                _note_progress(con, cfg)
                next_pass = time.monotonic() if result.run_again else started + budget
                waiting_for, ollama_tried = result.waiting_for, time.monotonic()
                wait = max(0.0, next_pass - time.monotonic())
                set_state(con, pass_finished=clock.now(), waiting_for=waiting_for,
                          next_pass=(datetime.now() + timedelta(seconds=wait)).isoformat(timespec="seconds"))
                continue
            try:
                set_state(con)  # heartbeat, so the Status page can tell the worker is alive
            except sqlite3.OperationalError:
                pass
            time.sleep(TICK)
        except Exception:  # a catalog busy for long or full, a service's odd answer: carry on
            con.rollback()
            print(traceback.format_exc(), flush=True)
            log(con, f"worker: {traceback.format_exc().strip().splitlines()[-1]}; trying again in 5 min")
            next_pass = max(next_pass, time.monotonic() + 300)
            time.sleep(TICK)


def _note_progress(con: sqlite3.Connection, cfg: Config) -> None:
    """What is left of each kind of work, as a pass starts and ends: the Status page's time left goes by how fast it
    falls (progress.pace). A catalog busy just now leaves this one out."""
    try:
        progress.record(con, cfg)
    except sqlite3.OperationalError:
        con.rollback()
