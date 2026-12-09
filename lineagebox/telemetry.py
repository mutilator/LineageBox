"""Usage reports: once a day, counts and yes-or-no answers about this LineageBox, sent to LineageBox's project
(telemetry.lineagebox.com, `[telemetry] url`), so that it can see how many there are, what is used and what goes wrong.

What a report holds is in docs/telemetry.md, field by field (tests/test_telemetry.py checks that every field is
there). The rules it keeps:
- Nothing about the family: no names, faces, photos, descriptions, tags, places, dates, paths or folder names, host
  names, addresses, emails, error messages, nor any setting typed as free text. Numbers that would tell a library
  apart are sent as ranges ("10k-50k"), AI models' names only when they are one of the public models (MODEL_FAMILIES),
  and errors as their kind and the line of LineageBox's code they came from.
- An admin chooses, part by part (SECTIONS, Settings → Usage reports): every part but country is ticked to begin
  with, and nothing is sent until an admin has saved the choices once (SEEN_KEY). With every part unticked, or
  `[telemetry] enabled = false`, nothing is sent at all. A demo never sends.
- Each report says which version sent it, and a random number that stands for this LineageBox (INSTALL_KEY, made
  here from nothing about it), so that each is counted once. "Delete what was sent" asks the service to delete its
  reports and makes a new number.
- The service may answer 410 (Gone): then no report is sent again (STOPPED_KEY), so that a service that closes, or
  a version it no longer wants to hear from, is left alone.

The service itself is telemetry_service/ (`lineagebox telemetry serve`).
"""
import json
import os
import platform
import re
import secrets
import sqlite3
import sys
import traceback
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from lineagebox import __version__, clock, errors, settings, updates
from lineagebox.catalog import VISIBLE
from lineagebox.config import TELEMETRY_SECTIONS, Config
from lineagebox.llm import Ollama

SCHEMA = 1
SECTIONS = TELEMETRY_SECTIONS
INSTALL_KEY = "telemetry_install"  # settings: the random number that stands for this LineageBox
SEEN_KEY = "telemetry_seen"        # settings: when an admin first saved the choices; nothing is sent before
LAST_KEY = "telemetry_last"        # settings: {"tried_at", "sent_at", "report", "problem", "version"}
ERRORS_KEY = "telemetry_errors"    # settings: {"stage|error|at": times} since the last report sent
STOPPED_KEY = "telemetry_stopped"  # settings: {"at", "detail"}: the service asked for no more reports
EVERY = timedelta(hours=20)        # once a day, give or take when the worker passes by
MOST_ERRORS = 20                   # kinds of error in one report
PACKAGE = Path(__file__).resolve().parent

# What each part may hold, field by field: the service keeps these and nothing else (telemetry_service/server.py),
# and docs/telemetry.md describes each one. Kinds: bool, int, range (one of the scales below), word (a short
# code: a version, an architecture, a model's name), ranges ({word: range}), words (a list of them), errors.
FIELDS = {
    "setup": {"docker": "bool", "arch": "word", "os": "word", "python": "word", "catalog": "int"},
    "library": {"photos": "range", "videos": "range", "recordings": "range", "papers": "range", "people": "range",
                "tree": "range", "faces_named": "range", "storage": "range"},
    "features": {"accounts": "bool", "members": "range", "passkeys": "bool", "google": "bool", "google_relay": "bool",
                 "free_address": "bool", "https": "bool", "describe": "bool", "transcribe": "bool", "faces": "bool",
                 "meaning": "bool", "places": "bool", "sidecars": "bool", "imports": "bool", "photo_backs": "bool",
                 "backups": "bool", "update_check": "bool", "updater": "bool", "apps": "range", "frames": "range",
                 "language": "word"},
    "ai": {"model": "word", "read_model": "word", "embed_model": "word", "described_last_day": "range",
           "graphics_card": "word"},
    "computer": {"cores": "int", "memory": "range"},
    "problems": {"retry": "ranges", "damaged": "range", "services": "words", "errors": "errors"},
    "updates": {"from": "word", "updater": "word"},
    "country": {},
}
assert set(FIELDS) == set(SECTIONS)

