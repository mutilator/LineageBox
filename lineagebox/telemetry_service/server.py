"""The usage report service's web API and public page, at https://telemetry.lineagebox.com behind nginx
(`lineagebox telemetry serve`).

What it promises (docs/telemetry.md, and the privacy page at https://lineagebox.com/privacy/):
- It keeps only the fields telemetry.FIELDS names, each only when it is what that field may be (a range from the
  list, a short code, a number); anything else in a report is dropped. A report doesn't hold names, paths or
  messages, and the service would not keep them if one did.
- No address is kept: not in the catalog (reports.db), not in nginx's log for this site (it logs none). An address
  is used for two things as the request comes in: the limit on how often one may send (held in memory, as a keyed
  hash, for an hour; an IPv6 one with the rest of its home's), and the country, only for a report whose admin ticked
  Country, when the table is there (countries.py).
- One report a day from each LineageBox (a second one that day takes the first one's place, with what the first said
  of errors and updates: Store.put), kept KEEP_DAYS; then what they add up to, month by month (installs, and
  versions), and nothing else.
- POST /v1/forget with a LineageBox's number deletes all of its reports at once.
- What the reports add up to is public: GET / (the page) and /v1/stats (the same as JSON). No LineageBox's number is
  ever shown, and a country with fewer than FEW LineageBoxes is counted as "other".
- TELEMETRY_STOPPED set: every report is answered 410 (Gone), and LineageBox then sends no more (telemetry.py).
"""
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import Counter, defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import jinja2
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from lineagebox import __version__, telemetry
from lineagebox.names import one_home
from lineagebox.telemetry_service.countries import Countries

HERE = Path(__file__).resolve().parent  # stats.html and stats.css
PRIVACY = "https://lineagebox.com/privacy/"
DOCS = "https://github.com/mutilator/LineageBox/wiki/Telemetry"
SOURCE = "https://github.com/mutilator/LineageBox/tree/main/lineagebox/telemetry_service"
MAX_BODY = 32 * 1024     # bytes: a report is about 2 KB
KEEP_DAYS = 90           # a day's report is kept this long, then only the month's sums
ACTIVE_DAYS = 30         # a LineageBox counts on the page while it has sent a report this recently
PER_HOUR = 30            # reports and deletions an hour from one address
FEW = 3                  # a country with fewer LineageBoxes than this is "other" on the page
MOST_VERSIONS = 15       # versions the page lists: those most run, the rest together as "other"
FORGET_EVERY = 600       # seconds between looks for addresses not heard from in an hour
STATS_EVERY = 600        # seconds the page's numbers are kept before they are worked out again
INSTALL = re.compile(r"[0-9a-f]{32}")
VERSION = re.compile(r"\d{1,3}\.\d{1,3}\.\d{1,3}([.+-]?[0-9a-z.]{1,20})?")

SCHEMA = """
CREATE TABLE IF NOT EXISTS report (
    install  TEXT NOT NULL,          -- the random number a LineageBox made for itself (telemetry.INSTALL_KEY)
    day      TEXT NOT NULL,          -- the day it came, UTC
    version  TEXT NOT NULL,
    sections TEXT NOT NULL,          -- JSON: only the fields telemetry.FIELDS names
    country  TEXT,                   -- looked up from the address when Country was ticked; the address isn't kept
    PRIMARY KEY (install, day)
);
CREATE INDEX IF NOT EXISTS report_day ON report(day);
CREATE TABLE IF NOT EXISTS monthly (
    month    TEXT PRIMARY KEY,       -- 2026-12
    installs INTEGER NOT NULL,       -- LineageBoxes that sent a report that month
    versions TEXT NOT NULL           -- JSON {version: LineageBoxes}, each counted at its last version of the month
);
"""

# The public page's words for each part and field (docs/telemetry.md says what each is)
SECTION_TITLES = {"setup": "How it is set up", "library": "How big the library is", "features": "What is used",
                  "ai": "The AI models and how fast they go", "computer": "The computer", "problems": "Problems",
                  "updates": "Updates", "country": "Country"}
