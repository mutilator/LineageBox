"""Ollama, Whisper and faces: turning each off, a model that can't do the work, errors shown to people, and the
downloads the Status page follows."""
import base64
import dataclasses
import hashlib
import io
import json
import socket
import sqlite3
import time
import zipfile
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from lineagebox import db, downloads, faces, headcount, llm, retry, settings, speech, worker
from lineagebox import describe as describing
from lineagebox.faces import FaceStats
from lineagebox.web import app as webapp
from tests.conftest import LAN
from tests.test_recognition import FakeOllama

APP = {"X-Requested-With": "lineagebox"}


def mock_ollama(cfg, handler) -> llm.Ollama:
    o = llm.Ollama(cfg)
    o.http = httpx.Client(base_url="http://ollama.test", transport=httpx.MockTransport(handler))
    return o


def show(capabilities=None, status=200):
    def handler(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.11"})
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "ministral-3:latest"}, {"name": "llama3:latest"}]})
        if request.url.path == "/api/show":
            if status != 200:
                return httpx.Response(status, json={"error": "model not found"})
            return httpx.Response(200, json={} if capabilities is None else {"capabilities": capabilities})
        return httpx.Response(400, json={"error": "llama3 does not support images"})
    return handler


def test_no_test_asks_a_real_service(cfg, monkeypatch):
    """conftest.py's nothing_outside, which a test's own undo of its patches leaves on: names aren't looked up, and the
    Ollama of a test's settings is never the one on this computer."""
    monkeypatch.undo()
    with pytest.raises(socket.gaierror, match="no test looks up a name"):
        socket.getaddrinfo("ollama.test", 11434)
    assert "11434" not in cfg.ollama_url and not llm.Ollama(cfg).reachable()


def test_what_the_model_can_do(cfg):
    vision = dataclasses.replace(cfg, ollama_model="ministral-3")
    assert mock_ollama(vision, show(["completion", "vision"])).model_problem() is None
    assert "can look at pictures" in mock_ollama(vision, show(["completion", "vision"])).check()
    assert mock_ollama(vision, show()).model_problem() is None  # an Ollama too old to say: not held against it

    text = dataclasses.replace(cfg, ollama_model="llama3")
    problem = mock_ollama(text, show(["completion", "tools"])).model_problem()
    assert problem.text_ok and "can't look at pictures" in problem.message and "qwen3.5:4b" in problem.message
    assert "can't look at pictures" in mock_ollama(text, show(["completion"])).check()

    missing = dataclasses.replace(cfg, ollama_model="qwen2.5vl")
    problem = mock_ollama(missing, show(status=404)).model_problem()
    assert not problem.text_ok and "no model named qwen2.5vl" in problem.message
    assert "no model named qwen2.5vl" in mock_ollama(missing, show()).check()  # the list of models doesn't have it


def test_a_new_ollama_with_no_models(cfg):
    """A new Ollama has nothing to pick from: the check says to download the model, not to pick one of none."""
    def handler(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.11"})
        return httpx.Response(200, json={"models": []})

    said = mock_ollama(dataclasses.replace(cfg, ollama_model="ministral-3"), handler).check()
    assert said == "Ollama 0.40.11 answers, but has no models yet. Download ministral-3 with the button below."


def test_a_model_that_thinks_is_asked_not_to(cfg):
    """A thinking model (qwen3, deepseek-r1) would spend the answer's tokens thinking: it is told not to. One that
    doesn't think is asked as before, without the word, which an older Ollama doesn't know."""
    for capabilities, think in ((["completion", "thinking"], False), (["completion", "vision"], None)):
        sent = []

        def handler(request):
            if request.url.path == "/api/show":
                return httpx.Response(200, json={"capabilities": capabilities})
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={"message": {"content": '{"ok": true}'}, "done_reason": "stop"})

        o = mock_ollama(cfg, handler)
        assert o.chat_json("system", "user", {})[0] == {"ok": True}
        o.chat_json("system", "user", {})
        assert [b.get("think") for b in sent] == [think, think]