RANGES = ((0, "0"), (1, "1-9"), (10, "10-99"), (100, "100-999"), (1_000, "1k-10k"), (10_000, "10k-50k"),
          (50_000, "50k-100k"), (100_000, "100k-250k"), (250_000, "250k-500k"), (500_000, "500k-1M"),
          (1_000_000, "1M+"))
MEMORY = ((0, "under 2GB"), (2, "2-4GB"), (4, "4-8GB"), (8, "8-16GB"), (16, "16-32GB"), (32, "32-64GB"),
          (64, "64GB+"))
STORAGE = ((0, "under 10GB"), (10, "10-100GB"), (100, "100-500GB"), (500, "500GB-1TB"), (1000, "1-2TB"),
           (2000, "2-5TB"), (5000, "5-10TB"), (10_000, "10TB+"))
# A family's people: dozens in the photos, hundreds to a few thousand once a family tree comes in, so the steps are
# finer under 10,000 (where nearly every library is) and there are none above it
PEOPLE = ((0, "0"), (1, "1-9"), (10, "10-24"), (25, "25-49"), (50, "50-99"), (100, "100-249"), (250, "250-499"),
          (500, "500-999"), (1_000, "1k-2.5k"), (2_500, "2.5k-5k"), (5_000, "5k-10k"), (10_000, "10k+"))
MEMBERS = ((0, "0"), (1, "1"), (2, "2-4"), (5, "5-9"), (10, "10-24"), (25, "25-49"), (50, "50+"))  # family accounts
RANGE_LABELS = frozenset(label for scale in (RANGES, MEMORY, STORAGE, PEOPLE, MEMBERS) for _, label in scale)

# Public models people describe photos, read papers and search by meaning with (Ollama's library): a name sent as
# it is only when it is one of these, with a size tag such as 4b or 12b-it-qat; any other is "other", as a model of
# one's own may be named after anything.
MODEL_FAMILIES = re.compile(
    r"qwen\d+(\.\d+)?(-?vl)?|gemma\d+n?|ministral-\d+|mistral-small\d*(\.\d+)?|llava(-llama3|-phi3)?|"
    r"llama\d+(\.\d+)?(-vision)?|minicpm-v\d*(\.\d+)?|moondream\d*|granite\d+(\.\d+)?-vision|phi\d+(\.\d+)?|"
    r"nomic-embed-text(-v\d+(\.\d+)?)?|mxbai-embed-large|all-minilm|bge-m3|bge-large|snowflake-arctic-embed\d*|"
    r"embeddinggemma|qwen\d+-embedding")
MODEL_TAGS = re.compile(r"latest|\d+(\.\d+)?[bm]([-_.][a-z0-9_]+)*")
WORD = re.compile(r"[a-z0-9][a-z0-9._:+-]{0,39}")
ERROR_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,59}")
# a line of LineageBox's own code: a file of the package or of one of its folders, never a path elsewhere
CODE_LINE = re.compile(r"((migrations|names|setup|telemetry_service|web|web/routes)/)?[a-z0-9_]{1,40}\.py:\d{1,6}")
STAGE = re.compile(r"[a-z][a-z0-9 -]{0,39}")


class Problem(errors.Problem):
    """The service couldn't do what was asked; the message is shown."""


def about(n: int | float, scale=RANGES) -> str:
    """A number as the range it is in: 23,140 photos are "10k-50k"."""
    found = scale[0][1]
    for low, label in scale:
        if n >= low:
            found = label
    return found


def model_name(name: str) -> str:
    """An AI model's name as a report gives it: one of the public models with its size, or "other"; "" for none."""
    name = (name or "").strip().lower()
    if not name:
        return ""
    family, _, tag = name.partition(":")
    if not MODEL_FAMILIES.fullmatch(family):
        return "other"
    return f"{family}:{tag}" if tag and MODEL_TAGS.fullmatch(tag) else family


# ---- whether to send --------------------------------------------------------------------------------------------

def offered(cfg: Config) -> bool:
    """Whether this LineageBox sends usage reports at all, if an admin lets it: not in a demo, nor when the config
    switches them off."""
    return cfg.telemetry_enabled and bool(cfg.telemetry_url.strip()) and not cfg.demo_enabled