FIELD_TITLES = {
    "docker": "In Docker", "arch": "Processor", "os": "Operating system", "python": "Python", "catalog": "Catalog version",
    "photos": "Photos", "videos": "Videos", "recordings": "Sound recordings", "papers": "Historical papers",
    "people": "People", "tree": "People in the family tree", "faces_named": "Faces named", "storage": "Room the files take",
    "accounts": "Family accounts", "members": "Member accounts", "passkeys": "Passkeys", "google": "Their own Google sign-in",
    "google_relay": "Google sign-in through the free address", "free_address": "Free address", "https": "HTTPS",
    "describe": "AI descriptions", "transcribe": "Transcripts", "faces": "Faces", "meaning": "Search by meaning",
    "places": "Place lookups", "sidecars": "XMP sidecars", "imports": "Other programs' names brought in",
    "photo_backs": "Backs of prints", "backups": "Nightly backups", "update_check": "Looking for updates",
    "updater": "The updater", "apps": "Connected apps", "frames": "Photo frames", "language": "Language",
    "model": "Model that describes photos", "read_model": "Model that reads papers", "embed_model": "Search by meaning's model",
    "described_last_day": "Photos described in a day", "graphics_card": "Ollama on a graphics card",
    "cores": "Processor cores", "memory": "Memory", "retry": "Waiting to be tried again", "damaged": "Damaged files",
    "services": "Services with a problem", "errors": "Errors", "from": "Updated from", "updater_result": "The updater's last try",
}


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


# ---- what a report may hold ---------------------------------------------------------------------------------------

def _value(kind: str, v):
    """The value as kept, or None when it isn't what a field of that kind may be."""
    if kind == "bool":
        return v if isinstance(v, bool) else None
    if kind == "int":
        return v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 100_000 else None
    if kind == "range":
        return v if isinstance(v, str) and v in telemetry.RANGE_LABELS else None
    if kind == "word":
        return v if isinstance(v, str) and (v == "" or telemetry.WORD.fullmatch(v)) else None
    if kind == "words":
        if not isinstance(v, list):
            return None
        return [w for w in v[:20] if isinstance(w, str) and telemetry.WORD.fullmatch(w)]
    if kind == "ranges":
        if not isinstance(v, dict):
            return None
        return {k: n for k, n in list(v.items())[:30]
                if isinstance(k, str) and telemetry.STAGE.fullmatch(k) and _value("range", n)}
    if kind == "errors":
        if not isinstance(v, list):
            return None
        out = []
        for e in v[:telemetry.MOST_ERRORS]:
            if not isinstance(e, dict):
                continue
            stage, error, at, count = (e.get(k) for k in ("stage", "error", "at", "count"))
            if (isinstance(stage, str) and telemetry.STAGE.fullmatch(stage) and isinstance(error, str)
                    and telemetry.ERROR_NAME.fullmatch(error) and isinstance(at, str)
                    and (at == "" or telemetry.CODE_LINE.fullmatch(at)) and _value("range", count)):
                out.append({"stage": stage, "error": error, "at": at, "count": count})
        return out
    return None


def clean(report) -> tuple[str, str, dict]:
    """(install, version, sections) of a report, with only the fields that may be kept; refused (400) when it isn't
    a report at all."""
    if not isinstance(report, dict) or report.get("schema") != telemetry.SCHEMA:
        raise HTTPException(400, "That isn't a usage report this service reads.")
    install, version, sections = report.get("install"), report.get("version"), report.get("sections")
    if not (isinstance(install, str) and INSTALL.fullmatch(install)):
        raise HTTPException(400, "A report needs its LineageBox's number.")
    if not (isinstance(version, str) and VERSION.fullmatch(version)):
        raise HTTPException(400, "A report needs the version of LineageBox that sent it.")
    if not isinstance(sections, dict):
        raise HTTPException(400, "A report's parts come as an object.")
    kept = {}
    for name, fields in telemetry.FIELDS.items():
        part = sections.get(name)
        if not isinstance(part, dict):
            continue
        kept[name] = {k: v for k, kind in fields.items() if k in part and (v := _value(kind, part[k])) is not None}
    return install, version, kept