def test_ollama_errors_say_what_ollama_said(cfg):
    o = mock_ollama(dataclasses.replace(cfg, ollama_model="llama3"), show())
    try:
        o.chat_json("system", "Catalog this photo.", {}, images=[b"jpeg"])
    except llm.OllamaError as e:
        assert str(e) == "Ollama answered 400: llama3 does not support images"
    else:
        raise AssertionError("no error")


def test_a_model_killed_as_it_loads_is_said_to_need_memory(cfg):
    """A container's memory limit stops Ollama's model part way through loading, and Ollama says only that it was
    killed: the message says what that most likely means."""
    killed = mock_ollama(cfg, lambda request: httpx.Response(
        500, json={"error": "llama-server process has terminated: signal: killed"}))
    with pytest.raises(llm.OllamaError, match="signal: killed. The model most likely ran out of memory"):
        killed.chat_json("system", "Catalog this photo.", {}, images=[b"jpeg"])


def test_a_model_that_cant_see_is_shown_and_nothing_is_described(con, cfg, library, monkeypatch):
    class Blind(FakeOllama):
        def reachable(self):
            return True

        def model_problem(self):
            return llm.ModelProblem("llama3 can't look at pictures.", text_ok=True)

    monkeypatch.setattr(worker, "Ollama", Blind)
    monkeypatch.setattr(worker, "detect", lambda con, cfg, show_progress: FaceStats())
    monkeypatch.setattr(worker, "describe", lambda *a, **k: (_ for _ in ()).throw(AssertionError("described")))
    r = worker.run_once(con, cfg)
    assert r.waiting_for == "model"
    assert settings.problems(con)["ollama"]["message"] == "llama3 can't look at pictures."
    worker.set_state(con, waiting_for=r.waiting_for)  # as run_forever does after each pass
    page = TestClient(webapp.create_app(cfg), client=LAN).get("/status").text
    assert "llama3 can&#39;t look at pictures." in page
    assert "waits for a model that can look at pictures" in page  # on the descriptions' row


def test_another_programs_page_at_ollamas_address_holds_up_nothing_else(con, cfg, library, monkeypatch):
    """A sign-in page, say, which answers everything: Ollama is taken to be away, and the rest of the pass goes on."""
    real = httpx.Client
    page = httpx.MockTransport(lambda request: httpx.Response(200, html="<title>Sign in</title>"))
    monkeypatch.setattr(llm.httpx, "Client", lambda **kw: real(transport=page, **kw))
    faced = []
    monkeypatch.setattr(worker, "detect", lambda con, cfg, show_progress: faced.append(1) or FaceStats())
    assert worker.run_once(con, cfg).waiting_for == "ollama"
    assert faced and con.execute("SELECT count(*) FROM search_fts").fetchone()[0] > 0
    assert "doesn't answer like Ollama" in llm.Ollama(cfg).model_problem().message
    assert llm.Ollama(cfg).check().startswith("Not answering")


def test_a_problem_goes_with_the_service_it_is_about(con, cfg, library):
    """Switched off, a service has no problem to show, and hasn't come back to work either."""
    at_work = settings.save(con, cfg, {"ollama_embed_model": "nomic-embed-text", "ollama_read_model": "gemma3:12b",
                                       "whisper_url": "http://whisper.test"})
    assert at_work.transcribe_enabled
    for service in ("ollama", "reading", "meaning", "whisper", "faces"):
        settings.set_problem(con, service, f"Something is wrong with {service}.")
    settings.save(con, cfg, {"describe_enabled": False, "faces_enabled": False})
    worker.run_once(con, settings.current(con, cfg))
    assert settings.problems(con) == {}  # Whisper is still on, but nothing waits for it that would show it works
    settings.set_problem(con, "whisper", "Something is wrong with whisper.")
    settings.save(con, cfg, {"transcribe_enabled": False})
    worker.run_once(con, settings.current(con, cfg))
    assert settings.problems(con) == {}
    assert not con.execute("SELECT 1 FROM activity WHERE message LIKE '%works again%'").fetchone()


