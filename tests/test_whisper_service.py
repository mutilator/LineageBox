"""The speech-to-text service downloads its models when they are missing, says so in /health, and refuses to
transcribe until they are there. It also hears Home Assistant's voice commands, over Wyoming."""
import asyncio
import hashlib
import json
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest

from whisper_service import engine, wyoming


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "HOME", tmp_path)  # never the real service's folder (it clears its tmp)
    models = tmp_path / "models"
    return engine.Engine(engine.Settings(bin_dir=tmp_path / "bin", model=models / "ggml-base.bin",
                                         vad_model=models / "ggml-silero-v6.2.0.bin"))


def serve(monkeypatch, content=b"m" * 3_000_000, status=200):
    """The two repositories, answering every model with content; returns the addresses asked for."""
    asked = []

    def handler(request):
        asked.append(str(request.url))
        return httpx.Response(status, content=content)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(engine.httpx, "stream", lambda method, url, **kw: client.stream(method, url))
    return asked


def wait_for(done):
    for _ in range(500):
        if done():
            return
        time.sleep(0.01)


def test_models_are_downloaded_when_missing(service, monkeypatch):
    asked = serve(monkeypatch)
    good = hashlib.sha256(b"m" * 3_000_000).hexdigest()
    monkeypatch.setattr(engine, "SHA256", {"ggml-base.bin": good, "ggml-silero-v6.2.0.bin": good})
    assert "missing" in service.health()["error"]
    with pytest.raises(engine.EngineError) as e:
        service.transcribe(b"\0" * 32000, "en")
    assert e.value.status == 503

    service.download_missing()
    wait_for(lambda: service.s.model.exists() and not service.downloading)
    assert service.s.vad_model.stat().st_size == service.s.model.stat().st_size == 3_000_000
    assert asked == [engine.VAD_URL.format(name="ggml-silero-v6.2.0.bin"), engine.MODEL_URL.format(name="ggml-base.bin")]
    assert "/resolve/main/" not in asked[0] + asked[1]  # a fixed commit, never whatever the branch holds now
    assert "downloading" not in service.health() and not list(service.s.model.parent.glob("*.part"))


def test_a_failed_download_is_reported(service, monkeypatch):
    serve(monkeypatch, b"", 404)
    service.download_missing()
    wait_for(lambda: service.download_error)
    assert "could not download ggml-silero-v6.2.0.bin" in service.health()["error"]


def test_a_download_that_isnt_the_file_expected_is_not_used(service, monkeypatch):
    """A file replaced upstream (or on the way) doesn't match its SHA-256: it is thrown away, and /health says why."""
    serve(monkeypatch, b"not the model")
    service.download_missing()
    wait_for(lambda: service.download_error)
    assert "SHA-256" in service.health()["error"] and not service.s.vad_model.exists()
    assert not list(service.s.vad_model.parent.glob("*.part"))


def test_a_model_without_a_checksum_is_not_downloaded(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "HOME", tmp_path)
    asked = serve(monkeypatch)
    good = hashlib.sha256(b"m" * 3_000_000).hexdigest()
    monkeypatch.setattr(engine, "SHA256", {"ggml-silero-v6.2.0.bin": good})
    service = engine.Engine(engine.Settings(bin_dir=tmp_path / "bin", model=tmp_path / "models" / "my-own.bin",
                                            vad_model=tmp_path / "models" / "ggml-silero-v6.2.0.bin"))
    service.download_missing()
    wait_for(lambda: service.download_error)
    assert "my-own.bin is not a model this service can check" in service.health()["error"]
    assert asked == [engine.VAD_URL.format(name="ggml-silero-v6.2.0.bin")]  # the VAD model, which it can


def test_every_default_model_has_a_checksum():
    assert {engine.Settings().model.name, engine.Settings().vad_model.name} <= engine.SHA256.keys()


def test_the_home_network_is_lineageboxs():
    """The service can't import LineageBox, so it has its own copy of the list; they must not drift apart."""
    from lineagebox import config
    from whisper_service import app
    assert app.PRIVATE_NETWORKS == config.PRIVATE_NETWORKS
    assert app._allowed("fd00::5") and app._allowed("192.168.1.20") and not app._allowed("203.0.113.9")


# Home Assistant's voice commands, over Wyoming