# ---- the store ----------------------------------------------------------------------------------------------------

class Store:
    """The reports, in SQLite: one connection, used under a lock (requests are few and short)."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA)
        self.lock = threading.Lock()

    def run(self, sql: str, args=()):
        with self.lock:
            return self.con.execute(sql, args).fetchall()

    def put(self, install: str, version: str, sections: dict, country: str | None, day: str | None = None) -> None:
        """Keep a day's report. A LineageBox sends one every 20 hours or so, so some days get two, and it says what
        went wrong and how an update went once only: the second takes those over from the first (_with_news)."""
        day = day or today()
        with self.lock:
            before = self.con.execute("SELECT sections FROM report WHERE install = ? AND day = ?",
                                      (install, day)).fetchone()
            if before:
                sections = _with_news(sections, json.loads(before["sections"]))
            self.con.execute("INSERT OR REPLACE INTO report(install, day, version, sections, country) "
                             "VALUES (?, ?, ?, ?, ?)",
                             (install, day, version, json.dumps(sections, sort_keys=True), country))

    def sweep(self, on: date | None = None) -> int:
        """Once a day: this month's and last month's sums made again (both still whole in the reports kept), then
        the reports older than KEEP_DAYS deleted. Returns how many were."""
        on = on or datetime.now(timezone.utc).date()
        first = on.replace(day=1)
        for month in ((first - timedelta(days=1)).strftime("%Y-%m"), first.strftime("%Y-%m")):
            rows = self.run("""SELECT install, version FROM report r WHERE substr(day, 1, 7) = ?
                               AND day = (SELECT max(day) FROM report WHERE install = r.install
                                          AND substr(day, 1, 7) = ?)""", (month, month))
            if rows:
                versions = Counter(r["version"] for r in rows)
                self.run("INSERT OR REPLACE INTO monthly(month, installs, versions) VALUES (?, ?, ?)",
                         (month, len(rows), json.dumps(dict(versions), sort_keys=True)))
        cutoff = (on - timedelta(days=KEEP_DAYS)).isoformat()
        with self.lock:
            return self.con.execute("DELETE FROM report WHERE day < ?", (cutoff,)).rowcount


def _with_news(sections: dict, before: dict) -> dict:
    """A report's parts with what the one before it that day said of errors and updates, in the parts it has too: one
    unticked since stays out."""
    out = dict(sections)
    if "problems" in out and (first := before.get("problems", {}).get("errors")):
        again = out["problems"].get("errors", [])
        seen = {(e["stage"], e["error"], e["at"]) for e in again}
        out["problems"] = {**out["problems"], "errors": (again + [
            e for e in first if (e["stage"], e["error"], e["at"]) not in seen])[:telemetry.MOST_ERRORS]}
    if "updates" in out:
        out["updates"] = {**before.get("updates", {}), **{k: v for k, v in out["updates"].items() if v}}
    return out


def _most(counts: Counter, most: int) -> list[tuple[str, int]]:
    """The most common, and the rest together as "other"."""
    shown = counts.most_common(most)
    rest = sum(counts.values()) - sum(n for _, n in shown)
    return shown + ([("other", rest)] if rest else [])


def stats(store: Store, on: date | None = None) -> dict:
    """What the reports add up to, for the public page: every LineageBox that sent one in the last ACTIVE_DAYS, at
    its latest report; errors and updates over all reports of those days."""
    on = on or datetime.now(timezone.utc).date()
    since = (on - timedelta(days=ACTIVE_DAYS)).isoformat()
    rows = store.run("""SELECT install, version, sections, country FROM report r WHERE day >= ?
                        AND day = (SELECT max(day) FROM report WHERE install = r.install)""", (since,))
    latest = [(r["version"], json.loads(r["sections"]), r["country"]) for r in rows]
    out = {"installs": len(latest), "versions": _most(Counter(v for v, _, _ in latest), MOST_VERSIONS),
           "sections": {}, "as_of": on.isoformat()}
    for name, fields in telemetry.FIELDS.items():
        sending = [s[name] for _, s, _ in latest if name in s]
        part = {"sending": len(sending), "fields": {}}
        for field, kind in fields.items():
            if kind == "errors" or (name, field) == ("updates", "from"):
                continue  # over every report of the days, below
            values = [p[field] for p in sending if field in p]
            if kind == "bool":
                part["fields"][field] = {"yes": sum(values), "of": len(values)}
            elif kind in ("ranges", "words"):
                part["fields"][field] = Counter(k for v in values for k in v).most_common(15)
            else:
                part["fields"][field] = Counter(str(v) for v in values).most_common(15)
        out["sections"][name] = part
    every = store.run("SELECT install, version, sections FROM report WHERE day >= ?", (since,))
    errors, updated, updater = defaultdict(set), Counter(), Counter()
    for r in every:
        s = json.loads(r["sections"])
        for e in s.get("problems", {}).get("errors", []):
            errors[(e["stage"], e["error"], e["at"])].add(r["install"])
        if came := s.get("updates", {}).get("from"):
            updated[f"{came} → {r['version']}"] += 1
        if result := s.get("updates", {}).get("updater"):
            updater[result] += 1
    if "problems" in out["sections"]:
        out["sections"]["problems"]["fields"]["errors"] = sorted(
            ((f"{stage}: {error}" + (f" at {at}" if at else ""), len(who)) for (stage, error, at), who in errors.items()),
            key=lambda e: -e[1])[:20]
    if "updates" in out["sections"]:
        out["sections"]["updates"]["fields"]["from"] = updated.most_common(15)
        out["sections"]["updates"]["fields"]["updater_result"] = updater.most_common()
        out["sections"]["updates"]["fields"].pop("updater", None)
    countries = Counter(c for _, s, c in latest if "country" in s and c)
    shown = Counter()
    for code, n in countries.items():
        shown[code if n >= FEW else "other"] += n
    out["sections"]["country"]["fields"] = {"country": shown.most_common()}
    out["months"] = [(r["month"], r["installs"]) for r in store.run("SELECT month, installs FROM monthly ORDER BY month")]
    return out


# ---- the app ------------------------------------------------------------------------------------------------------

def create_app(data: Path, countries: Countries | None = None, trust_proxy: bool = True,
               stopped: str = "") -> FastAPI:
    """The API and page, keeping the reports in data/reports.db. trust_proxy: take the caller's address from
    X-Real-IP when the connection comes from this machine or a private network (nginx in front; the container's port
    is bound to 127.0.0.1 only). stopped: why reports are no longer taken (answered 410), or "" to take them."""
    app = FastAPI(title="LineageBox usage reports", version=__version__, docs_url=None, redoc_url=None,
                  openapi_url=None)
    store = Store(data / "reports.db")
    app.state.store = store
    salt = secrets.token_bytes(32)  # for the limits only, and a new one each start: nothing kept can be matched
    recent: dict[bytes, deque] = defaultdict(deque)  # an address's hash -> its times, this last hour
    recent_lock, forgot = threading.Lock(), [time.monotonic()]
    kept = {"at": -1e9, "stats": None}
    pages = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE), autoescape=True)

    def caller(request: Request) -> str:
        peer = request.client.host if request.client else ""
        try:
            near = ipaddress.ip_address(peer).is_private  # this machine, or the container's own network
        except ValueError:
            near = peer == "testclient"
        if trust_proxy and near:
            return request.headers.get("x-real-ip", peer).strip()
        return peer

    def forget_callers() -> None:
        """Those not heard from in the last hour go: by itself (main), and as requests come in."""
        with recent_lock:
            forgot[0] = time.monotonic()
            for key in [k for k, times in recent.items() if forgot[0] - times[-1] > 3600]:
                del recent[key]

    def often(request: Request) -> None:
        if time.monotonic() - forgot[0] > FORGET_EVERY:
            forget_callers()
        key = hmac.new(salt, one_home(caller(request)).encode(), hashlib.sha256).digest()
        with recent_lock:
            times = recent[key]
            while times and time.monotonic() - times[0] > 3600:
                times.popleft()
            if len(times) >= PER_HOUR:
                raise HTTPException(429, "Too many reports from here just now.")
            times.append(time.monotonic())

    async def body(request: Request):
        raw = await request.body()
        if len(raw) > MAX_BODY:
            raise HTTPException(413, "A report is a few kilobytes at most.")
        try:
            return json.loads(raw)
        except ValueError:
            raise HTTPException(400, "A report is JSON.")

    def current() -> dict:
        if time.monotonic() - kept["at"] > STATS_EVERY:
            kept.update(at=time.monotonic(), stats=stats(store))
        return kept["stats"]

    app.state.sweep, app.state.forget_callers, app.state.recent = store.sweep, forget_callers, recent
    app.state.forget_stats = lambda: kept.update(at=-1e9)

    @app.get("/v1/")
    def about():
        return {"service": "LineageBox usage reports", "version": __version__, "documentation": DOCS,
                "privacy": PRIVACY, "taking_reports": not stopped}

    @app.post("/v1/report", status_code=204)
    async def report(request: Request):
        if stopped:
            raise HTTPException(410, stopped)
        often(request)
        install, version, sections = clean(await body(request))
        country = countries.of(caller(request)) if countries is not None and "country" in sections else None
        store.put(install, version, sections, country)
        return Response(status_code=204)

    @app.post("/v1/forget", status_code=204)
    async def forget(request: Request):
        often(request)
        found = await body(request)
        install = found.get("install") if isinstance(found, dict) else None
        if not (isinstance(install, str) and INSTALL.fullmatch(install)):
            raise HTTPException(400, "Say which LineageBox's reports to delete.")
        store.run("DELETE FROM report WHERE install = ?", (install,))
        kept.update(at=-1e9)
        return Response(status_code=204)

    @app.get("/v1/stats")
    def stats_json():
        return current()

    @app.get("/", response_class=HTMLResponse)
    def page():
        return pages.get_template("stats.html").render(
            s=current(), sections=SECTION_TITLES, fields=FIELD_TITLES, docs=DOCS, privacy=PRIVACY, source=SOURCE,
            countries=countries is not None)

    @app.get("/stats.css")
    def css():
        return Response((HERE / "stats.css").read_text(encoding="utf-8"), media_type="text/css",
                        headers={"Cache-Control": "max-age=3600"})

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    return app


# ---- running it ---------------------------------------------------------------------------------------------------

def main(action: str, host: str, port: int, data: str) -> None:
    named = os.environ.get("TELEMETRY_COUNTRIES", "").strip()
    countries = Countries.load(named) if named and Path(named).is_file() else None
    app = create_app(Path(data), countries, stopped=os.environ.get("TELEMETRY_STOPPED", "").strip())
    if action == "serve":
        import uvicorn

        def every_day():
            while True:
                try:
                    if n := app.state.sweep():
                        print(f"deleted {n} report(s) older than {KEEP_DAYS} days", flush=True)
                except Exception as e:  # a busy disk: next time
                    print(f"sweep failed: {e}", flush=True)
                for _ in range(86400 // FORGET_EVERY):
                    time.sleep(FORGET_EVERY)
                    app.state.forget_callers()

        threading.Thread(target=every_day, daemon=True, name="sweep").start()
        print(f"usage reports on http://{host}:{port}/ ({len(countries) if countries else 'no'} country ranges)",
              flush=True)
        uvicorn.run(app, host=host, port=port, log_level="warning", proxy_headers=False)
    elif action == "stats":
        print(json.dumps(stats(app.state.store), indent=2, ensure_ascii=False))