@pytest.mark.parametrize("capabilities, said", [(None, "no model named gemma3:12b"),
                                                (["completion"], "gemma3:12b can't look at pictures")])
def test_a_model_for_reading_documents_that_cant_is_said(con, cfg, library, monkeypatch, capabilities, said):
    """Papers and the backs of prints wait for it, though the model that describes photos works."""
    from lineagebox import paper_reading, progress

    def handler(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.11"})
        if request.url.path == "/api/tags":
            names = ["ministral-3:latest", *(["gemma3:12b"] if capabilities else [])]
            return httpx.Response(200, json={"models": [{"name": n} for n in names]})
        if json.loads(request.content)["model"] != "gemma3:12b":
            return httpx.Response(200, json={"capabilities": ["completion", "vision"]})
        return httpx.Response(200, json={"capabilities": capabilities}) if capabilities else httpx.Response(404)

    real = httpx.Client
    monkeypatch.setattr(llm.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(worker, "detect", lambda con, cfg, show_progress: FaceStats())
    monkeypatch.setattr(worker, "parse_folders", lambda *a, **k: (0, 0))
    monkeypatch.setattr(worker, "describe", lambda *a, **k: describing.DescribeStats())
    monkeypatch.setattr(paper_reading, "pages_waiting", lambda con: [{"paper_id": 1, "n": 1}])
    cfg = dataclasses.replace(cfg, ollama_model="ministral-3", ollama_read_model="gemma3:12b")
    worker.run_once(con, cfg)
    assert set(settings.problems(con)) == {"reading"}
    web = TestClient(webapp.create_app(cfg), client=LAN)
    page = web.get("/status").text
    assert "Reading documents:" in page and said in page.replace("&#39;", "'")
    waiting = page[page.index("Pages of documents to read (AI, Historical)"):].split("</li>")[0]
    assert "waits for a model that can look at pictures" in waiting
    assert "Photos and videos to describe" in page and "waits for a model" not in \
        page[page.index("Photos and videos to describe (AI)"):].split("</li>")[0]
    checked = web.post("/api/ollama/check", headers=APP).json()["message"]
    assert "ministral-3, which can look at pictures" in checked and "gemma3:12b" in checked
    pulled = []
    monkeypatch.setattr(llm, "pull", lambda cfg, c, model=None: (pulled.append(model), c.close()))
    assert "/api/ollama/pull?model=reading" in web.get("/settings").text
    assert "gemma3:12b" in web.post("/api/ollama/pull?model=reading", headers=APP).json()["message"]
    assert _waited(lambda: pulled == ["gemma3:12b"])

    away = {"ollama": False}
    assert progress.held("papers", cfg, datetime.now(), away) == {"why": "ollama"}
    assert progress.held("papers", dataclasses.replace(cfg, describe_enabled=False), datetime.now(), {})["why"] == "off"


def _waited(true) -> bool:
    for _ in range(200):  # it runs in a thread of its own
        if true():
            break
        time.sleep(0.01)
    return true()


def test_describing_that_failed_works_again_once_something_is_described(con, cfg, library, monkeypatch):
    """The note stays through the next pass, which hasn't described anything yet when it finds the model there."""
    seen, works = [], []

    class Now(FakeOllama):
        def reachable(self):
            return True

        def chat_json(self, *a, **k):
            seen.append(settings.problems(con_of_its_own).get("ollama", {}).get("at"))
            if not works:
                raise llm.OllamaError("Ollama answered 500: model requires more system memory (9.1 GiB)")
            return super().chat_json(*a, **k)

    con_of_its_own = db.connect(cfg, migrate_schema=False, check_same_thread=False)
    cfg = dataclasses.replace(cfg, llm_workers=1)
    monkeypatch.setattr(worker, "Ollama", Now)
    monkeypatch.setattr(worker, "parse_folders", lambda *a, **k: (0, 0))
    monkeypatch.setattr(describing, "Ollama", Now)
    monkeypatch.setattr(worker, "detect", lambda con, cfg, show_progress: FaceStats())
    again = lambda: con.execute("SELECT count(*) FROM activity WHERE message LIKE 'Ollama works%'").fetchone()[0]
    worker.run_once(con, cfg)
    since = settings.problems(con)["ollama"]["at"]
    seen.clear()
    time.sleep(1.1)  # times are to the second
    worker.run_once(con, cfg)
    assert seen and set(seen) == {since} and settings.problems(con)["ollama"]["at"] == since and again() == 0
    works.append(1)
    monkeypatch.setattr(describing, "COMMIT_EVERY", 1)
    seen.clear()
    worker.run_once(con, cfg)
    assert seen[0] == since and seen[-1] is None  # off the page as soon as one is described
    assert again() == 1 and settings.problems(con) == {}
    con_of_its_own.close()


def test_errors_ollama_answers_every_photo_with_are_shown(con, cfg, library, monkeypatch):
    class Errors(FakeOllama):
        def reachable(self):
            return True

        def chat_json(self, *a, **k):
            raise llm.OllamaError("Ollama answered 500: model requires more system memory (9.1 GiB)")

    monkeypatch.setattr(worker, "Ollama", Errors)
    monkeypatch.setattr(describing, "Ollama", Errors)
    monkeypatch.setattr(worker, "detect", lambda con, cfg, show_progress: FaceStats())
    worker.run_once(con, cfg)
    message = settings.problems(con)["ollama"]["message"]
    assert message == "Describing failed: OllamaError: Ollama answered 500: model requires more system memory (9.1 GiB)"
    assert "Describing failed" in TestClient(webapp.create_app(cfg), client=LAN).get("/settings").text

    monkeypatch.setattr(describing, "Ollama", OnlineFake)
    monkeypatch.setattr(worker, "Ollama", OnlineFake)
    worker.run_once(con, cfg)
    assert settings.problems(con) == {}  # it works again


class OnlineFake(FakeOllama):
    def reachable(self):
        return True


def test_each_kind_of_ai_can_be_turned_off(con, cfg, library, monkeypatch):
    calls = []
    monkeypatch.setattr(worker, "Ollama", lambda cfg: calls.append("ollama"))
    monkeypatch.setattr(worker, "detect", lambda con, cfg, show_progress: calls.append("faces") or FaceStats())
    monkeypatch.setattr(worker.speech, "Whisper", lambda cfg: calls.append("whisper"))
    off = settings.save(con, cfg, {"describe_enabled": False, "transcribe_enabled": "false", "faces_enabled": False})
    assert (off.describe_enabled, off.transcribe_enabled, off.faces_enabled) == (False, False, False)
    r = worker.run_once(con, settings.current(con, cfg))
    assert calls == [] and r.waiting_for is None
    live = TestClient(webapp.create_app(cfg), client=LAN).get("/status/live").text
    describing = live[live.index("Photos and videos to describe (AI)"):].split("</li>")[0]
    assert 'off in <a href="/settings#ollama">Settings</a>' in describing
    page = TestClient(webapp.create_app(cfg), client=LAN).get("/settings").text
    assert 'name="describe_enabled">' in page and 'name="faces_enabled">' in page  # unticked


def test_download_progress(con):
    p = downloads.Progress(con, "faces", "Face recognition models")
    p.update(50_000_000, 280_000_000)
    [d] = downloads.current(con)
    assert d["state"] == "downloading" and d["label"] == "Face recognition models"
    p.written = 0  # as if a few seconds went by
    p.update(140_000_000)
    assert downloads.current(con)[0]["percent"] == 50
    later = datetime.now() + timedelta(minutes=10)
    assert downloads.current(con, later)[0]["state"] == "stalled"  # cut off by a restart
    p.finish()
    assert downloads.current(con)[0]["state"] == "done"
    assert downloads.current(con, datetime.now() + timedelta(days=2)) == []  # gone from the page a day later


def test_face_models_are_downloaded_with_progress(con, tmp_path, monkeypatch):
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w") as z:
        for name in faces.MODEL_FILES:
            z.writestr(name, b"onnx" * 1000)
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=zipped.getvalue())))
    monkeypatch.setattr(faces.httpx, "stream", lambda method, url, **kw: client.stream(method, url))
    target = tmp_path / "insightface" / "models" / "buffalo_l"

    # not the file this version expects: nothing unpacked, the reason on the Status page, not fetched again today
    with pytest.raises(faces.Unavailable, match="SHA-256"):
        faces.ensure_models(con, tmp_path / "insightface")
    assert not target.exists() and not list(target.parent.iterdir())
    assert downloads.current(con)[0]["state"] == "failed"
    monkeypatch.setattr(faces.httpx, "stream", None)
    with pytest.raises(faces.Unavailable, match="SHA-256"):
        faces.ensure_models(con, tmp_path / "insightface")

    monkeypatch.setattr(faces.httpx, "stream", lambda method, url, **kw: client.stream(method, url))
    monkeypatch.setattr(faces, "MODELS_SHA256", hashlib.sha256(zipped.getvalue()).hexdigest())
    con.execute("DELETE FROM settings WHERE key = 'download:faces'")  # a day later
    con.commit()
    faces.ensure_models(con, tmp_path / "insightface")
    assert sorted(p.name for p in target.iterdir()) == sorted(faces.MODEL_FILES)
    assert downloads.current(con)[0]["state"] == "done"
    monkeypatch.setattr(faces.httpx, "stream", None)  # there now: not downloaded again
    faces.ensure_models(con, tmp_path / "insightface")


