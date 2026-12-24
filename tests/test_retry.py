"""What a stage can't do for a reason that may pass waits to be tried again (retry.py), and nothing is recorded as
broken because a tool, a service or a share was away: ffmpeg missing, Whisper answering 500, OpenStreetMap refusing,
an AI answer that isn't JSON."""
import dataclasses
import http.server
import socket
import struct
import sys
import threading
import time
import zlib

import httpx
import pytest

from lineagebox import (chapters, check, copies, db, faces, folders, ingest, llm, media, places, progress, retry, settings,
                        speech, video, worker)
from lineagebox.scan import scan
from tests.test_video import make_video, needs_ffmpeg


def a_video(con, cfg) -> int:
    """One of the sample photos, made out to be a video that has sound and needs a 720p copy. One that can be read:
    the library's broken one can be cataloged first (on Linux the folder may list it first), and no copy is tried
    for it."""
    scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    image_id = con.execute("SELECT id FROM image WHERE error IS NULL ORDER BY id LIMIT 1").fetchone()[0]
    con.execute("UPDATE image SET media = 'video', codecs = 'h264/aac', playable = 'needed' WHERE id = ?", (image_id,))
    con.commit()
    return image_id


def test_each_failure_waits_longer(con, monkeypatch):
    monkeypatch.setattr(retry.time, "time", lambda: 1_000_000)
    hours = []
    for _ in range(6):
        retry.later(con, "describe", 5, "no answer")
        hours.append((con.execute("SELECT next_at FROM retry").fetchone()[0] - 1_000_000) // 3600)
    assert hours == [1, 6, 24, 7 * 24, 7 * 24, 7 * 24]


def test_a_busy_catalog_stops_no_stage(con, cfg):
    """Noting a failure while someone else is writing: the item comes up again on the next pass, and nothing raises."""
    worker_con = db.connect(cfg)
    worker_con.execute("PRAGMA busy_timeout = 50")
    con.execute("BEGIN IMMEDIATE")
    retry.later(worker_con, "describe", 5, "no answer")
    con.rollback()
    assert con.execute("SELECT count(*) FROM retry").fetchone()[0] == 0
    retry.later(worker_con, "describe", 5, "no answer")
    assert con.execute("SELECT count(*) FROM retry").fetchone()[0] == 1
    worker_con.close()


def test_videos_wait_while_ffmpeg_is_missing(con, cfg, library, monkeypatch):
    (library / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42 not really a video")
    monkeypatch.setattr(video, "available", lambda: False)
    scan(con, cfg)
    s = ingest.ingest(con, cfg, show_progress=False)
    assert s.no_ffmpeg == 1
    assert not con.execute("SELECT 1 FROM file WHERE path LIKE '%clip.mp4' AND image_id IS NOT NULL").fetchone()
    assert not con.execute("SELECT 1 FROM image WHERE media = 'video'").fetchone()  # not recorded as a bad video
    settings.save(con, cfg, {"describe_enabled": False, "transcribe_enabled": False, "faces_enabled": False})
    worker.run_once(con, settings.current(con, cfg))
    assert settings.problems(con)["ffmpeg"]["message"] == video.MISSING
    monkeypatch.setattr(video, "available", lambda: True)  # installed: the problem goes once a pass finds it
    monkeypatch.setattr(video, "probe", lambda path: (_ for _ in ()).throw(video.Error("not a video")))
    worker.run_once(con, settings.current(con, cfg))
    assert "ffmpeg" not in settings.problems(con)


def test_a_copy_that_fails_for_a_passing_reason_is_made_later(con, cfg, library, monkeypatch):
    clip = a_video(con, cfg)
    monkeypatch.setattr(copies.video, "make_copy", lambda *a: (_ for _ in ()).throw(OSError(112, "Host is down")))
    assert copies.make(con, cfg, failed=lambda m: None) == 0
    assert con.execute("SELECT playable FROM image WHERE id = ?", (clip,)).fetchone()[0] == "needed"  # not failed
    assert copies.count_pending(con) == 0 and retry.summary(con)[0]["stage"] == "copies"
    con.execute("UPDATE retry SET next_at = 0")
    con.commit()
    monkeypatch.setattr(copies.video, "make_copy", lambda *a: (_ for _ in ()).throw(video.Error("Invalid data")))
    copies.make(con, cfg, failed=lambda m: None)  # ffmpeg can't read it: that one is for good
    assert con.execute("SELECT playable FROM image WHERE id = ?", (clip,)).fetchone()[0] == "failed: Invalid data"


def videos_needing_copies(con, paths) -> list[int]:
    """Videos at these paths of the catalog, each to be copied, the last one first."""
    ids = []
    for n, path in enumerate(paths):
        folder = path.rpartition("/")[0]
        con.execute("INSERT OR IGNORE INTO folder(path, name) VALUES (?, ?)", (folder, folder))
        ids.append(con.execute("INSERT INTO image(sha256, format, media, playable) VALUES (?, 'mts', 'video', 'needed')",
                               (f"{n:064d}",)).lastrowid)
        con.execute("""INSERT INTO file(path, folder_id, image_id, size, mtime, last_seen)
                       VALUES (?, (SELECT id FROM folder WHERE path = ?), ?, 1, 1, '')""", (path, folder, ids[-1]))
    con.commit()
    return ids


def test_videos_where_lineagebox_may_not_write_hold_up_no_copies(con, cfg, library, monkeypatch):
    """A source mounted read-only, or a folder of another user's: its videos are left out, not failed, and not first in
    line on every round. Once it may write there, they get their copies."""
    ids = videos_needing_copies(con, ["lib/2016/ours.mts", *(f"nas/{n}.mts" for n in range(copies.BATCH + 5))])
    (library.parent / "nas").mkdir()
    real, may_write, tried = copies.os.access, [], []
    monkeypatch.setattr(copies.os, "access", lambda path, mode: real(path, mode) and (
        str(path).endswith("2016") or bool(may_write)))

    def make_copy(original, taken, threads, target):
        tried.append(original.name)
        if len(tried) == 2:  # allowed, as far as anyone can tell, and refused all the same
            raise video.Unavailable("Error opening output files: Permission denied")

    monkeypatch.setattr(video, "make_copy", make_copy)
    assert copies.make(con, cfg, limit=copies.BATCH) == 1 and tried == ["ours.mts"]
    assert not con.execute("SELECT 1 FROM retry").fetchone()
    assert set(con.execute("SELECT playable FROM image WHERE id = ?", (ids[1],)).fetchone()) == {"needed"}
    [row] = [w for w in progress.snapshot(con, cfg)["waiting"] if w["key"] == "copies"]
    assert (row["left"], row["held"]) == (copies.BATCH + 5, {"why": "read-only"})
    may_write.append(True)
    assert copies.make(con, cfg, failed=lambda m: None) == copies.BATCH + 4  # one refused doesn't end the round
    assert con.execute("SELECT count(*) FROM retry WHERE stage = 'copies'").fetchone()[0] == 1


def test_a_disk_that_is_away_or_full_keeps_only_its_own_videos_waiting(con, cfg, library, monkeypatch):
    cfg = dataclasses.replace(cfg, folders=("lib", "nas", "usb"))
    videos_needing_copies(con, ["lib/2016/ours.mts", "nas/1.mts", "nas/2.mts", "usb/1.mts", "usb/2.mts"])
    (library.parent / "usb").mkdir()
    (library.parent / "usb" / "1.mts").write_bytes(b"x")
    tried = []

    def make_copy(original, taken, threads, target):
        tried.append(original.relative_to(cfg.share_root).as_posix())
        if original.parent.name == "nas":
            original.stat()  # its share is away
        if original.parent.name == "usb":
            raise video.Unavailable("Error writing trailer: No space left on device")

    monkeypatch.setattr(video, "make_copy", make_copy)
    assert copies.make(con, cfg, failed=lambda m: None) == 1
    assert tried == ["usb/2.mts", "nas/2.mts", "lib/2016/ours.mts"]
    assert con.execute("SELECT count(*) FROM retry").fetchone()[0] == 2


def test_a_share_that_is_away_with_more_videos_than_a_round_holds_up_no_others(con, cfg, library, monkeypatch):
    cfg = dataclasses.replace(cfg, folders=("lib", "nas"))
    videos_needing_copies(con, ["lib/2016/ours.mts", *(f"nas/{n}.mts" for n in range(copies.BATCH + 5))])
    monkeypatch.setattr(video, "make_copy", lambda original, *a: original.parent.name == "nas" and original.stat())
    assert copies.make(con, cfg, limit=copies.BATCH, failed=lambda m: None) == 1
    assert con.execute("SELECT count(*) FROM retry").fetchone()[0] == 1


def test_a_folder_that_turns_copies_away_is_asked_once(con, cfg, library, monkeypatch):
    """A share signed in to for reading only looks like any other until something is written: one video finds out, and
    all of its folder are tried again later, without a line in the log for each."""
    ids = videos_needing_copies(con, ["lib/2016/ours.mts", *(f"lib/2012/{n}.mts" for n in range(copies.BATCH + 5))])
    for n in range(copies.BATCH + 5):
        (library / "2012" / f"{n}.mts").write_bytes(b"x")
    tried, said = [], []

    def make_copy(original, *args):
        tried.append(original.name)
        if original.parent.name == "2012":
            raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(video, "make_copy", make_copy)
    assert copies.make(con, cfg, limit=copies.BATCH, failed=said.append) == 1
    assert len(tried) == 2 and len(said) == 1 and copies.count_pending(con) == 0
    assert con.execute("SELECT count(*) FROM retry WHERE stage = 'copies'").fetchone()[0] == len(ids) - 1


def test_a_video_whisper_fails_on_waits(con, cfg, library, monkeypatch):
    clip = a_video(con, cfg)
    monkeypatch.setattr(speech.video, "audio_wav", lambda *a: b"RIFF" + b"\x00" * 40)

    def fails(self, wav):
        request = httpx.Request("POST", "http://whisper:9300/transcribe")
        raise httpx.HTTPStatusError("500", request=request, response=httpx.Response(500, text="boom", request=request))

    monkeypatch.setattr(speech.Whisper, "transcribe", fails)
    s = speech.transcribe(con, cfg)
    assert s.failed == 1 and "500" in s.last_error
    assert not con.execute("SELECT 1 FROM transcript WHERE image_id = ?", (clip,)).fetchone()  # nothing for good
    assert speech.count_pending(con) == 0  # not first on the next pass
    con.execute("UPDATE retry SET next_at = 0")
    con.commit()
    monkeypatch.setattr(speech.Whisper, "transcribe", lambda self, wav: {"model": "m", "segments": [], "duration": 1})
    assert speech.transcribe(con, cfg).done == 1 and not con.execute("SELECT 1 FROM retry").fetchone()


def test_a_tape_whisper_takes_too_long_over_goes_behind_the_others(con, cfg, library, monkeypatch):
    """No answer in all that time: the tape is left for later, not sent first (and in vain) on every pass. A Whisper
    that isn't there at all holds nothing against any of them."""
    tape = a_video(con, cfg)
    clip = con.execute("SELECT id FROM image WHERE error IS NULL AND media = 'photo'").fetchone()[0]
    con.execute("UPDATE image SET media = 'video', codecs = 'h264/aac' WHERE id = ?", (clip,))
    con.commit()
    monkeypatch.setattr(speech.video, "audio_wav", lambda *a: b"RIFF" + bytes(40))
    failing = httpx.ConnectError("no route")
    monkeypatch.setattr(speech.Whisper, "transcribe", lambda self, wav: (_ for _ in ()).throw(failing))
    assert speech.transcribe(con, cfg).failed == 2 and speech.count_pending(con) == 2
    failing = httpx.ReadTimeout("timed out")
    assert speech.transcribe(con, cfg, limit=1).failed == 1 and speech.count_pending(con) == 1
    assert con.execute("SELECT stage, item_id FROM retry").fetchall()[0]["item_id"] == max(tape, clip)


def test_whisper_gets_longer_for_a_longer_tape(cfg, monkeypatch):
    asked = []

    def answer(request):
        asked.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, json={"model": "m", "segments": []})

    whisper = speech.Whisper(cfg)
    whisper.http = httpx.Client(transport=httpx.MockTransport(answer), base_url="http://whisper.test")
    monkeypatch.setattr(speech, "PATIENCE", 10)
    for seconds in (1, 5):
        whisper.transcribe(bytes(32000 * seconds))
    assert asked == [10, speech.PATIENCE_TIMES * 5]


def test_a_worker_told_to_end_doesnt_wait_for_whisper(con, cfg, library, monkeypatch):
    """A tape takes Whisper hours: a restart ends the worker at once (cli's SystemExit), and the tape is heard again."""
    a_video(con, cfg)
    monkeypatch.setattr(speech.video, "audio_wav", lambda *a: b"RIFF" + bytes(40))
    monkeypatch.setattr(speech, "BEAT", 0.05)
    done = threading.Event()
    monkeypatch.setattr(speech.Whisper, "transcribe", lambda self, wav: done.wait(20) and {"model": "m"})
    beats = []

    def stop():
        beats.append(1)
        if len(beats) > 3:
            raise SystemExit(0)
        return False

    began = time.monotonic()
    try:
        with pytest.raises(SystemExit):
            speech.transcribe(con, cfg, stop=stop)
        assert time.monotonic() - began < 10
    finally:
        done.set()
    assert speech.count_pending(con) == 1


def test_whispers_machine_going_to_sleep_over_a_tape_is_noticed(cfg, monkeypatch):
    """Its connection is one the system asks after while nothing comes: no answer to that, and it is given up long before
    the hours a tape may take are over."""
    class Service(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"model": "m", "segments": []}')

        def log_message(self, *args):
            pass

    asked, real = [], socket.socket.setsockopt
    monkeypatch.setattr(socket.socket, "setsockopt", lambda self, *option: asked.append(option) or real(self, *option),
                        raising=False)
    with http.server.HTTPServer(("127.0.0.1", 0), Service) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        whisper = speech.Whisper(dataclasses.replace(cfg, whisper_url=f"http://127.0.0.1:{server.server_port}"))
        assert whisper.transcribe(bytes(64000)) == {"model": "m", "segments": []}
        whisper.http.close()
        server.shutdown()
    assert (socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1) in asked and set(speech._STILL_THERE) <= set(asked)


def test_an_address_where_something_else_answers_marks_no_video_silent(con, cfg, library, monkeypatch):
    """Only what the service says of a sound itself (not a WAV file, too long) settles that video."""
    clip = a_video(con, cfg)
    monkeypatch.setattr(speech.video, "audio_wav", lambda *a: b"RIFF" + bytes(40))

    def answers(code):
        request = httpx.Request("POST", "http://whisper.test/transcribe")
        monkeypatch.setattr(speech.Whisper, "transcribe", lambda self, wav: (_ for _ in ()).throw(
            httpx.HTTPStatusError(str(code), request=request, response=httpx.Response(code, request=request))))

    answers(404)
    assert speech.transcribe(con, cfg).failed == 1 and not con.execute("SELECT 1 FROM transcript").fetchone()
    assert [tuple(r) for r in con.execute("SELECT stage, item_id FROM retry")] == [("transcribe", clip)]
    con.execute("UPDATE retry SET next_at = 0")
    con.commit()
    answers(413)
    assert speech.transcribe(con, cfg).failed == 1 and speech.count_pending(con) == 0


def test_an_answer_that_is_no_transcript_is_none(cfg):
    whisper = speech.Whisper(cfg)
    for said in ({"error": "no such page"}, [], "Welcome"):
        whisper.http = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=said)),
                                    base_url="http://whisper.test")
        with pytest.raises(ValueError, match="not a transcript"):
            whisper.transcribe(bytes(64))