def waiting_choice(con: sqlite3.Connection, cfg: Config) -> bool:
    """Whether admins are asked to choose what to send (a link in the menu): nothing is sent until one has."""
    return offered(cfg) and not settings.get(con, SEEN_KEY) and not settings.get(con, STOPPED_KEY)


def ready(con: sqlite3.Connection, cfg: Config) -> bool:
    return (offered(cfg) and bool(cfg.telemetry_send) and bool(settings.get(con, SEEN_KEY))
            and not settings.get(con, STOPPED_KEY))


def due(con: sqlite3.Connection, cfg: Config) -> bool:
    """Whether the worker sends one now: allowed, and none tried for a day."""
    if not ready(con, cfg):
        return False
    tried = (settings.get(con, LAST_KEY) or {}).get("tried_at")
    return not tried or datetime.now() - datetime.fromisoformat(tried) >= EVERY


def choose(con: sqlite3.Connection, cfg: Config, sections) -> Config:
    """An admin's choices, from Settings → Usage reports: saved, and from now on reports may be sent."""
    now = settings.save(con, cfg, {"telemetry_send": sections})
    if not settings.get(con, SEEN_KEY):
        settings.put(con, SEEN_KEY, clock.now())
    return now


# ---- what a report holds ----------------------------------------------------------------------------------------

def install_id(con: sqlite3.Connection, make: bool = True) -> str:
    """The random number that stands for this LineageBox; made the first time a report is sent ("" until then, if
    make is False)."""
    found = settings.get(con, INSTALL_KEY)
    if not found and make:
        found = secrets.token_hex(16)
        settings.put(con, INSTALL_KEY, found)
    return found or ""


def build(con: sqlite3.Connection, cfg: Config, make_id: bool = True, ollama: Ollama | None = None,
          ask_ollama: bool = True) -> dict:
    """The report that would be sent now, with the parts ticked in cfg.telemetry_send. ask_ollama False leaves out
    what Ollama is asked (a page shouldn't wait on a sleeping PC)."""
    makers = {"setup": _setup, "library": _library, "features": _features,
              "ai": lambda c, f: _ai(c, f, ollama, ask_ollama),
              "computer": _computer, "problems": _problems, "updates": _updates, "country": lambda c, f: {}}
    sections = {name: makers[name](con, cfg) for name in SECTIONS if name in cfg.telemetry_send}
    return {"schema": SCHEMA, "install": install_id(con, make_id), "version": __version__, "sections": sections}


def _one(con: sqlite3.Connection, sql: str, *args) -> int:
    return con.execute(sql, args).fetchone()[0] or 0


def _setup(con: sqlite3.Connection, cfg: Config) -> dict:
    machine = platform.machine().lower()
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(
        machine, "arm" if machine.startswith("arm") else "other")
    system = {"linux": "linux", "windows": "windows", "darwin": "macos"}.get(platform.system().lower(), "other")
    return {"docker": Path("/.dockerenv").exists(), "arch": arch, "os": system,
            "python": f"{sys.version_info.major}.{sys.version_info.minor}",
            "catalog": _one(con, "PRAGMA user_version")}


def _library(con: sqlite3.Connection, cfg: Config) -> dict:
    media = dict(con.execute(f"SELECT i.media, count(*) FROM image i WHERE {VISIBLE} GROUP BY i.media").fetchall())
    in_tree = _one(con, """SELECT count(*) FROM person p WHERE EXISTS (SELECT 1 FROM parent WHERE child_id = p.id
                           OR parent_id = p.id) OR EXISTS (SELECT 1 FROM partner WHERE a = p.id OR b = p.id)""")
    stored = _one(con, "SELECT sum(size) FROM file WHERE NOT missing")
    return {"photos": about(media.get("photo", 0)), "videos": about(media.get("video", 0)),
            "recordings": about(media.get("audio", 0)), "papers": about(media.get("document", 0)),
            "people": about(_one(con, "SELECT count(*) FROM person"), PEOPLE), "tree": about(in_tree, PEOPLE),
            "faces_named": about(_one(con, "SELECT count(*) FROM face WHERE person_id IS NOT NULL")),
            "storage": about(stored / 1e9, STORAGE)}