def test_ollama_pulls_a_model_for_the_status_page(cfg, con, monkeypatch):
    lines = [{"status": "pulling manifest"},
             {"status": "pulling a", "digest": "sha256:a", "total": 4_000_000, "completed": 1_000_000},
             {"status": "pulling b", "digest": "sha256:b", "total": 1_000_000, "completed": 1_000_000},
             {"status": "pulling a", "digest": "sha256:a", "total": 4_000_000, "completed": 4_000_000},
             {"status": "success"}]
    body = "\n".join(json.dumps(m) for m in lines).encode()
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body)))
    monkeypatch.setattr(llm.httpx, "stream", lambda method, url, **kw: client.stream(method, url, json=kw["json"]))
    llm.pull(cfg, db.connect(cfg, migrate_schema=False))
    [d] = downloads.current(con)
    assert (d["state"], d["done"], d["total"], d["label"]) == ("done", 5_000_000, 5_000_000, "qwen3.5:4b, for Ollama")
    assert settings.get(con, "run_requested")  # the worker starts a pass to use it

    body = json.dumps({"error": "pull model manifest: file does not exist"}).encode()
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=body)))
    llm.pull(cfg, db.connect(cfg, migrate_schema=False))
    assert downloads.current(con)[0]["error"] == "pull model manifest: file does not exist"


