import dataclasses
import os
import sqlite3
import subprocess
import sys
import types
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from lineagebox import catalog, db, describe, faces, settings, storage, worker
from lineagebox.faces import FaceStats
from lineagebox.ingest import ingest
from lineagebox.llm import Ollama
from lineagebox.scan import scan
from tests.conftest import rel, write_jpeg
from tests.test_recognition import FakeOllama


def test_windows_paths_become_slashes(cfg):
    cfg.data_dir.mkdir(parents=True)
    con = sqlite3.connect(cfg.db_path)
    con.row_factory = sqlite3.Row
    for path in sorted(db.MIGRATIONS_DIR.glob("00[12]_*.sql")):  # a catalog made on Windows, before the move
        con.executescript(path.read_text(encoding="utf-8"))
    con.execute("PRAGMA user_version = 2")
    folder = con.execute("INSERT INTO folder(path, name) VALUES ('2012\\Bob''s Petting Zoo', 'x')").lastrowid
    con.execute("INSERT INTO file(path, folder_id, size, mtime, last_seen) VALUES ('2012\\Bob''s Petting Zoo\\a.jpg', ?, 1, 1, '')",
                (folder,))
    con.commit()
    db.migrate(con, cfg)
    # and then relative to the share, below the library folder, which is the first watched folder
    assert con.execute("SELECT path FROM folder WHERE id = ?", (folder,)).fetchone()[0] == "lib/2012/Bob's Petting Zoo"
    assert con.execute("SELECT path FROM file").fetchone()[0] == "lib/2012/Bob's Petting Zoo/a.jpg"
    con.close()


