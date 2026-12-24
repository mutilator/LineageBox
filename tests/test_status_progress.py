"""Status → Work in progress: each kind of work with a bar of how far it is, and the time left at the pace the
worker's notes show (progress.counts, record, pace)."""
import time
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from lineagebox import describe, progress, settings, worker
from lineagebox.ingest import ingest
from lineagebox.scan import scan
from lineagebox.web import app as webapp
from tests.conftest import LAN

NOW = datetime(2026, 11, 11, 20, 0, 0)


def note(hours_ago: float, **left) -> dict:
    return {"at": (NOW - timedelta(hours=hours_ago)).isoformat(timespec="seconds"), "left": left}


def test_the_pace_of_each_kind_of_work():
    notes = [note(30, closely=900), note(10, closely=600), note(4, closely=400), note(0.1, closely=310)]
    # from the earliest note of the last day: 300 fewer in 10 hours, the hours between passes too
    assert progress.pace(notes, "closely", 300, NOW) == ("going", 30.0)
    assert progress.pace(notes[:2], "closely", 600, NOW) == ("still", None)  # no fewer than then: waiting its turn
    assert progress.pace([note(0.2, closely=10)], "closely", 5, NOW) == ("early", None)  # too soon to tell
    assert progress.pace(notes, "faces", 5, NOW) == ("early", None)  # nothing noted of it


def test_the_pace_after_an_import():
    """Measured from when the most was left, not from before the photos came, when nothing was."""
    notes = [note(9, faces=0), note(4, faces=0), note(3.9, faces=5000), note(3, faces=4000), note(1, faces=2000)]
    assert progress.pace(notes, "faces", 1100, NOW) == ("going", 1000.0)
    assert progress.pace([note(20, faces=5000), *notes], "faces", 1100, NOW) == ("going", 1000.0)  # the latest peak
    # just added: the notes say nothing of them yet, and it isn't stuck
    assert progress.pace(notes[:2], "faces", 5000, NOW) == ("early", None)
    assert progress.pace([*notes[:2], note(0.1, faces=5000)], "faces", 5000, NOW) == ("early", None)
    assert progress.pace(notes[:3], "faces", 5000, NOW) == ("still", None)  # none of them done in four hours
    # as many as this morning, but some were done and others came: that isn't standing still
    again = [note(6, faces=5000), note(3, faces=1000), note(0.1, faces=5000)]
    assert progress.pace(again, "faces", 5000, NOW) == progress.pace(again[:2], "faces", 5000, NOW) == ("early", None)
    assert progress.pace([*again[:2], note(1, faces=5000)], "faces", 5000, NOW) == ("still", None)


def test_a_worker_that_died_at_work_isnt_shown_as_busy(con, cfg):
    """Its heartbeat comes from a thread of its own, so that a long stage without a word isn't taken for a dead one."""
    ago = lambda **t: (datetime.now() - timedelta(**t)).isoformat(timespec="seconds")
    web = TestClient(webapp.create_app(cfg), client=LAN)
    settings.put(con, "worker", {"stage": "faces", "stage_since": ago(hours=2), "heartbeat": ago(hours=2)})
    page = web.get("/status/live").text
    assert "Not responding" in page and "docker compose logs worker" in page
    with worker.beating(cfg):
        for _ in range(500):
            if settings.get(con, "worker_beat"):
                break
            time.sleep(0.01)
        page = web.get("/status/live").text
        assert "Not responding" not in page and "Finding faces" in page
    settings.put(con, "worker_beat", ago(minutes=5))
    assert not progress.snapshot(con, cfg)["silent"]  # a long write may have held it up
    settings.put(con, "worker", {"stage": None, "heartbeat": ago(minutes=5)})
    assert progress.snapshot(con, cfg)["silent"]  # an idle one checks in every 15 seconds


def test_the_worker_notes_what_is_left(con, cfg):
    settings.put(con, progress.HISTORY_KEY, [note(60, faces=1), note(30, faces=2)])
    progress.record(con, cfg, now=NOW)
    notes = settings.get(con, progress.HISTORY_KEY)
    assert [n["at"] for n in notes] == [note(30)["at"], NOW.isoformat(timespec="seconds")]  # two days kept
    assert {"files", "faces", "closely", "describe", "check"} <= set(notes[-1]["left"])