def test_downloads_on_the_status_page(cfg, con, monkeypatch):
    started = []
    monkeypatch.setattr(llm, "pull", lambda cfg, c: (started.append(cfg.ollama_model), c.close()))
    c = TestClient(webapp.create_app(cfg), client=LAN)
    assert 'id="downloads"' not in c.get("/status").text  # nothing downloading: no panel for it
    assert "is downloading qwen3.5:4b" in c.post("/api/ollama/pull", headers=APP).json()["message"]
    for _ in range(200):  # it runs in a thread of its own
        if started:
            break
        time.sleep(0.01)
    assert started == ["qwen3.5:4b"]
    downloads.Progress(con, "faces", "Face recognition models").update(1, 2)
    monkeypatch.setattr(speech.Whisper, "health", lambda self, timeout=2: {
        "ok": False, "downloading": {"file": "ggml-base.bin", "done": 70_000_000, "total": 140_000_000}})
    whisper = dataclasses.replace(cfg, whisper_url="http://whisper.test")
    page = TestClient(webapp.create_app(whisper), client=LAN).get("/status/live").text
    assert "Face recognition models" in page and "ggml-base.bin, for Whisper" in page and "70 MB of 140 MB" in page


def some_photos(con, cfg, n):
    """n photos with previews, ids 1 to n; the picture's height, 100 + id, tells answering() which one it is."""
    from tests.test_face_checks import photo
    for i in range(1, n + 1):
        photo(con, i, "2020-06-01T10:00:00")
        path = cfg.preview_path(f"{i:064x}")
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (64, 100 + i), "gray").save(path, "JPEG")
    con.commit()