class Heard:
    """In place of the engine: keeps what transcribe_command was given and answers with set words (or an error)."""
    def __init__(self, text="turn on the kitchen lights", english_only=False, error=None):
        self.calls, self.text, self.error = [], text, error
        self.english_only, self.version = english_only, "whisper.cpp v1.9.5 (test)"
        self.s = engine.Settings(model=Path("ggml-base.en.bin" if english_only else "ggml-base.bin"))

    def transcribe_command(self, pcm, language):
        self.calls.append((pcm, language))
        if self.error:
            raise self.error
        return self.text


def talk(heard, events, allowed=lambda client: True):
    """Sends events, (type, data, payload) each, to a Wyoming listener in front of `heard`, as Home Assistant's client
    writes them (data after the header line, by data_length) unless data is given as "inline"; returns the answers."""
    async def run():
        server = await wyoming.serve(heard, "127.0.0.1", 0, allowed)
        reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
        for kind, data, payload in events:
            header, body = {"type": kind, "version": "1.12.0"}, b""
            if data and data.pop("inline", False):
                header["data"] = data
            elif data:
                body = json.dumps(data).encode()
                header["data_length"] = len(body)
            if payload:
                header["payload_length"] = len(payload)
            writer.write(json.dumps(header).encode() + b"\n" + body + payload)
        await writer.drain()
        writer.write_eof()
        answers = []
        try:
            while event := await wyoming.read_event(reader):
                answers.append(event)
        except ConnectionError:  # Windows resets a connection closed with events still unread (a refusal)
            pass
        writer.close()
        server.close()
        return answers
    return asyncio.run(asyncio.wait_for(run(), 10))


SPEECH = {"rate": 16000, "width": 2, "channels": 1}


def test_home_assistant_is_told_what_the_service_hears():
    [(kind, data, _)] = talk(Heard(), [("describe", None, b"")])
    assert kind == "info"
    [program] = data["asr"]
    assert program["installed"] and program["models"][0]["installed"]  # else Home Assistant offers no speech-to-text
    assert program["models"][0]["name"] == "ggml-base.bin" and {"en", "de", "yue"} <= set(program["models"][0]["languages"])
    [(_, data, _)] = talk(Heard(english_only=True), [("describe", None, b"")])
    assert data["asr"][0]["models"][0]["languages"] == ["en"]


def test_a_voice_command_is_heard():
    heard = Heard()
    one, two = b"\1\0" * 8000, b"\2\0" * 8000
    answers = talk(heard, [("transcribe", {"language": "en-US", "inline": True}, b""), ("audio-start", SPEECH, b""),
                           ("audio-chunk", SPEECH, one), ("audio-chunk", SPEECH, two), ("audio-stop", None, b"")])
    assert answers == [("transcript", {"text": "turn on the kitchen lights"}, b"")]
    assert heard.calls == [(one + two, "en")]  # its region dropped: Whisper takes the language alone


def test_a_language_whisper_doesnt_know_is_left_to_it():
    assert wyoming.whisper_language("de-DE") == "de" and wyoming.whisper_language("pt_BR") == "pt"
    assert wyoming.whisper_language("xx") == wyoming.whisper_language(None) == "auto"


def test_audio_it_cant_take_is_refused():
    heard = Heard()
    [(kind, data, _)] = talk(heard, [("audio-start", {**SPEECH, "rate": 22050}, b""),
                                     ("audio-chunk", SPEECH, b"\0\0" * 100), ("audio-stop", None, b"")])
    assert kind == "error" and data["code"] == "refused" and "16 kHz" in data["text"]
    assert heard.calls == []


def test_a_command_too_long_is_refused(monkeypatch):
    monkeypatch.setattr(wyoming, "MAX_COMMAND", 1)
    heard = Heard()
    answers = talk(heard, [("audio-start", SPEECH, b"")] + [("audio-chunk", SPEECH, b"\0" * 20000)] * 2)
    assert answers[0][0] == "error" and "over 1 seconds" in answers[0][1]["text"] and heard.calls == []


def test_only_the_home_network_may_use_it():
    heard = Heard()
    [(kind, data, _)] = talk(heard, [("describe", None, b"")], allowed=lambda client: False)
    assert kind == "error" and "home network" in data["text"] and heard.calls == []


def test_the_services_own_trouble_reaches_home_assistant():
    heard = Heard(error=engine.EngineError("busy transcribing a video", 503))
    answers = talk(heard, [("audio-start", SPEECH, b""), ("audio-chunk", SPEECH, b"\0\0" * 8000), ("audio-stop", None, b"")])
    assert answers == [("error", {"text": "busy transcribing a video", "code": "unavailable"}, b"")]