def test_web_and_worker_can_migrate_at_once(cfg):
    """Both containers start together and both run the migrations; neither may fail."""
    import threading
    start, errors = threading.Barrier(4), []

    def connect():
        start.wait()
        try:
            db.connect(cfg).close()
        except Exception as e:
            errors.append(e)

    cfg.data_dir.mkdir(parents=True)
    threads = [threading.Thread(target=connect) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    con = db.connect(cfg)
    assert con.execute("PRAGMA user_version").fetchone()[0] == max(
        int(p.name.split("_")[0]) for p in [*db.MIGRATIONS_DIR.glob("*.sql"), *db.MIGRATIONS_DIR.glob("*.py")])
    con.close()


class OnlineOllama(FakeOllama):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.cfg = cfg

    def reachable(self):
        return True

    def chat_json(self, system, user, schema, images=(), temperature=0.1, max_tokens=1024):
        if not images:  # folder names
            return {"folders": []}, None
        return super().chat_json(system, user, schema, images, temperature)


def test_one_pass_catalogs_new_photos(con, cfg, library, monkeypatch, capsys):
    monkeypatch.setattr(worker, "Ollama", OnlineOllama)
    monkeypatch.setattr(describe, "Ollama", OnlineOllama)
    monkeypatch.setattr(worker, "detect", lambda con, cfg, show_progress: FaceStats())  # no face models in tests
    worker.run_once(con, cfg)
    zoo = con.execute("SELECT image_id FROM file WHERE path = ?", (rel("2012", "Zoo", "DSC_0001.jpg"),)).fetchone()[0]
    assert con.execute("SELECT count(*) FROM analysis WHERE image_id = ?", (zoo,)).fetchone()[0] == 1
    assert con.execute("SELECT count(*) FROM search_fts WHERE rowid = ?", (zoo,)).fetchone()[0] == 1
    out = capsys.readouterr().out
    assert "ingest:" in out and "describe:" in out and "failed:" not in out
    measured = settings.get(con, storage.KEY)  # the room LineageBox's own files take, once a day
    assert measured["data_bytes"] > 0 and measured["measured_at"][:10] == datetime.now().date().isoformat()

    worker.run_once(con, cfg)  # nothing new: a quiet pass
    assert capsys.readouterr().out == ""
    assert settings.get(con, storage.KEY) == measured  # not again the same day


class ReadsFolders(OnlineOllama):
    """Reads every folder name it is asked about; answers(name) is what it says of one, over nothing at all."""
    answers = staticmethod(lambda path: {})

    def chat_json(self, system, user, schema, images=(), temperature=0.1, max_tokens=1024):
        if images:
            return super().chat_json(system, user, schema, images, temperature)
        asked = [line.split(": ", 1) for line in user.splitlines()[1:]]
        nothing = {"kind": "event", "place": None, "place_type": None, "event": None, "people": [], "year": None,
                   "month": None}
        return {"folders": [{"id": int(n)} | nothing | self.answers(path) for n, path in asked]}, None


@pytest.mark.parametrize("says", [{}, {"year": 2015, "month": 6}, {"year": 2015, "month": 31}])
def test_a_folder_named_for_a_day_there_never_was_stops_nothing(con, cfg, library, monkeypatch, capsys, says):
    from fastapi.testclient import TestClient
    from lineagebox.web import app as webapp
    from tests.conftest import LAN, write_jpeg

    class Reads(ReadsFolders):
        answers = staticmethod(lambda path: says if "picnic" in path else {})

    monkeypatch.setattr(worker, "Ollama", Reads)
    monkeypatch.setattr(describe, "Ollama", Reads)
    monkeypatch.setattr(worker, "detect", lambda con, cfg, show_progress: FaceStats())
    write_jpeg(library / "Church picnic 6.31.15" / "scan1.jpg", color="purple")  # no EXIF date; June has 30 days
    worker.run_once(con, cfg)
    write_jpeg(library / "Lake" / "swim.jpg", color="orange", taken="2019:07:04 10:00:00")  # added later
    worker.run_once(con, cfg)
    said = capsys.readouterr().out
    assert "search index failed:" not in said and "describe failed:" not in said
    scan, swim = (con.execute("SELECT image_id FROM file WHERE path LIKE ?", (f"%{n}",)).fetchone()[0]
                  for n in ("scan1.jpg", "swim.jpg"))
    for image_id in (scan, swim):
        assert con.execute("SELECT count(*) FROM search_fts WHERE rowid = ?", (image_id,)).fetchone()[0] == 1
        assert catalog.analysis_for(con, image_id)  # its own, or that of the shots it looks like
    if says:  # as much of it as the AI's reading makes sense of
        assert con.execute("SELECT taken_at FROM image WHERE id = ?", (scan,)).fetchone()[0] == \
            ("2015-06-01T00:00:00" if says["month"] == 6 else "2015-01-01T00:00:00")
    assert TestClient(webapp.create_app(cfg), client=LAN).get(f"/image/{scan}").status_code == 200


def test_pass_without_ollama_still_catalogs(con, cfg, library, monkeypatch, capsys):
    cfg = dataclasses.replace(cfg, ollama_url="http://127.0.0.1:9")  # nothing listens there
    monkeypatch.setattr(worker, "detect", lambda con, cfg, show_progress: FaceStats())
    worker.run_once(con, cfg)
    assert con.execute("SELECT count(*) FROM image").fetchone()[0] > 0
    assert con.execute("SELECT count(*) FROM analysis").fetchone()[0] == 0
    assert "descriptions wait for a later pass" in capsys.readouterr().out


def test_check_now_interrupts_finding_faces(con, cfg, library, monkeypatch, capsys):
    """Looking for faces in a first import takes hours: a new pass asked for starts between two photos, what was found
    is kept, and the next pass goes on with the rest."""
    for n in range(40):
        write_jpeg(library / "new" / f"{n}.jpg", color=(n * 6, 90, 120), size=(60 + n, 30))
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    everything = con.execute("SELECT count(*) FROM image WHERE error IS NULL").fetchone()[0]
    looked, left = [], lambda: con.execute(
        "SELECT count(*) FROM image WHERE error IS NULL AND NOT stage & ?", (faces.STAGE_FACES,)).fetchone()[0]

    class Model:
        det_model = types.SimpleNamespace(session=types.SimpleNamespace(get_providers=lambda: ["CPU"]))

        def get(self, bgr):
            looked.append(1)
            if len(looked) == 5:
                settings.put(con, "run_requested", "2999-01-01T00:00:00")
            return []

    monkeypatch.setattr(faces, "ensure_models", lambda *a: None)
    monkeypatch.setattr(faces, "load_model", lambda *a, **k: Model())
    monkeypatch.setattr(worker, "TICK", 0)
    cfg = dataclasses.replace(cfg, describe_enabled=False, transcribe_enabled=False)
    result = worker.run_once(con, cfg, worker.Stopper(con, cfg, 3600))
    assert result.run_again and len(looked) == 5 and left() == everything - 5
    assert f"{everything - 5} photos left (stopped: Check now was pressed)" in capsys.readouterr().out
    settings.put(con, "run_requested", "")
    monkeypatch.setattr(faces, "look_again_all", lambda *a, **k: (0, []))
    worker.run_once(con, cfg, worker.Stopper(con, cfg, 3600))
    assert left() == 0


def test_reading_folder_names_and_measuring_stop_when_asked(con, cfg, library, monkeypatch):
    """A first import's folder names take the AI an hour: Check now and the end of the describing hours stop it after
    the batch it is at, and the next pass goes on with the rest. What the interval has left doesn't."""
    from lineagebox import folders, quality
    for n in range(4):
        write_jpeg(library / f"Trip {n}" / "a.jpg", color=(n * 60, 90, 120))
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    asked = []

    def ask(client, system, batch):
        asked.append(1)
        if len(asked) == 2:
            settings.put(con, "run_requested", "2999-01-01T00:00:00")
        return {"folders": [{"id": n, "kind": "event", "event": "Trip"} for n in range(1, len(batch) + 1)]}

    monkeypatch.setattr(folders, "_ask", ask)
    monkeypatch.setattr(folders, "BATCH", 1)
    monkeypatch.setattr(quality, "BATCH", 1)
    monkeypatch.setattr(worker, "TICK", 0)
    monkeypatch.setattr(worker, "_look_at", lambda cfg, ollama: (True, worker.ModelProblem("no picture", True), None))
    unread = lambda: con.execute("SELECT count(*) FROM folder WHERE kind IS NULL AND NOT ignored "
                                 "AND path != ''").fetchone()[0]
    unmeasured = lambda: con.execute("SELECT count(*) FROM image WHERE error IS NULL AND sharpness IS NULL "
                                     "AND media = 'photo'").fetchone()[0]
    names, photos = unread(), unmeasured()
    cfg = dataclasses.replace(cfg, faces_enabled=False, transcribe_enabled=False, ollama_embed_model="")
    over = lambda: worker.Stopper(con, cfg, 0)  # the stages before them used the whole interval up
    worker.run_once(con, cfg, over())
    assert len(asked) == 2 and unread() == names - 2 and unmeasured() == photos
    settings.put(con, "run_requested", "")
    worker.run_once(con, cfg, over())
    assert unread() == 0 and unmeasured() == 0


@pytest.fixture
def by_hand(monkeypatch):
    """The worker's clock ([seconds]), moved by hand, with Ollama there and its stages quick but for those a test
    gives work."""
    now = [1000.0]
    monkeypatch.setattr(worker, "time", types.SimpleNamespace(monotonic=lambda: now[0], sleep=lambda s: None))
    monkeypatch.setattr(worker, "detect", lambda *a, **k: FaceStats())
    monkeypatch.setattr(worker.faces, "look_again_all", lambda *a, **k: (0, []))
    monkeypatch.setattr(worker.faces, "round_progress", lambda con: {"left": 1})
    monkeypatch.setattr(worker, "Ollama", OnlineOllama)
    return now


def _work(now, stop) -> int:
    """A stage with more work than fits: a minute at a time until told to stop. Returns how many it had."""
    n = 0
    while not stop():
        now[0] += 60
        n += 1
    return n


@pytest.mark.parametrize("interval, least", [(15, 20), (30, 20), (120, 70)])
def test_describing_gets_its_share_of_every_pass(con, cfg, monkeypatch, by_hand, interval, least):
    """While the closer look at every photo and the check for damage, a day's work each, use up a short interval."""
    cfg = dataclasses.replace(cfg, worker_interval_minutes=interval)
    monkeypatch.setattr(worker.faces, "look_again_all", lambda con, cfg, every, stop: (_work(by_hand, stop), []))
    monkeypatch.setattr(worker.check, "check", lambda con, cfg, stop, threads: (_work(by_hand, stop), 0))
    had, papers = [], []

    def describing(con, cfg, show_progress, stop):
        had.append(_work(by_hand, stop))
        return describe.DescribeStats(pending=10 ** 5, done=1, stopped=True)

    monkeypatch.setattr(worker, "describe", describing)
    monkeypatch.setattr(worker.paper_reading, "read_waiting",
                        lambda con, cfg, stop: papers.append(_work(by_hand, stop)) or (1, 0))
    for _ in range(3):
        started = by_hand[0]
        assert worker.run_once(con, cfg, worker.Stopper(con, cfg, interval * 60)).run_again
        assert by_hand[0] - started <= (interval + 80) * 60  # and new photos are looked for again before long
        by_hand[0] += 60
    assert min(had) >= min(least, worker.DESCRIBE_LEAST) and min(papers) >= worker.AI_LEAST


def test_a_day_of_videos_to_hear_doesnt_hold_up_descriptions(con, cfg, monkeypatch, by_hand):
    """Transcribing has its share of the pass, and describing the rest: photos, and the videos heard so far, so that
    what is said in the others goes with their frames later."""
    from tests.test_face_checks import photo
    for i in range(1, 7):
        photo(con, i)
    con.execute("UPDATE image SET media = 'video', codecs = 'h264/aac' WHERE id IN (2, 4, 6)")
    con.execute("UPDATE image SET codecs = 'h264/no sound' WHERE id = 4")
    con.execute("UPDATE file SET path = 'lib/' || path")
    con.commit()
    monkeypatch.setattr(worker, "scan", lambda *a: None)  # none of them is on the disk
    monkeypatch.setattr(worker.video, "available", lambda: True)
    monkeypatch.setattr(worker.speech.Whisper, "reachable", lambda self: True)
    minutes, described = [], []

    def transcribe(con, cfg, stop):
        minutes.append(_work(by_hand, stop))
        return worker.speech.SpeechStats(pending=1000, done=minutes[-1], stopped=True)

    def describing(con, cfg, show_progress, stop, heard=False):
        described.append([r["id"] for r in describe.pending(con, "m", heard=heard)])
        minutes.append(_work(by_hand, stop))
        return describe.DescribeStats(pending=9, done=1, stopped=True)

    monkeypatch.setattr(worker.speech, "transcribe", transcribe)
    monkeypatch.setattr(worker, "describe", describing)
    assert worker.run_once(con, cfg, worker.Stopper(con, cfg, 3600)).run_again
    assert minutes[0] in (30, 31) and sum(minutes) in (60, 61)
    assert described == [[5, 4, 3, 1]]
    con.execute("INSERT INTO transcript(image_id, model, version, created_at, text, segments, raw) "
                "VALUES (6, 'm', 1, '', 'happy birthday', '[]', '{}')")
    assert [r["id"] for r in describe.pending(con, "m", heard=True)] == [6, 5, 4, 3, 1]


def test_a_pass_told_to_stop_describes_nothing_more(con, cfg, monkeypatch, by_hand):
    """Check now ends describing at once, whatever share of the pass it has."""
    stop = worker.Stopper(con, cfg, 60)
    describing, reading = stop.at_least(worker.DESCRIBE_LEAST), stop.reading
    by_hand[0] += 600
    assert stop() and stop.reason == "time to look for new photos" and not describing() and not reading()
    settings.put(con, "run_requested", "9999-01-01T00:00:00")
    by_hand[0] += worker.TICK
    assert describing() and reading() and stop.reason == "Check now was pressed"


def test_describe_gives_up_when_ollama_goes_away(con, cfg, library, monkeypatch):
    class Gone(FakeOllama):
        def chat_json(self, *args, **kwargs):
            raise httpx.ConnectError("PC asleep")

    from lineagebox.ingest import ingest
    from lineagebox.scan import scan
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    monkeypatch.setattr(describe, "Ollama", Gone)
    monkeypatch.setattr(describe, "GIVE_UP_AFTER", 2)
    s = describe.describe(con, dataclasses.replace(cfg, llm_workers=1), show_progress=False)
    assert s.pending > 2 and s.gave_up and (s.done, s.failed) == (0, 2)


def test_unreachable_ollama_fails_fast(cfg):
    assert not Ollama(dataclasses.replace(cfg, ollama_url="http://127.0.0.1:9")).reachable()


def _web_writes(cfg, writes):
    """The web app saving something (a name, a Keep) with no patience at all: fails if a stage holds the database."""
    web = sqlite3.connect(cfg.db_path, timeout=0)
    try:
        web.execute("INSERT INTO person(name) VALUES (?)", (f"P{uuid.uuid4()}",))
        web.commit()
        writes.append("ok")
    finally:
        web.close()


def test_scanning_and_reading_never_block_the_web_app(con, cfg, library, monkeypatch):
    import os
    from lineagebox import ingest as ingest_module, media, scan as scan_module
    writes, real_scandir, real_decode = [], os.scandir, media.decode

    def scandir(path):
        _web_writes(cfg, writes)
        return real_scandir(path)

    def decode(*args, **kwargs):
        _web_writes(cfg, writes)
        return real_decode(*args, **kwargs)

    monkeypatch.setattr(scan_module.os, "scandir", scandir)
    scan_module.scan(con, cfg)
    monkeypatch.setattr(scan_module.os, "scandir", real_scandir)
    assert len(writes) > 3 and con.execute("SELECT count(*) FROM file").fetchone()[0] == 6
    writes.clear()
    monkeypatch.setattr(media, "decode", decode)
    s = ingest_module.ingest(con, dataclasses.replace(cfg, ingest_threads=1), show_progress=False)
    assert s.new_images == 4 and len(writes) == 4  # every decode, while earlier files waited to be saved


def test_finding_faces_never_blocks_the_web_app(con, cfg, library, monkeypatch):
    import numpy as np
    from lineagebox import faces
    from lineagebox.ingest import ingest
    from lineagebox.scan import scan
    writes = []

    class Face:
        bbox = np.array([1.0, 2.0, 11.0, 12.0])
        kps = np.zeros((5, 2))
        det_score, embedding_norm, age, sex = 0.9, 20.0, 30, "F"
        normed_embedding = np.ones(512) / np.sqrt(512)

    class Model:
        class det_model:
            class session:
                get_providers = staticmethod(lambda: ["FakeProvider"])

        def get(self, bgr):
            _web_writes(cfg, writes)
            return [Face()]

    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    monkeypatch.setattr(faces, "load_model", lambda models_dir, gpu: Model())
    monkeypatch.setattr(faces, "ensure_models", lambda con, models_dir: None)  # no 280 MB download in a test
    s = faces.detect(con, cfg, show_progress=False)
    assert s.images >= 2 and writes == ["ok"] * s.images
    assert con.execute("SELECT count(*) FROM face").fetchone()[0] == s.faces == s.images
    from PIL import Image
    for x2, sha in con.execute("SELECT f.x2, i.sha256 FROM face f JOIN image i ON i.id = f.image_id"):
        assert x2 == pytest.approx(11 / Image.open(cfg.preview_path(sha)).width)  # boxes stored relative to the photo


def test_the_face_models_run_without_reporting_to_microsoft(tmp_path):
    """onnxruntime reads ORT_DISABLE_TELEMETRY as it starts, so it has to be set before the import. Stand-ins for it and
    InsightFace say what they were started with; nothing real is loaded."""
    (tmp_path / "onnxruntime.py").write_text(
        "import os\nSTARTED_WITH = os.environ.get('ORT_DISABLE_TELEMETRY')\n"
        "def disable_telemetry_events():\n    print('told')\n"
        "def get_available_providers():\n    return ['CPUExecutionProvider']\n", encoding="utf-8")
    (tmp_path / "insightface").mkdir()
    (tmp_path / "insightface" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "insightface" / "app.py").write_text(
        "class FaceAnalysis:\n    def __init__(self, **how): pass\n    def prepare(self, **how): pass\n", encoding="utf-8")
    root = Path(__file__).parent.parent
    env = {k: v for k, v in os.environ.items() if k != "ORT_DISABLE_TELEMETRY"}
    env["PYTHONPATH"] = os.pathsep.join((str(tmp_path), str(root)))
    said = subprocess.run([sys.executable, "-c", "from pathlib import Path\nfrom lineagebox import faces\n"
                           "faces.load_model(Path('models'))\nimport onnxruntime\nprint(onnxruntime.STARTED_WITH)"],
                          env=env, cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert said.stdout.split() == ["told", "1"], said.stderr
    # and in the image from the start, for whatever else in it would load onnxruntime
    assert "\nENV ORT_DISABLE_TELEMETRY=1\n" in (root / "Dockerfile").read_text(encoding="utf-8")


@pytest.mark.parametrize("may_use, threads", [({0, 1, 2}, 3), (set(range(28)), None)])
def test_the_face_models_keep_to_the_cores_they_may_use(tmp_path, monkeypatch, may_use, threads):
    """Pinned to some cores, onnxruntime is told how many; with the whole machine to use, it chooses for itself."""
    made = []

    class FaceAnalysis:
        def __init__(self, sess_options=None, **how):
            made.append(sess_options and sess_options.intra_op_num_threads)

        def prepare(self, **how):
            pass

    monkeypatch.setenv("ORT_DISABLE_TELEMETRY", "1")
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(
        SessionOptions=SimpleNamespace, get_available_providers=lambda: ["CPUExecutionProvider"]))
    monkeypatch.setitem(sys.modules, "insightface", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "insightface.app", SimpleNamespace(FaceAnalysis=FaceAnalysis))
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: may_use, raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: 28)
    faces.load_model(tmp_path)
    assert made == [threads]