def answering(monkeypatch, answer, asked=None):
    """llm.Ollama itself, over a transport that answers for the photo asked about: answer(id) -> (status, text). The
    ids asked about are added to asked."""
    def handle(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"capabilities": ["completion", "vision"]})
        picture = json.loads(request.content)["messages"][1]["images"][0]
        image_id = Image.open(io.BytesIO(base64.b64decode(picture))).height - 100
        if asked is not None:
            asked.append(image_id)
        status, text = answer(image_id)
        return httpx.Response(status, json={"error": text} if status != 200 else
                              {"message": {"content": text}, "done_reason": "stop"})

    real = httpx.Client
    monkeypatch.setattr(llm.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handle), **kw))


GOOD = {"caption": "A boy feeds a goat.", "setting": "petting zoo", "event": None, "people_count": 1, "tags": ["goat"]}


@pytest.mark.parametrize("odd, kept", [
    ({**GOOD, "text_visible": "Party! \ud83d"}, {"text_visible": "Party! \ufffd"}),  # cut in the middle of an emoji
    ({**GOOD, "people_count": 10 ** 20}, {"people_count": None}),
    ({**GOOD, "caption": ["A boy", "a goat"], "tags": None}, {"caption": "A boy, a goat"}),  # not as the schema asks
    ([GOOD], None), (7, None),  # JSON, but not a description: tried again later
], ids=["half an emoji", "a huge number", "other types", "a list", "a number"])
def test_an_odd_answer_costs_only_its_own_photo_a_description(con, cfg, monkeypatch, odd, kept):
    some_photos(con, cfg, 25)
    answering(monkeypatch, lambda i: (200, json.dumps(odd if i == 20 else GOOD)))
    s = describing.describe(con, dataclasses.replace(cfg, llm_workers=1), show_progress=False)
    assert (s.done, s.failed, s.gave_up) == ((25, 0, False) if kept else (24, 1, False))
    row = con.execute("SELECT * FROM analysis WHERE image_id = 20").fetchone()
    assert {k: row[k] for k in kept} == kept if kept else row is None
    assert [r[0] for r in con.execute("SELECT item_id FROM retry")] == ([] if kept else [20])


def test_an_answer_that_cant_be_kept_leaves_the_rest_of_its_batch(con, cfg, monkeypatch):
    """Whatever it is that a description can't be saved for, the others saved with it are."""
    some_photos(con, cfg, 25)
    answering(monkeypatch, lambda i: (200, json.dumps(GOOD)))
    record = describing._record

    def odd(con, image_id, *a):
        record(con, image_id, *a)
        if image_id == 20:
            raise sqlite3.ProgrammingError("type 'list' is not supported")

    monkeypatch.setattr(describing, "_record", odd)
    s = describing.describe(con, cfg, show_progress=False)
    assert (s.done, s.failed) == (24, 1)
    assert con.execute("SELECT count(*) FROM analysis").fetchone()[0] == 24
    assert [tuple(r) for r in con.execute("SELECT stage, item_id FROM retry")] == [("describe", 20)]


