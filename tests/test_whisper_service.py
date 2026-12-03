"""The speech-to-text service downloads its models when they are missing, says so in /health, and refuses to
transcribe until they are there. It also hears Home Assistant's voice commands, over Wyoming."""
import asyncio
import hashlib
import json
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