def test_one_odd_video_keeps_no_other_from_being_heard(con, cfg, library, monkeypatch):
    a_video(con, cfg)
    con.execute("UPDATE image SET media = 'video', codecs = 'h264/aac' WHERE error IS NULL")
    con.commit()
    read = []

    def audio_wav(path, folder):
        read.append(path)
        if len(read) == 1:
            raise KeyError("something in it nobody thought of")
        return b"RIFF" + bytes(40)

    monkeypatch.setattr(speech.video, "audio_wav", audio_wav)
    monkeypatch.setattr(speech.Whisper, "transcribe", lambda self, wav: {"model": "m", "segments": []})
    s = speech.transcribe(con, cfg)
    assert (s.done, s.failed) == (2, 1) and "KeyError" in retry.summary(con)[0]["error"]


def test_a_full_data_disk_ends_the_transcribing_for_now(con, cfg, library, monkeypatch):
    """Where the sound is kept while Whisper hears it: a few tapes too long for it go behind the others, but a whole
    library isn't taken out in vain."""
    a_video(con, cfg)
    con.execute("UPDATE image SET media = 'video', codecs = 'h264/aac' WHERE error IS NULL")
    con.commit()
    waiting, asked = speech.count_pending(con), []

    def no_room(path, folder):
        asked.append(path)
        raise video.Unavailable("Error writing trailer: No space left on device")

    monkeypatch.setattr(speech.video, "audio_wav", no_room)
    monkeypatch.setattr(speech, "GIVE_UP_AFTER", 1)
    s = speech.transcribe(con, cfg)
    assert waiting == 3 and s.failed == 1 and len(asked) <= 2 and not s.gave_up
    assert "No space" in s.last_error and speech.count_pending(con) == waiting - s.failed