def test_an_odd_count_of_the_people_costs_only_its_own_photo_one(con, cfg, monkeypatch):
    some_photos(con, cfg, 5)
    con.execute("""INSERT INTO analysis(image_id, model, prompt_version, created_at, raw_json, people_count)
                   SELECT id, 'm', 1, '2026', '{}', 3 FROM image""")
    con.execute("UPDATE image SET stage = stage | ?", (faces.STAGE_FACES,))
    con.commit()
    second, third = headcount.waiting(con, cfg.ollama_model)[1:3]
    answering(monkeypatch, lambda i: (200, '{"people": %s, "faces": 1}' % (10 ** 30) if i == second else
                                      "[2, 1]" if i == third else '{"people": 2, "faces": 1}'))
    assert headcount.count_waiting(con, cfg, llm.Ollama(cfg)) == 4
    assert dict(con.execute("SELECT image_id, people FROM headcount").fetchall()) == {
        i: None if i == second else 2 for i in range(1, 6) if i != third}
    assert [r[0] for r in con.execute("SELECT item_id FROM retry")] == [third]


@pytest.mark.parametrize("dates, read", [({"written": "June 1987", "what": "on the back"}, ["June 1987"]),
                                         ("June 1987", []), (1987, []), (None, [])])
def test_one_thing_where_a_list_was_asked_for_stops_no_stage(con, cfg, monkeypatch, dates, read):
    """From an Ollama that doesn't hold a model to the answer asked for: the stage after it goes on, too."""
    from lineagebox import paper_cards, scan_dates
    some_photos(con, cfg, 1)
    answer = json.dumps({"dates": dates, "places": 5, "people": {"name": "Ruth Baker"}, "kind": ["Letter"]})
    real = httpx.Client
    monkeypatch.setattr(llm.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json={"message": {"content": answer}, "done_reason": "stop"})), **kw))
    assert [d["written"] for d in scan_dates.read(con, cfg, 1, llm.Ollama(cfg))] == read
    con.execute("INSERT INTO document(image_id, kind, title, created_at) VALUES (1, 'Letter', 'A letter', '2026')")
    con.execute("INSERT INTO paper_page(paper_id, n, text) VALUES (1, 1, 'Dear Ruth')")
    con.commit()
    assert paper_cards.make_waiting(con, llm.Ollama(cfg)) == 1


@pytest.mark.parametrize("workers", [1, 3])
def test_photos_ollama_always_fails_on_dont_hold_up_the_rest(con, cfg, monkeypatch, workers):
    """The newest dozen, which this model answers an error for: older ones are tried before giving up, and once one
    works the dozen wait their turn (retry.py)."""
    some_photos(con, cfg, 30)
    cfg = dataclasses.replace(cfg, llm_workers=workers)
    asked = []
    answering(monkeypatch, lambda i: (500, "model runner has unexpectedly stopped") if i > 18 else
              (200, json.dumps(GOOD)), asked)
    s = describing.describe(con, cfg, show_progress=False)
    assert (s.done, s.failed, s.gave_up) == (18, 12, False)
    waiting = con.execute("SELECT item_id FROM retry WHERE stage = 'describe' ORDER BY item_id").fetchall()
    assert [r[0] for r in waiting] == list(range(19, 31))
    asked.clear()
    assert describing.describe(con, cfg, show_progress=False).pending == 0 and not asked


@pytest.mark.parametrize("odd", [3, 25], ids=["a few", "more than it gives up after"])
def test_photos_ollama_always_fails_on_are_not_its_failing_when_only_they_are_left(con, cfg, monkeypatch, odd):
    """Everything else is described: they are tried again now and then, not on every pass, and Status doesn't say that
    describing fails."""
    some_photos(con, cfg, 27)
    asked = []
    answering(monkeypatch, lambda i: (500, "model runner has unexpectedly stopped") if i <= odd else
              (200, json.dumps(GOOD)), asked)
    cfg = dataclasses.replace(cfg, llm_workers=1)
    monkeypatch.setattr(worker, "Ollama", type("Now", (llm.Ollama,), {"reachable": lambda self: True}))
    monkeypatch.setattr(worker, "scan", lambda *a: None)  # none of them is on the disk
    monkeypatch.setattr(worker, "parse_folders", lambda *a, **k: (0, 0))
    monkeypatch.setattr(worker, "detect", lambda *a, **k: FaceStats())
    settings.set_problem(con, "ollama", describing.FAILING + "it was out of memory until just now")
    for attempt in range(1, 4):
        worker.run_once(con, cfg)
        assert settings.problems(con) == {}
        waiting = con.execute("SELECT item_id, attempts FROM retry WHERE stage = 'describe' ORDER BY item_id")
        assert [tuple(r) for r in waiting] == [(i, attempt) for i in range(1, odd + 1)]
        asked.clear()
        worker.run_once(con, cfg)
        assert asked == []
        con.execute("UPDATE retry SET next_at = 0")  # their wait is over
        con.commit()


