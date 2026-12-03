"""Home Assistant's voice assistant, over the Wyoming protocol (its "Wyoming Protocol" integration): the same Whisper
as the catalog's videos, for short spoken commands. Off unless --wyoming-port is given (10300 is the usual port).

Wyoming is a TCP connection carrying events: each is a line of JSON (its type, and the lengths of what follows), then
optionally more JSON (data_length bytes, merged into its data) and a binary payload (payload_length bytes). Home
Assistant connects and sends describe, answered with info (what this service can do), or transcribe, audio-start,
audio-chunk..., audio-stop, answered with transcript. It is written out here, rather than taken from the wyoming
package, so the service needs nothing new installed.
"""
import asyncio
import json
import re

from whisper_service.engine import BYTES_PER_SECOND, RATE, Engine, EngineError, log

VERSION = "1.8.0"           # the protocol version written in each event's header; clients don't check it
MAX_COMMAND = 60            # seconds of audio: a command is a few seconds, longer is a microphone left open
MAX_LINE = 64 * 2**10       # bytes in an event's header line
MAX_PART = 2**20            # bytes in an event's data or payload
IDLE = 30                   # seconds without an event before the connection is closed

# The languages Whisper knows (whisper.cpp's list). An English-only model (.en) offers only "en".
LANGUAGES = (
    "en zh de es ru ko fr ja pt tr pl ca nl ar sv it id hi fi vi he uk el ms cs ro da hu ta no th ur hr bg lt la mi ml "
    "cy sk te fa lv bn sr az sl kn et mk br eu is hy ne mn bs kk sq sw gl mr pa si km sn yo so af oc ka be tg sd gu am "
    "yi lo uz fo ht ps tk nn mt sa lb my bo tl mg as tt haw ln ha ba jw su yue").split()


class Refused(Exception):
    """Something this service won't do: the client is told why in an error event, then the connection ends."""


async def serve(engine: Engine, host: str, port: int, allowed) -> asyncio.Server:
    """Listen for Home Assistant; allowed(address) says which clients may use it (the home network, as for HTTP)."""
    return await asyncio.start_server(lambda r, w: _connection(engine, allowed, r, w), host, port, limit=MAX_LINE)


def info(engine: Engine) -> dict:
    """What describe is answered with: one speech-to-text program, with its model and the languages it hears."""
    whisper = {"name": "OpenAI Whisper", "url": "https://github.com/openai/whisper"}
    return {
        "asr": [{
            "name": "LineageBox Whisper",
            "attribution": {"name": "LineageBox", "url": "https://github.com/mutilator/LineageBox"},
            # installed: it downloads a missing model itself, and answers with an error until it has it
            "installed": True,
            "description": f"Speech to text with {engine.version}",
            "version": None,
            "models": [{"name": engine.s.model.name, "attribution": whisper, "installed": True,
                        "description": engine.s.model.name, "version": None,
                        "languages": ["en"] if engine.english_only else list(LANGUAGES)}],
            "supports_transcript_streaming": False,
        }],
        "tts": [], "handle": [], "intent": [], "wake": [], "mic": [], "snd": [],
    }


def whisper_language(language) -> str:
    """Home Assistant's language ("en", or "en-US") as Whisper's code; auto when it sends none Whisper knows."""
    code = re.split(r"[-_]", str(language or "").strip().lower())[0]
    return code if code in LANGUAGES else "auto"


async def read_event(reader: asyncio.StreamReader) -> tuple[str, dict, bytes] | None:
    """The next event as (type, data, payload), or None when the client has closed the connection."""
    line = await reader.readline()  # ValueError past MAX_LINE
    if not line:
        return None
    header = json.loads(line)
    if not isinstance(header, dict) or not isinstance(header.get("type"), str):
        raise ValueError("not a Wyoming event")
    data = header.get("data") or {}
    if header.get("data_length"):
        data = {**data, **json.loads(await _read_part(reader, header["data_length"]))}
    if not isinstance(data, dict):
        raise ValueError("an event's data is not a JSON object")
    payload = await _read_part(reader, header["payload_length"]) if header.get("payload_length") else b""
    return header["type"], data, payload


async def write_event(writer: asyncio.StreamWriter, kind: str, data: dict | None = None) -> None:
    header: dict = {"type": kind, "version": VERSION}
    body = json.dumps(data, ensure_ascii=False).encode() if data else b""
    if body:
        header["data_length"] = len(body)
    writer.write(json.dumps(header).encode() + b"\n" + body)
    await writer.drain()


async def _read_part(reader: asyncio.StreamReader, length) -> bytes:
    if not isinstance(length, int) or not 0 < length <= MAX_PART:
        raise ValueError(f"an event part of {length!r} bytes")
    return await reader.readexactly(length)


def _check_format(data: dict) -> None:
    """Home Assistant sends what the Whisper models take, 16 kHz mono 16-bit; anything else would need converting."""
    got = (data.get("rate"), data.get("width"), data.get("channels"))
    if got != (RATE, 2, 1):
        raise Refused(f"expected 16 kHz mono 16-bit audio, got rate {got[0]}, width {got[1]}, channels {got[2]}")


async def _connection(engine: Engine, allowed, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    peer = writer.get_extra_info("peername")
    client = peer[0] if peer else ""
    language, audio = "auto", bytearray()
    try:
        if not allowed(client):
            raise Refused("only available on the home network")
        while event := await asyncio.wait_for(read_event(reader), IDLE):
            kind, data, payload = event
            if kind == "describe":
                await write_event(writer, "info", info(engine))
            elif kind == "ping":
                await write_event(writer, "pong", {"text": data.get("text")})
            elif kind == "transcribe":
                language, audio = whisper_language(data.get("language")), bytearray()
            elif kind == "audio-start":
                _check_format(data)
                audio = bytearray()
            elif kind == "audio-chunk":
                _check_format(data)
                audio += payload
                if len(audio) > MAX_COMMAND * BYTES_PER_SECOND:
                    raise Refused(f"the command is over {MAX_COMMAND} seconds long")
            elif kind == "audio-stop":
                text = await asyncio.to_thread(engine.transcribe_command, bytes(audio), language)
                await write_event(writer, "transcript", {"text": text})
                audio = bytearray()
            # anything else (select-program, ...) asks for what this service doesn't do: passed over
    except Refused as e:
        log(f"Wyoming: refused {client}: {e}")
        await _say_error(writer, str(e), "refused")
    except EngineError as e:
        log(f"Wyoming: {e}")
        await _say_error(writer, str(e), "unavailable" if e.status == 503 else "failed")
    except (TimeoutError, EOFError, ValueError, ConnectionError):
        pass  # the client went quiet, hung up, or sent what isn't Wyoming: nothing more to say to it
    finally:
        writer.close()


async def _say_error(writer: asyncio.StreamWriter, text: str, code: str) -> None:
    try:
        await write_event(writer, "error", {"text": text, "code": code})
    except ConnectionError:
        pass