@needs_ffmpeg
def test_videos_on_a_share_that_drops_out_are_heard_later(con, cfg, library, monkeypatch):
    """The share goes away while the first video is with Whisper: the others are not taken for videos without speech, nor
    for tapes without chapters, and one failure is enough to know that the rest of the share can't be read either."""
    for n, seconds in enumerate((2, 3, 4, 5)):
        make_video(library / "tapes" / f"clip{n}.mp4", seconds)
    scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    con.execute("UPDATE image SET duration = 3000 WHERE media = 'video'")  # long tapes, so chapters are wanted too
    con.commit()
    monkeypatch.setattr(speech.Whisper, "transcribe", lambda self, wav: {"model": "m", "segments": [], "duration": 1})
    away = library.with_name("away")

    def share_drops():  # asked once the first video's sound is out, before the next one's
        if library.exists():
            library.rename(away)
        return False

    s = speech.transcribe(con, cfg, stop=share_drops)
    c = chapters.find(con, cfg)
    assert (s.done, s.failed, c.done, c.failed) == (1, 1, 0, 1)
    assert dict(con.execute("SELECT stage, count(*) FROM retry GROUP BY stage")) == {"transcribe": 1, "chapters": 1}
    away.rename(library)  # back a minute later
    con.execute("UPDATE retry SET next_at = 0")
    con.commit()
    assert speech.count_pending(con) == 3 and chapters.count_pending(con) == 4
    assert speech.transcribe(con, cfg).done == 3