def _features(con: sqlite3.Connection, cfg: Config) -> dict:
    free = settings.get(con, "address") or {}
    has_free = bool(free.get("host")) and not free.get("released_at")
    updater = updates.updater_state(cfg)
    return {
        "accounts": cfg.accounts_enabled,
        "members": about(_one(con, "SELECT count(*) FROM account WHERE role = 'member' AND disabled_at IS NULL"),
                         MEMBERS),
        "passkeys": _one(con, "SELECT count(*) FROM passkey") > 0,
        "google": bool(cfg.google_client_id), "google_relay": cfg.google_relay, "free_address": has_free,
        "https": bool(cfg.tls_cert) or (has_free and bool(free.get("cert"))),
        "describe": cfg.describe_enabled, "transcribe": cfg.transcribe_enabled and bool(cfg.whisper_url),
        "faces": cfg.faces_enabled, "meaning": bool(cfg.ollama_embed_model), "places": cfg.places_lookup,
        "sidecars": cfg.sidecars_enabled, "imports": cfg.import_enabled, "photo_backs": cfg.photo_backs,
        "backups": cfg.backup_enabled, "update_check": cfg.update_check,
        "updater": bool(updater and updater.get("alive")),
        "apps": about(_one(con, "SELECT count(*) FROM api_grant")),
        "frames": about(_one(con, "SELECT count(*) FROM device_link WHERE revoked_at IS NULL")),
        "language": language if WORD.fullmatch(language := cfg.language.lower().replace("_", "-")) else "en",
    }


def _ai(con: sqlite3.Connection, cfg: Config, ollama: Ollama | None, ask: bool = True) -> dict:
    since = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
    out = {"model": model_name(cfg.ollama_model) if cfg.describe_enabled else "",
           "read_model": model_name(cfg.ollama_read_model) or ("same" if cfg.describe_enabled else ""),
           "embed_model": model_name(cfg.ollama_embed_model),
           "described_last_day": about(_one(con, "SELECT count(*) FROM analysis WHERE created_at >= ?", since))}
    if cfg.describe_enabled and ask:
        card = (ollama or Ollama(cfg, timeout=5)).graphics_card()
        if card:
            out["graphics_card"] = card
    return out


def _computer(con: sqlite3.Connection, cfg: Config) -> dict:
    out = {"cores": os.cpu_count() or 0}
    try:
        memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    except (AttributeError, ValueError, OSError):  # Windows has no sysconf
        memory = None
    if memory:
        out["memory"] = about(memory, MEMORY)
    return out


def _problems(con: sqlite3.Connection, cfg: Config) -> dict:
    retry = {stage: about(n) for stage, n in con.execute("SELECT stage, count(*) FROM retry GROUP BY stage")
             if STAGE.fullmatch(stage or "")}
    damaged = _one(con, "SELECT count(*) FROM file WHERE damage IS NOT NULL AND NOT missing")
    found = sorted((settings.get(con, ERRORS_KEY) or {}).items(), key=lambda kv: -kv[1])[:MOST_ERRORS]
    errors_seen = []
    for key, times in found:
        stage, error, at = key.split("|", 2)
        errors_seen.append({"stage": stage, "error": error, "at": at, "count": about(times)})
    return {"retry": retry, "damaged": about(damaged), "services": sorted(settings.problems(con)),
            "errors": errors_seen}


def _updates(con: sqlite3.Connection, cfg: Config) -> dict:
    """Whether LineageBox was updated since the last report, from which version, and how the updater's last try went
    if it was since then."""
    last = settings.get(con, LAST_KEY) or {}
    out = {}
    if last.get("version") and last["version"] != __version__ and WORD.fullmatch(last["version"].lower()):
        out["from"] = last["version"]
    state = updates.updater_state(cfg) or {}
    if state.get("state") in ("done", "failed") and state.get("at", "") > last.get("updater_at", ""):
        out["updater"] = state["state"]
    return out


# ---- errors, as they happen ---------------------------------------------------------------------------------------