def test_a_photo_ollama_never_answers_about_waits(con, cfg, monkeypatch):
    """Each costs ten minutes: two of them, met first on every pass, would be all that describing has time for."""
    some_photos(con, cfg, 5)

    def answer(i):
        if i > 3:
            raise httpx.ReadTimeout("timed out")
        return 200, json.dumps(GOOD)

    answering(monkeypatch, answer)
    cfg = dataclasses.replace(cfg, llm_workers=1)
    asked = []
    s = describing.describe(con, cfg, show_progress=False, stop=lambda: len(asked) == 2 or asked.append(1))
    assert (s.done, s.failed, s.stopped) == (0, 2, True) and "ReadTimeout" in s.last_error
    assert [r["id"] for r in describing.pending(con, cfg.ollama_model)] == [3, 2, 1]


def test_an_ollama_that_fails_on_every_photo_puts_none_off(con, cfg, monkeypatch):
    """Out of memory, say: the stage gives up as soon as before, and the photos are described once it works again."""
    some_photos(con, cfg, 30)
    cfg = dataclasses.replace(cfg, llm_workers=1)
    asked = []
    answering(monkeypatch, lambda i: (500, "model requires more system memory"), asked)
    s = describing.describe(con, cfg, show_progress=False)
    plain = asked.pop()  # last of all a plain picture, which it can't do either
    assert plain > 30 and s.gave_up and s.last_error
    assert len(asked) == describing.GIVE_UP_AFTER and asked[-describing.LOOK_BACK:] == [1, 2, 3]
    assert not con.execute("SELECT 1 FROM retry").fetchone()
    assert describing.count_pending(con, cfg.ollama_model) == 30


def test_photos_that_cant_be_described_dont_hold_up_the_rest(con, cfg, library, monkeypatch):
    """The newest photos first: a dozen whose previews are gone are skipped, and the older ones are described."""
    from tests.conftest import write_jpeg
    for i in range(12):
        write_jpeg(library / "new" / f"{i}.jpg", color=(i * 20, 90, 120))
    monkeypatch.setattr(describing, "Ollama", OnlineFake)
    worker.scan(con, cfg)
    worker.ingest(con, cfg, show_progress=False)
    newest = [r[0] for r in con.execute("SELECT sha256 FROM image WHERE error IS NULL ORDER BY id DESC LIMIT 12")]
    for sha in newest:
        cfg.preview_path(sha).unlink()
    s = describing.describe(con, cfg, show_progress=False)
    assert not s.gave_up and s.failed == 12 and s.done > 0
    assert s.last_error is None  # not Ollama's problem: nothing to show on the Status page
    # tried again later, a while longer after each failure, instead of first on the next pass
    assert describing.count_pending(con, OnlineFake(cfg).model) == 0
    assert retry.summary(con) == [{"stage": "describe", "what": retry.STAGES["describe"], "count": 12,
                                   "error": retry.summary(con)[0]["error"]}]
    assert "couldn't be done and are tried again later" in TestClient(webapp.create_app(cfg), client=LAN).get(
        "/status").text
    con.execute("UPDATE retry SET next_at = 0")  # their time has come
    con.commit()
    assert describing.count_pending(con, OnlineFake(cfg).model) == 12