@needs_ffmpeg
def test_a_video_that_cant_be_read_leaves_the_others_to_be_heard(con, cfg, library, monkeypatch):
    """One file gone from a share that is there (renamed since the scan) waits by itself."""
    for n, seconds in enumerate((2, 3)):
        make_video(library / "tapes" / f"clip{n}.mp4", seconds)
    scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    monkeypatch.setattr(speech.Whisper, "transcribe", lambda self, wav: {"model": "m", "segments": [], "duration": 1})
    (library / "tapes" / "clip1.mp4").rename(library / "tapes" / "Easter.mp4")
    s = speech.transcribe(con, cfg)
    assert (s.done, s.failed) == (1, 1) and con.execute("SELECT count(*) FROM transcript").fetchone()[0] == 1
    assert "No such file" in retry.summary(con)[0]["error"]


def test_a_disk_pulled_out_while_a_video_is_read_is_noticed(tmp_path, monkeypatch):
    """The start of the file, read a moment ago, is still in memory; the rest of it can't be read any more."""
    tape = tmp_path / "tape.avi"
    tape.write_bytes(bytes(1 << 20))
    assert video.readable(tape)
    real = open

    class PulledOut:
        def __init__(self, *args):
            self.file = real(*args)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.file.close()

        def seek(self, *args):
            return self.file.seek(*args)

        def read(self, n):
            if self.file.tell() >= 1 << 18:
                raise OSError(5, "Input/output error")
            return self.file.read(n)

    monkeypatch.setattr(video, "open", PulledOut, raising=False)
    assert not video.readable(tape)