def test_what_isnt_wyoming_is_hung_up_on():
    async def run():
        server = await wyoming.serve(Heard(), "127.0.0.1", 0, lambda client: True)
        reader, writer = await asyncio.open_connection("127.0.0.1", server.sockets[0].getsockname()[1])
        writer.write(b"GET / HTTP/1.1\r\n\r\n")
        await writer.drain()
        answer = await reader.read()
        writer.close()
        server.close()
        return answer
    assert asyncio.run(asyncio.wait_for(run(), 10)) == b""


@pytest.fixture
def ready(service):
    """The service with its programs and models in place, and Whisper itself replaced: what it was asked is kept."""
    for p in (service.server_exe, service.vad_exe, service.s.model, service.s.vad_model):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")
    service.asked = []

    def region(pcm, start, end, language):
        service.asked.append((len(pcm), start, end, language))
        return [{"text": "Turn on"}, {"text": ""}, {"text": "the lights."}], "en"

    def no_voice_detection(pcm):
        raise AssertionError("a voice command goes to Whisper without voice detection")

    service._ensure_running = lambda: None
    service._transcribe_region = region
    service._find_speech = no_voice_detection
    return service


def test_a_command_goes_to_whisper_whole(ready):
    assert ready.transcribe_command(b"\0\0" * 24000, "de") == "Turn on the lights."
    assert ready.asked == [(48000, 0.0, 1.5, "de")]
    assert ready.transcribe_command(b"\0\0" * 100, "de") == ""  # under a tenth of a second: nothing was said
    assert len(ready.asked) == 1


def test_a_tape_nobody_waits_for_any_more_is_left(ready, capsys):
    """Whoever sent it hung up (it waited as long as it would): the rest isn't transcribed, for nobody, while the next
    video waits for its turn."""
    from whisper_service import app
    ready._find_speech = lambda pcm: [(n * 10.0, n * 10.0 + 5) for n in range(20)]
    hung_up, answers = threading.Event(), []
    region = ready._transcribe_region

    def slow(*args):
        if len(ready.asked) == 2:
            hung_up.set()
            time.sleep(0.5)  # time for the service to hear of it
        return region(*args)

    ready._transcribe_region = slow
    site = app.create_app(ready)
    body = [{"type": "http.request", "body": engine.wav_file(bytes(32000 * 200)), "more_body": False}]

    async def receive():
        if body:
            return body.pop()
        while not hung_up.is_set():
            await asyncio.sleep(0.01)
        return {"type": "http.disconnect"}

    async def send(message):
        answers.append(message)

    asyncio.run(site({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
                      "path": "/transcribe", "raw_path": b"/transcribe", "query_string": b"language=en",
                      "root_path": "", "scheme": "http", "headers": [], "client": ("127.0.0.1", 1),
                      "server": ("127.0.0.1", 9300)}, receive, send))
    assert len(ready.asked) == 3 and "hung up" in capsys.readouterr().out and not ready.lock.locked()


def test_an_english_only_model_hears_english(ready):
    ready.english_only = True
    ready.transcribe_command(b"\0\0" * 24000, "auto")
    assert ready.asked[0][3] == "en"


def test_a_command_waits_only_so_long_for_a_video(ready, monkeypatch):
    monkeypatch.setattr(engine, "COMMAND_WAIT", 0.05)
    with ready.lock:  # a video being transcribed
        with pytest.raises(engine.EngineError) as e:
            ready.transcribe_command(b"\0\0" * 24000, "en")
    assert e.value.status == 503 and "busy" in str(e.value) and ready.asked == []
    done = threading.Event()
    threading.Thread(target=lambda: (ready.transcribe_command(b"\0\0" * 24000, "en"), done.set())).start()
    assert done.wait(5) and not ready.lock.locked()


def test_a_command_needs_the_models(service):
    with pytest.raises(engine.EngineError) as e:
        service.transcribe_command(b"\0\0" * 24000, "en")
    assert e.value.status == 503 and "missing" in str(e.value)


# Where whisper-server runs, and for how long

class Running:
    """In place of whisper-server's process: running until it is terminated."""
    code = None

    def poll(self):
        return self.code

    def terminate(self):
        self.code = 0

    def wait(self, timeout=None):
        return self.code


CARD = engine.Card("GPU-aaaa", "Example 12 GB", 300)  # free: far under the 1600 MB that auto wants