def test_the_status_page_shows_bars_and_time_left(con, cfg):
    scan(con, cfg)
    ingest(con, cfg)
    waiting = {w["key"]: w for w in progress.counts(con, cfg)["waiting"]}
    photos = waiting["sharpness"]["left"]
    assert photos and waiting["sharpness"]["total"] == photos and waiting["files"]["left"] == 0
    now = datetime.now()
    settings.put(con, progress.HISTORY_KEY, [{"at": (now - timedelta(hours=2)).isoformat(timespec="seconds"),
                                              "left": {"sharpness": photos + 10, "faces": waiting["faces"]["left"]}}])
    page = TestClient(webapp.create_app(cfg), client=LAN).get("/status").text
    assert "<h2>Work in progress</h2>" in page
    row = lambda label: page[page.index(f'<span class="work-what">{label}</span>'):].split("</li>")[0]
    # read every file: a full bar, done
    files = row("New or changed files to read")
    assert 'aria-valuenow="100"' in files and "done" in files
    # sharpness: none measured yet, 10 an hour since the note two hours ago: under an hour for the rest
    sharp = row("Photos to measure for sharpness")
    assert f"0 of {photos}" in sharp and 'aria-valuenow="0"' in sharp and "under an hour left" in sharp
    # faces: no fewer than two hours ago
    assert "not moving lately" in row("Photos and videos to check for faces")
    # a queue of what was asked for has no bar, and with nothing in it, no row
    assert "Photos asked to be described again" not in page


def test_what_holds_up_the_ai_and_whisper(cfg):
    """The AI's work and Whisper's say what they wait for (progress.held), rather than "not moving lately"."""
    from dataclasses import replace

    from lineagebox.progress import held

    at = datetime(2026, 11, 12, 12, 0)  # a Thursday, at noon
    nights = replace(cfg, describe_schedule="hours", describe_from="22:00", describe_until="06:00",
                     describe_days=tuple(range(7)), transcribe_enabled=True, whisper_url="http://whisper.test")
    assert held("faces", nights, at, {}) is None  # not the AI's work
    assert held("describe", nights, at, {}) == {"why": "hours", "at": datetime(2026, 11, 12, 22, 0)}
    assert held("transcribe", nights, at, {})["why"] == "hours"  # Whisper keeps the same hours
    any_time = replace(nights, describe_schedule="always")
    assert held("describe", replace(any_time, describe_schedule="paused"), at, {}) == {"why": "paused"}
    assert held("meaning", replace(any_time, describe_enabled=False), at, {}) == {"why": "off"}
    assert held("transcribe", replace(any_time, whisper_url=""), at, {}) == {"why": "off"}
    assert held("describe", any_time, at, {"ollama": False}) == {"why": "ollama"}
    assert held("describe", any_time, at, {"ollama": True, "waiting_for": "model"}) == {"why": "model"}
    assert held("folders", any_time, at, {"ollama": True, "waiting_for": "model"}) is None  # reads words only
    assert held("transcribe", any_time, at, {}, whisper=False) == {"why": "whisper"}
    assert held("describe", any_time, at, {"ollama": True}) is None and held("transcribe", any_time, at, {}) is None


def test_only_what_is_described_counts_for_the_descriptions(con, cfg):
    """A paper's later pages are described by nobody, as they are shown through its first; nor is a recording."""
    def described() -> tuple[int, int]:
        row = next(r for r in progress.counts(con, cfg)["waiting"] if r["key"] == "describe")
        return row["left"], row["total"]

    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    first, second, third = [r["id"] for r in describe.pending(con, cfg.ollama_model)]
    assert described() == (3, 3)
    con.execute("UPDATE image SET page_of = ? WHERE id = ?", (first, second))
    assert described() == (2, 2)
    con.execute("UPDATE image SET media = 'audio' WHERE id = ?", (third,))
    assert described() == (1, 1)


def test_the_descriptions_are_a_row_like_the_others(con, cfg):
    """No panel of their own: their row says what they wait for; the schedule is said once, above the rows; the
    Worker panel says when the last description was made; Downloads shows only while something downloads."""
    scan(con, cfg)
    ingest(con, cfg)
    settings.save(con, cfg, {"describe_schedule": "paused"})
    con.execute("""INSERT INTO analysis(image_id, model, prompt_version, created_at, raw_json)
                   VALUES ((SELECT min(id) FROM image), 'm', 1, '2026-11-11T21:40:00', '{}')""")
    con.commit()
    page = TestClient(webapp.create_app(cfg), client=LAN).get("/status").text
    assert "<h2>AI descriptions</h2>" not in page and 'id="downloads"' not in page
    row = page[page.index('<span class="work-what">Photos and videos to describe (AI)</span>'):].split("</li>")[0]
    assert 'paused in <a href="/settings#schedule">Settings</a>' in row and "time left" not in row
    assert "The AI&#39;s work and transcripts are paused." in page or "The AI's work and transcripts are paused." in page
    assert "<dt>Last description</dt>" in page