@pytest.mark.parametrize("why", ["Input/output error", "Stale file handle", "Host is down"])
def test_a_video_read_only_in_part_is_no_result(tmp_path, why):
    """ffmpeg ends as if all went well when the disk or share stops answering half way: the part it read is not kept for
    the whole. A damaged file, answered the same way on a disk that works, gives what there is of it."""
    breaks_off = [sys.executable, "-c", "import sys; sys.stdout.write('part'); "
                  f"sys.exit(print('Error during demuxing: {why}', file=sys.stderr))"]
    tape = tmp_path / "tape.avi"
    with pytest.raises(video.Unavailable, match=why):
        video.read(tape, breaks_off)
    tape.write_bytes(b"RIFF")
    assert video.read(tape, breaks_off) == b"part"
    for full in ("Error writing trailer: No space left on device", "Could not write header: No space left on device\\n"
                 "Nothing was written into output file, because at least one of its streams received no packets."):
        with pytest.raises(video.Unavailable, match="No space left") as e:
            video.read(tape, [sys.executable, "-c", f"import sys; sys.exit('{full}')"])
        assert video.disk_full(e.value)
    its_own = "Too many packets buffered for output stream.\\nError muxing: No space left on device"  # in its memory
    with pytest.raises(video.Error) as e:
        video.read(tape, [sys.executable, "-c", f"import sys; sys.exit('{its_own}')"])
    assert not isinstance(e.value, video.Unavailable)
    damaged = [sys.executable, "-c", "import sys; sys.exit('Invalid data found when processing input')"]
    with pytest.raises(video.Error, match="Invalid data") as e:
        video.read(tape, damaged)
    assert not isinstance(e.value, video.Unavailable)