def make(tmp_path, monkeypatch, **settings):
    monkeypatch.setattr(engine, "HOME", tmp_path)
    monkeypatch.setattr(engine, "gpu_card", lambda which="": CARD)
    return engine.Engine(engine.Settings(bin_dir=tmp_path / "bin", **settings))


def test_device_gpu_takes_the_gpu_however_full_it_is(tmp_path, monkeypatch):
    assert make(tmp_path, monkeypatch)._pick_device() == ("cpu", CARD)
    assert make(tmp_path, monkeypatch, device="gpu")._pick_device() == ("gpu", CARD)


def two_cards(monkeypatch):
    """nvidia-smi on a machine with two cards, the second with room."""
    cards = {"0": "GPU-aaaa, Example 12 GB, 12000, 12282", "1": "GPU-bbbb, Example 16 GB, 1000, 16311"}

    def run(args, **kw):
        which = args[args.index("-i") + 1] if "-i" in args else None
        lines = [line for n, line in cards.items() if which in (None, n, line.split(",")[0])]
        return subprocess.CompletedProcess(args, 0, stdout="\n".join(lines) or "No devices were found")

    monkeypatch.setattr(engine.subprocess, "run", run)
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)


def stand_in(tmp_path, monkeypatch, answer=lambda request: httpx.Response(200), says="", **settings):
    """The service with whisper-server replaced: `answer` takes what it is asked and `says` goes in its log. Returns the
    service and, for each whisper-server started, the CUDA_VISIBLE_DEVICES it was given (None: left as it was)."""
    started = []

    class Started(Running):
        def __init__(self, args, env=None, stdout=None, **kw):
            started.append((env or {}).get("CUDA_VISIBLE_DEVICES"))
            stdout.write(says)
            stdout.flush()

    monkeypatch.setattr(engine, "HOME", tmp_path)
    monkeypatch.setattr(engine.subprocess, "Popen", Started)
    monkeypatch.setattr(engine, "kill_on_close_job", lambda: None)
    service = engine.Engine(engine.Settings(bin_dir=tmp_path / "bin", **settings))
    service.http = httpx.Client(transport=httpx.MockTransport(answer))
    return service, started


def test_the_card_asked_for_is_the_one_measured_and_used(tmp_path, monkeypatch):
    two_cards(monkeypatch)
    for which in ("1", "GPU-bbbb"):  # auto: the first card is full, the one asked for isn't
        service, started = stand_in(tmp_path, monkeypatch, gpu=which)
        service._ensure_running()
        assert service.device == "gpu" and started == ["GPU-bbbb"]  # by UUID: CUDA may number them otherwise
        service._stop("done")


def test_with_no_card_asked_for_the_one_with_the_most_room_is_used(tmp_path, monkeypatch):
    """The one measured is the one whisper-server is given, and a full first card doesn't leave it to the processor."""
    two_cards(monkeypatch)
    service, started = stand_in(tmp_path, monkeypatch)
    service._ensure_running()
    assert service.device == "gpu" and started == ["GPU-bbbb"]
    service._stop("done")

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "GPU-aaaa")  # set by hand: that card, which is full
    service, started = stand_in(tmp_path, monkeypatch)
    service._ensure_running()
    assert service.device == "cpu" and started == ["-1"]
    service._stop("done")
    service, started = stand_in(tmp_path, monkeypatch, device="gpu")
    service._ensure_running()
    assert service.device == "gpu" and started == [None]  # and never another in its place


def test_whisper_that_finds_no_gpu_says_it_is_on_the_processor(tmp_path, monkeypatch, capsys):
    """A processor-only build, or a graphics driver that isn't working: whisper-server starts all the same."""
    monkeypatch.setattr(engine, "gpu_card", lambda which="": None)
    service, started = stand_in(tmp_path, monkeypatch, device="gpu",
                                says="whisper_backend_init_gpu: device 0: CPU (type: 0)\n"
                                     "whisper_backend_init_gpu: no GPU found\n")
    assert service.health()["device"] == "cpu"  # nothing has shown there to be one
    service._ensure_running()
    assert service.health()["device"] == "cpu" and "found no GPU" in capsys.readouterr().out
    service._ensure_running()
    assert len(started) == 1  # not started again at every request, only to find none again
    service.no_gpu_until = time.monotonic()  # some time later the driver may be working
    service._ensure_running()
    assert len(started) == 2


def test_another_makers_card_is_used_with_device_gpu(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "gpu_card", lambda which="": None)  # nvidia-smi knows nothing of it
    service, _ = stand_in(tmp_path, monkeypatch, device="gpu", says="whisper_backend_init_gpu: using Vulkan0 backend\n")
    service._ensure_running()
    assert service.health()["device"] == "gpu"
    service._stop("idle")
    assert service.health()["device"] == "gpu"