def test_a_busy_database_gets_a_clear_answer(con, cfg, library):
    from fastapi.testclient import TestClient
    from lineagebox.web import app as webapp
    from tests.conftest import LAN
    client = TestClient(webapp.create_app(dataclasses.replace(cfg)), client=LAN)
    hold = sqlite3.connect(cfg.db_path)
    hold.execute("BEGIN IMMEDIATE")  # a stage holding the write lock
    import lineagebox.db as dbmodule
    real_connect = dbmodule.sqlite3.connect
    try:
        dbmodule.sqlite3.connect = lambda *a, **k: real_connect(*a, **{**k, "timeout": 0.1})
        r = client.post("/api/worker/run", headers={"X-Requested-With": "lineagebox"})
    finally:
        dbmodule.sqlite3.connect = real_connect
        hold.rollback()
        hold.close()
    assert r.status_code == 503 and "busy" in r.json()["detail"]


def test_a_catalog_folder_this_user_cant_write_is_said_plainly(con, cfg, monkeypatch, capsys):
    """A PUID that isn't the catalog's owner (a folder Docker made as root, say). Said at start, and on the page,
    instead of "attempt to write a readonly database"."""
    from fastapi.testclient import TestClient
    from lineagebox import cli, settings
    from lineagebox.web import app as webapp
    from tests.conftest import LAN
    assert db.unwritable(cfg) is None
    real = db.os.access
    monkeypatch.setattr(db.os, "access", lambda p, mode: real(p, mode) and p != cfg.db_path)
    said = db.unwritable(cfg)
    assert f"{cfg.db_path} can't be written" in said and "PUID" in said and "user: line in compose.yaml" in said
    monkeypatch.setattr(db.os, "access", lambda p, mode: real(p, mode) and p != cfg.data_dir / "update")
    (cfg.data_dir / "update").mkdir(exist_ok=True)  # made by Docker as root, until the updater runs and gives it away
    assert db.unwritable(cfg) is None
    monkeypatch.setattr(db.os, "access", lambda p, mode: real(p, mode) and p != cfg.db_path)
    monkeypatch.setenv("LINEAGEBOX_MEDIA_ROOT", str(cfg.share_root))
    monkeypatch.setenv("LINEAGEBOX_DATA_DIR", str(cfg.data_dir))
    with pytest.raises(SystemExit, match="can't be written by the user LineageBox runs as"):
        cli.main(["status"])
    monkeypatch.undo()

    def readonly(*args):
        raise sqlite3.OperationalError("attempt to write a readonly database")
    client = TestClient(webapp.create_app(cfg), client=LAN)
    monkeypatch.setattr(settings, "put", readonly)
    r = client.post("/api/worker/run", headers={"X-Requested-With": "lineagebox"})
    assert r.status_code == 503 and "belongs to another user" in r.json()["detail"]