@needs_ffmpeg
def test_a_video_whose_share_drops_out_while_it_is_read_is_not_damaged(con, cfg, library, monkeypatch):
    """The file is read whole and then again by ffmpeg, frame by frame: gone in between, it is read again later."""
    path = make_video(library / "tapes" / "clip.mp4", 5)
    scan(con, cfg)
    real, asked = video.frame, []

    def frame(path_, at, *args):
        asked.append(at)
        if len(asked) == 2:
            path.rename(path.with_suffix(".away"))
        return real(path_, at, *args)

    monkeypatch.setattr(video, "frame", frame)
    ingest.ingest(con, cfg, show_progress=False)
    assert not con.execute("SELECT 1 FROM image WHERE media = 'video'").fetchone()
    assert [r[0] for r in con.execute("SELECT stage FROM retry")] == ["ingest"]


def test_folder_names_the_ai_cant_answer_wait(con, cfg, library):
    scan(con, cfg)

    class NotJson:
        asked = 0

        def chat_json(self, *args, **kwargs):
            NotJson.asked += 1
            raise ValueError("Expecting value: line 1 column 1")

    parsed, left = folders.parse_folders(con, NotJson())
    assert parsed == 0 and left > 0 and NotJson.asked == 2  # once more, less cautious, then later
    assert folders.parse_folders(con, NotJson()) == (0, 0) and NotJson.asked == 2


def test_an_odd_answer_about_folders_is_kept_as_far_as_it_makes_sense(con):
    """From an Ollama that doesn't hold the model to the types asked for: no folder of the batch is lost over it."""
    con.executemany("INSERT INTO folder(path, name) VALUES (?, ?)", [(f"lib/{n}", n) for n in ("Bay", "Cove", "Dune")])
    con.commit()

    class Odd:
        def chat_json(self, *args, **kwargs):
            return {"folders": [{"id": 1, "place": ["Bay", "Oregon"], "people": "Emma", "year": "1998", "month": 14},
                                "what?", {"id": 2, "kind": "place", "place": "Cove", "year": 1998}]}, None

    assert folders.parse_folders(con, Odd()) == (2, 1)
    assert [tuple(r) for r in con.execute("SELECT kind, place, people_hint, year, month FROM folder "
                                          "WHERE kind IS NOT NULL ORDER BY path")] == \
        [("misc", "Bay, Oregon", '["Emma"]', None, None), ("place", "Cove", "[]", 1998, None)]
    assert con.execute("SELECT count(*) FROM retry WHERE stage = 'folders'").fetchone()[0] == 1