def test_whisper_that_only_answers_with_errors_is_started_afresh(tmp_path, monkeypatch):
    """After the graphics driver was reset, say. With idle_minutes 0 nothing else would ever stop it."""
    bad = 1
    waited = []

    def answer(request):
        if request.url.path == "/health":
            return httpx.Response(200)
        waited.append(request.extensions["timeout"]["read"])
        if len(started) <= bad:
            return httpx.Response(500, json={"error": "failed to process audio"})
        return httpx.Response(200, json={"language": "en", "segments": [{"start": 0, "end": 1, "text": " Turn on"}]})

    two_cards(monkeypatch)
    service, started = stand_in(tmp_path, monkeypatch, answer, device="gpu", idle_minutes=0)
    service._check_ready = lambda: None
    assert service.transcribe_command(b"\0\0" * 24000, "en") == "Turn on" and len(started) == 2
    assert max(waited) < 120  # one that hangs holds up the next command a minute, not an hour
    bad = 10
    service._stop("the next one is no better")
    with pytest.raises(engine.EngineError) as e:
        service.transcribe_command(b"\0\0" * 24000, "en")
    assert e.value.status == 502 and "failed to process audio" in str(e.value) and len(started) == 4
    assert service.proc is None and not service.lock.locked()


def test_whisper_that_wont_stop_is_ended(service):
    class Stuck(Running):
        def terminate(self):
            pass

        def wait(self, timeout=None):
            if self.code is None:
                raise subprocess.TimeoutExpired("whisper-server", timeout)

        def kill(self):
            self.code = -9

    service.proc = stuck = Stuck()
    service._stop("it did not answer")
    assert service.proc is None and stuck.code == -9


def test_a_missing_card_leaves_it_to_the_cpu_not_to_another_card(tmp_path, monkeypatch, capsys):
    two_cards(monkeypatch)
    monkeypatch.setattr(engine, "HOME", tmp_path)
    service = engine.Engine(engine.Settings(bin_dir=tmp_path / "bin", device="gpu", gpu="GPU-cccc"))
    started = []
    service._start = lambda device, card: started.append((device, card))
    service._ensure_running()
    assert started == [("cpu", None)] and "no NVIDIA card GPU-cccc" in capsys.readouterr().out


def test_a_gpu_that_cant_take_it_leaves_that_request_to_the_cpu(tmp_path, monkeypatch):
    service = make(tmp_path, monkeypatch, device="gpu")
    started = []

    def start(device, card):
        started.append(device)
        if device == "gpu":
            raise engine.EngineError("whisper-server exited with code 3 while loading", 503)
        service.proc, service.device = Running(), device

    service._start = start
    service._ensure_running()
    assert started == ["gpu", "cpu"] and service.device == "cpu"
    service._ensure_running()  # the next request tries the GPU again
    assert started == ["gpu", "cpu", "gpu", "cpu"]


def test_idle_minutes_0_never_stops_whisper(tmp_path, monkeypatch):
    for minutes, stopped in ((0, False), (10, True)):
        service = make(tmp_path, monkeypatch, idle_minutes=minutes)
        service.proc, service.last_used = Running(), time.monotonic() - 24 * 3600  # unused for a day
        service._stop_if_idle()
        assert (service.proc is None) == stopped


def test_preload_starts_whisper_with_the_service(service):
    started = threading.Event()
    service._ensure_running = started.set
    service.preload()
    assert not started.wait(0.5)  # its models are missing: the first request loads it, once they are there
    for p in (service.server_exe, service.vad_exe, service.s.model, service.s.vad_model):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")
    service.preload()
    assert started.wait(5)
    wait_for(lambda: not service.lock.locked())
    assert not service.lock.locked()


def test_a_failed_preload_is_logged_not_raised(service, capsys):
    for p in (service.server_exe, service.vad_exe, service.s.model, service.s.vad_model):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")

    def fail():
        raise engine.EngineError("whisper-server did not finish loading in 3 minutes", 503)

    service._ensure_running = fail
    service.preload()
    out = []
    wait_for(lambda: out.append(capsys.readouterr().out) or "could not preload" in "".join(out))
    assert "could not preload whisper-server: whisper-server did not finish loading" in "".join(out)
    wait_for(lambda: not service.lock.locked())
    assert not service.lock.locked()