def note_error(con: sqlite3.Connection, cfg: Config, stage: str, exc: BaseException) -> None:
    """A worker stage that failed, kept for the next report as its stage, the kind of error and the line of
    LineageBox's code it came from: never its message, which can hold a path or a name. Only when problems are sent."""
    if not (ready(con, cfg) and "problems" in cfg.telemetry_send):
        return
    at = ""
    for frame in traceback.extract_tb(exc.__traceback__):
        try:
            where = Path(frame.filename).resolve().relative_to(PACKAGE).as_posix()
        except ValueError:
            continue  # a library's own code
        at = f"{where}:{frame.lineno}"
    kind = type(exc).__name__
    stage = re.sub(r"[^a-z0-9 -]", "", stage.lower())  # "XMP sidecars", "other apps' names": the worker's own words
    if not (STAGE.fullmatch(stage) and ERROR_NAME.fullmatch(kind)) or (at and not CODE_LINE.fullmatch(at)):
        return
    seen = settings.get(con, ERRORS_KEY) or {}
    key = f"{stage}|{kind}|{at}"
    if key in seen or len(seen) < 50:
        seen[key] = seen.get(key, 0) + 1
        settings.put(con, ERRORS_KEY, seen)


# ---- sending ------------------------------------------------------------------------------------------------------

def send(con: sqlite3.Connection, cfg: Config, http: httpx.Client | None = None) -> dict:
    """Send today's report; keeps what was sent (or why it couldn't be) for Settings → Usage reports."""
    report = build(con, cfg)
    last = settings.get(con, LAST_KEY) or {}
    tried = {**last, "tried_at": datetime.now().isoformat(timespec="seconds")}
    try:
        r = (http or httpx).post(f"{cfg.telemetry_url.rstrip('/')}/v1/report", json=report, timeout=15,
                                 headers={"User-Agent": f"LineageBox/{__version__} (usage report)"})
    except httpx.HTTPError as e:
        settings.put(con, LAST_KEY, {**tried, "problem": f"The service could not be reached ({type(e).__name__})."})
        return report
    if r.status_code == 410:
        settings.put(con, STOPPED_KEY, {"at": clock.now(), "detail": _detail(r)})
        settings.put(con, LAST_KEY, {**tried, "problem": "The service asked for no more reports."})
    elif r.is_success:
        updater = updates.updater_state(cfg) or {}
        settings.put(con, LAST_KEY, {**tried, "sent_at": tried["tried_at"], "report": report, "problem": None,
                                     "version": __version__, "updater_at": updater.get("at", "")}, commit=False)
        settings.forget(con, ERRORS_KEY)
        con.commit()
    else:
        settings.put(con, LAST_KEY, {**tried, "problem": f"The service answered {r.status_code}: {_detail(r)}"})
    return report


def _detail(r: httpx.Response) -> str:
    try:
        detail = r.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    return str(detail)[:200] if detail else r.reason_phrase


def forget(con: sqlite3.Connection, cfg: Config, http: httpx.Client | None = None) -> bool:
    """Ask the service to delete every report from this LineageBox, then make a new number for it (the next report,
    if any, counts as a new LineageBox). False: none was ever sent."""
    install = install_id(con, make=False)
    if not install:
        return False
    if install and cfg.telemetry_url.strip():
        try:
            r = (http or httpx).post(f"{cfg.telemetry_url.rstrip('/')}/v1/forget", json={"install": install},
                                     timeout=15, headers={"User-Agent": f"LineageBox/{__version__} (usage report)"})
        except httpx.HTTPError as e:
            raise Problem(f"The usage report service couldn't be reached ({type(e).__name__}). Try again later.")
        if not (r.is_success or r.status_code in (404, 410)):
            raise Problem(f"The usage report service answered {r.status_code}: {_detail(r)}. Try again later.")
    for key in (INSTALL_KEY, LAST_KEY, ERRORS_KEY):
        settings.forget(con, key)
    con.commit()
    return True


def page(con: sqlite3.Connection, cfg: Config) -> dict:
    """What Settings → Usage reports shows: the choices, the last report sent, and the next one."""
    last = settings.get(con, LAST_KEY) or {}
    return {"offered": offered(cfg), "seen": settings.get(con, SEEN_KEY), "stopped": settings.get(con, STOPPED_KEY),
            "install": install_id(con, make=False), "last": last,
            "last_json": json.dumps(last["report"], indent=2) if last.get("report") else "",
            "next_json": json.dumps(build(con, cfg, make_id=False, ask_ollama=False), indent=2)
            if cfg.telemetry_send and offered(cfg) else "",
            "send": set(cfg.telemetry_send), "host": cfg.telemetry_url.split("://")[-1].rstrip("/")}