def test_folder_answers_too_long_for_their_room_are_asked_in_halves(con):
    """A model that writes more per folder than allowed for, and a folder that sends it round in circles: the batch
    is asked again in halves, so the rest are read and only the folder it loops on waits."""
    for n in range(30):
        con.execute("INSERT INTO folder(path, name) VALUES (?, ?)", (f"lib/Trip{n:02d}", f"Trip{n:02d}"))
    con.execute("INSERT INTO retry(stage, item_id, attempts, error, failed_at, next_at) "
                "SELECT 'folders', id, 1, 'cut off', '2026-11-04T21:56:29', 0 FROM folder WHERE name = 'Trip03'")
    con.commit()

    class Wordy:
        asked = []

        def chat_json(self, system, user, schema, temperature=0.1, max_tokens=1024):
            paths = [line.split(": ", 1)[1] for line in user.splitlines()[1:]]
            Wordy.asked.append((len(paths), max_tokens, temperature, paths))
            if len(paths) > 8 or "lib/Trip17" in paths:  # 8 is all that fits; Trip17 makes it repeat itself
                raise llm.CutOff(f"the answer was cut off at {max_tokens} tokens")
            return {"folders": [{"id": n, "kind": "event", "event": p[4:]} for n, p in enumerate(paths, 1)]}, None

    assert folders.parse_folders(con, Wordy()) == (29, 1)
    assert Wordy.asked[0][:2] == (25, 100 + 25 * folders.TOKENS_PER_FOLDER)  # room for the whole batch
    assert [a[0] for a in Wordy.asked] == [25, 13, 7, 6, 12, 6, 3, 3, 2, 1, 1, 1, 1, 6, 5]
    alone = [a[1:3] for a in Wordy.asked if a[3] == ["lib/Trip17"]]
    assert alone == [(100 + folders.TOKENS_PER_FOLDER, 0.0), (100 + folders.TOKENS_PER_FOLDER, 0.7)]  # once more
    assert con.execute("SELECT event FROM folder WHERE name = 'Trip29'").fetchone()[0] == "Trip29"
    waiting = con.execute("SELECT f.name, r.error FROM retry r JOIN folder f ON f.id = r.item_id").fetchall()
    assert [tuple(w) for w in waiting] == [("Trip17", "the AI repeated itself until its answer was cut off")]


def test_an_answer_cut_off_is_told_from_one_that_isnt_json(cfg):
    def answer(content, done_reason):
        return lambda request: httpx.Response(200, json={"message": {"content": content}, "done_reason": done_reason})

    def ask(handler):
        o = llm.Ollama(cfg)
        o.http = httpx.Client(base_url="http://ollama.test", transport=httpx.MockTransport(handler))
        return o.chat_json("system", "Folder paths:\n1: lib/Zoo", {}, max_tokens=220)

    with pytest.raises(llm.CutOff, match="cut off at 220 tokens"):
        ask(answer('{"folders": [{"id": 1, "kind": "pla', "length"))
    with pytest.raises(ValueError) as e:
        ask(answer("not json", "stop"))
    assert not isinstance(e.value, llm.CutOff)
    assert ask(answer('{"folders": []}', "stop"))[0] == {"folders": []}


def test_openstreetmap_refusing_is_shown_and_waited_out(con, cfg, monkeypatch):
    con.execute("INSERT INTO person(name) VALUES ('Ann')")
    con.execute("INSERT INTO event(person_id, tag, place) VALUES (last_insert_rowid(), 'BIRT', 'Salem, Oregon')")
    con.commit()
    answers, asked = [httpx.Response(429, headers={"Retry-After": "120"})], []
    real = httpx.Client
    monkeypatch.setattr(places.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(
        lambda r: asked.append(r) or answers[0])))
    monkeypatch.setattr(places.time, "sleep", lambda s: None)
    assert places.find_new(con, cfg) == 0
    assert "refused the lookups (429)" in settings.problems(con)["places"]["message"]
    assert places.find_new(con, cfg) == 0 and len(asked) == 1  # not asked again while it said to wait
    settings.put(con, places.WAIT_KEY, 0)
    answers[0] = httpx.Response(200, json=[{"lat": "44.9", "lon": "-123.0", "display_name": "Salem"}])
    assert places.find_new(con, cfg) == 1 and "places" not in settings.problems(con)


def test_a_name_openstreetmap_fails_on_holds_up_no_other(con, cfg, monkeypatch):
    """A note in a family tree's place field, answered with an error each time: the names after it are still found, it
    is tried again later, and the Status page says which. So is one too long to be asked for at all. Three in a row are
    OpenStreetMap's own trouble."""
    con.execute("INSERT INTO person(name) VALUES ('Ann')")
    ann = con.execute("SELECT last_insert_rowid()").fetchone()[0]
    note, slow = "A note about the farm", "Between the two rivers"
    long = "A" + "\u5bb6" * 9000  # over the 64 KB an address may have, once written for one
    con.executemany("INSERT INTO event(person_id, tag, place) VALUES (?, 'RESI', ?)",
                    [(ann, p) for p in (note, long, slow, "Dayton, Ohio", "Salem, Oregon")])
    con.commit()
    down, asked = [], []

    def answer(r):
        asked.append(r.url.params["q"])
        if asked[-1] == note or down:
            return httpx.Response(414 if not down else 502)
        if asked[-1] == slow:
            raise httpx.ReadTimeout("too slow", request=r)
        return httpx.Response(200, json=[{"lat": "44.9", "lon": "-123.0", "display_name": asked[-1]}])
    real = httpx.Client
    monkeypatch.setattr(places.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(places.time, "sleep", lambda s: None)
    assert places.find_new(con, cfg) == 2 and "places" not in settings.problems(con)
    assert asked == [note, slow, "Dayton, Ohio", "Salem, Oregon"] and places.names_to_find(con) == [note, long, slow]
    [waiting] = retry.summary(con)
    assert waiting["count"] == 3 and waiting["stage"] == "places" and "for “" in waiting["error"]
    assert places.find_new(con, cfg) == 0 and len(asked) == 4  # not asked again on every pass
    con.execute("UPDATE retry SET next_at = 0")  # an hour later it answers the slow one
    slow = ""
    assert places.find_new(con, cfg) == 1 and places.names_to_find(con) == [note, long]
    assert [r[0] for r in con.execute("SELECT attempts FROM retry")] == [2, 2]
    assert con.execute("SELECT count(*) FROM retry WHERE error LIKE 'The name is too long%'").fetchone()[0] == 1
    # none of them answered: the rest wait for the next pass, and the Status page says why
    down.append(True)
    con.executemany("INSERT INTO event(person_id, tag, place) VALUES (?, 'RESI', ?)",
                    [(ann, f"{n}, Ohio") for n in ("Akron", "Canton", "Lima", "Toledo", "Xenia")])
    con.commit()
    asked.clear()
    assert places.find_new(con, cfg) == 0 and asked == ["Akron, Ohio", "Canton, Ohio", "Lima, Ohio"]
    assert "answered 502" in settings.problems(con)["places"]["message"]
    down.clear()
    assert places.find_new(con, cfg) == 2 and "places" not in settings.problems(con)


def test_a_small_png_that_says_it_is_huge_is_not_decoded():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 10_000, 10_000, 8, 0, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b""))
    with pytest.raises(ValueError, match="too large a PNG"):
        media.decode(png, ".png", 48)


def test_a_file_that_cant_be_read_is_damaged_only_if_it_fails_again(con, cfg, library, monkeypatch):
    scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    monkeypatch.setattr(check, "problem", lambda *a: (_ for _ in ()).throw(OSError(5, "Input/output error")))
    check.check(con, cfg)
    assert not con.execute("SELECT 1 FROM file WHERE damage IS NOT NULL").fetchone()  # the share may have dropped
    con.execute("UPDATE retry SET next_at = 0")
    con.commit()
    check.check(con, cfg)
    assert con.execute("SELECT damage FROM file WHERE damage IS NOT NULL").fetchone()[0] == \
        "can't be read (Input/output error)"


def test_without_the_face_libraries_nothing_is_downloaded(con, cfg, library, monkeypatch):
    monkeypatch.setattr(faces.importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(faces.httpx, "stream", lambda *a, **k: pytest.fail("downloaded the models"))
    scan(con, cfg)
    ingest.ingest(con, cfg, show_progress=False)
    settings.save(con, cfg, {"describe_enabled": False, "transcribe_enabled": False})
    worker.run_once(con, settings.current(con, cfg))
    assert settings.problems(con)["faces"]["message"] == faces.MISSING  # said once, on the Status page
    assert not con.execute("SELECT 1 FROM activity WHERE message LIKE 'faces failed%'").fetchone()
