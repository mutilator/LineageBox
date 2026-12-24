"""What one web app keeps while it runs: create_app (app.py) makes one Site and puts it on app.state, and a route that
needs it takes `s: Site = Depends(site)` (deps.py). Its settings as last looked up, who sees what, the limits on
signing in and downloading, the pages' templates, and a few answers kept a while (a newer release, Whisper's health,
the tours suggested to each viewer, the counts that take seconds on a big library, the pages that were slow), and
the one thread that does what can wait (later)."""
import base64
import collections
import contextlib
import hashlib
import hmac
import ipaddress
import json
import secrets
import sqlite3
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime

import httpx
from fastapi import Request
from fastapi.templating import Jinja2Templates

from lineagebox import (__version__, access, accounts, activity, apps, cleanup, dates, db, events, i18n, settings,
                        speech, telemetry, tours, updates)
from lineagebox.config import Config
from lineagebox.web import help as page_help
from lineagebox.web import tiles
from lineagebox.web.common import (DATE_SOURCE_LABEL, HERE, PAGE_SIZES, ZIP_MOST, cookie_name, fmt_duration, locate,
                                   media_path, on_network)


SIGNED_IN_FOR = 10  # seconds a session's account is kept: a page asks for dozens of thumbnails, each signed in
SLOW_PAGE = 1.0  # seconds: a request that took longer goes on the Status page (Site.slow)
SLOW_KEPT = 40  # slow requests listed there, the newest
ASK_EVERY = 60  # seconds between two passes the worker is asked for (Site.ask_worker)
CODE_MISSES = 20  # wrong sign-in codes for one email in a day before its codes stop until the next
# what takes as long as it is big, so isn't timed: pictures, videos, originals, downloads, uploads
UNTIMED = ("/t/", "/t2/", "/p/", "/face/", "/frame/", "/play/", "/original/", "/download", "/api/upload", "/static/")


class Kept:
    """Answers that take a second or more on a big library (tag counts, faces to confirm, the Status page's numbers),
    kept a while under a key that names the viewer (Site.keep). Most are worked out again after any change made
    through the web app (changed()); those kept `through_changes` are not, for a page that reloads after each click
    and takes what changed out of the kept answer itself (Cleanup → Faces). mark: what else an answer goes by, for
    those (changes.last_undone: what an Undo brings back isn't in an answer worked out before it): one kept under
    another mark is worked out again. Each is worked out once at a time: what asks for it meanwhile waits for that
    answer rather than working it out too (several name boxes on a page)."""
    MOST = 500  # answers kept at once; beyond that the oldest fifth goes

    def __init__(self):
        self.kept: dict = {}
        self.generation = 0
        self.lock = threading.Lock()
        self.working: dict = {}  # key -> a lock held while its answer is worked out

    def changed(self) -> None:
        with self.lock:
            self.generation += 1

    def get(self, key, seconds: float, work, through_changes: bool = False, mark=None):
        found, _ = self.peek(key, seconds, through_changes, mark)
        if found is not None:
            return found
        with self.lock:
            working = self.working.setdefault(key, threading.RLock())
        with working:
            found, generation = self.peek(key, seconds, through_changes, mark)  # worked out while this one waited
            if found is not None:
                return found
            value = work()
            self.put(key, value, generation, mark)
        return value

    def peek(self, key, seconds: float, through_changes: bool = False, mark=None) -> tuple:
        """(the answer kept, or None; the generation to put a new one under). The generation is taken before the
        answer is worked out, so one worked out while a change was made is never kept as if it came after it."""
        with self.lock:
            found = self.kept.get(key)
            if (found and time.monotonic() - found[1] < seconds and found[3] == mark
                    and (through_changes or found[2] == self.generation)):
                return found[0], self.generation
            return None, self.generation

    def put(self, key, value, generation: int, mark=None) -> None:
        with self.lock:
            if len(self.kept) >= self.MOST:
                for old in sorted(self.kept, key=lambda k: self.kept[k][1])[:self.MOST // 5]:
                    del self.kept[old]
                    self.working.pop(old, None)
            self.kept[key] = (value, time.monotonic(), generation, mark)


class Site:
    def __init__(self, cfg: Config, google_http: httpx.Client | None = None):
        """google_http: how Google is reached for signing in (the tests answer for Google)."""
        self.cfg, self.google_http = cfg, google_http
        self.networks = [ipaddress.ip_network(n) for n in cfg.allowed_networks]
        self.shared = {"at": -1e9, "cfg": cfg}
        self.viewers = access.Viewers(alone=cfg.demo_enabled)  # in a demo, a visitor's uploads are theirs alone
        # Tries are counted per address, an IPv6 one's /64 (common.tries_from)
        self.sign_ins = accounts.Limiter(20, 900)  # Google sign-ins started per address in 15 minutes
        self.code_tries = accounts.Limiter(5, 900)  # local sign-in codes tried per address and email in 15 minutes
        self.code_tries_here = accounts.Limiter(15, 900)  # ... per address, whatever emails are typed
        # ... and per email from every address together: many addresses on the home network can't share out the guessing
        self.code_tries_each = accounts.Limiter(10, 900)
        self.code_misses = accounts.Limiter(CODE_MISSES, 86400)  # wrong codes per email in a day (see auth/local)
        self.zip_tries = accounts.Limiter(30, 3600)  # zip downloads per member in an hour: each can be up to ZIP_BYTES
        self.upload_tries = accounts.Limiter(3000, 3600)  # files uploaded per account in an hour
        self.look_tries = accounts.Limiter(40, 3600)  # "Look for faces again" per member in an hour: 10-15 s CPU each
        # passkeys: sign-ins started, and admins' links tried, per address in 15 minutes (routes/passkeys.py)
        self.passkey_tries = accounts.Limiter(30, 900)
        # apps (apps.py): registered, and codes and refresh tokens traded, per address in an hour (routes/connect.py)
        self.app_tries = accounts.Limiter(60, 3600)
        self.passkey_used: dict[str, float] = {}  # challenges signed in with, until they are too old to be used
        # What a Google or passkey sign-in keeps until the browser comes back is in a cookie of its own, signed with
        # this (seal): nothing is kept here, so starting sign-ins by the thousand turns nobody else away. A restart
        # makes a new one, and a sign-in started before it is started again.
        self.seal_key = secrets.token_bytes(32)
        self.suggested: dict = {}  # viewer -> {"at", "list"}: tours worked out from what that viewer sees
        self.kept = Kept()
        self.slow = collections.deque(maxlen=SLOW_KEPT)  # {"at", "method", "path", "seconds", "status", "who"}
        self.release = {"at": -1e9, "found": None}
        self.usage_asked = {"at": -1e9, "waiting": False}
        self.whisper_seen = {"at": -1e9, "url": None, "health": None}
        self.asked_worker = {"at": -1e9, "again": None}  # when last, and the timer of an ask put off (ask_worker)
        self.asking_lock = threading.Lock()
        self.pulling = threading.Lock()  # one Ollama model download at a time
        self.background = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lineagebox-later")  # later()
        self.waiting: dict = {}  # what later() was asked to do and hasn't finished: key -> its Future
        self.beside_again = 0  # times who the unnamed faces may be was brought up to date here (browse.faces_to_confirm)
        self.waiting_lock = threading.Lock()
        self.templates = self._templates()

    @contextlib.contextmanager
    def own_con(self):
        """A catalog connection of the caller's own, closed when done: for what can't use con() (a dependency of its
        own, the work a route hands to a thread)."""
        c = db.connect(self.cfg, migrate_schema=False, check_same_thread=False)
        try:
            yield c
        finally:
            c.close()

    def shared_cfg(self) -> Config:
        """The settings with the changes made on the Settings page (host names, proxies, network paths): looked up at
        most every 2 seconds (each photo page asks for several), and straight away after a save."""
        if time.monotonic() - self.shared["at"] > 2:
            with self.own_con() as c:
                self.shared["cfg"] = settings.current(c, self.cfg)
            self.shared["at"] = time.monotonic()
        return self.shared["cfg"]

    def live(self, c) -> Config:
        """The settings as changed on the Settings page."""
        return settings.current(c, self.cfg)

    def signed_in(self, request: Request, now: Config) -> dict | None:
        """The account whose session the request's cookie is, if any. Looked up again after SIGNED_IN_FOR seconds,
        and straight away after any change made through the web app (signing out, an account switched off): a page's
        thumbnails don't each open the catalog to ask."""
        # over HTTPS the cookie is __Host- (cookie_name); one set without it by 1.11 and before still counts until it
        # runs out (session_days after signing in), so the change signs nobody out
        token = request.cookies.get(cookie_name(request, accounts.COOKIE)) or request.cookies.get(accounts.COOKIE)
        if not token or len(token) > 100:
            return None
        key = ("signed in", hashlib.sha256(token.encode()).hexdigest(), now.session_days)
        found, generation = self.kept.peek(key, SIGNED_IN_FOR)
        if found is not None:
            return dict(found)
        with self.own_con() as c:
            row = accounts.session_account(c, token, now.session_days)
        if row is None:  # not kept: made-up cookies would only fill the memory
            return None
        self.kept.put(key, dict(row), generation)
        return dict(row)

    def app_token(self, request: Request, now: Config) -> dict | None:
        """The grant and account of the app's token the request comes with (Authorization: Bearer), if it is good
        (apps.token_account). Looked up on every call, so a token taken back stops at once."""
        kind, _, token = request.headers.get("authorization", "").partition(" ")
        if kind.lower() != "bearer" or not token.strip():
            return None
        with self.own_con() as c:
            return apps.token_account(c, token.strip(), now.accounts_enabled,
                                      request.client.host if request.client else "")

    @staticmethod
    def token_challenge(request: Request) -> str:
        """The WWW-Authenticate an app is turned away with: where to read how to sign in (RFC 9728), which an MCP
        client follows to the sign-in page."""
        base = f"{request.url.scheme}://{request.headers.get('host', '')}"
        where = "/.well-known/oauth-protected-resource" + ("/mcp" if request.url.path == "/mcp" else "")
        bad = ', error="invalid_token"' if request.headers.get("authorization") else ""
        return f'Bearer resource_metadata="{base}{where}"{bad}'

    def seal(self, data: dict) -> str:
        """data (JSON's kinds), and when it was sealed, as a cookie's value that comes back as it was or not at all."""
        body = base64.urlsafe_b64encode(json.dumps({**data, "_at": time.time()}).encode()).decode().rstrip("=")
        return f"{body}.{self._mac(body)}"

    def unseal(self, value: str | None, seconds: float) -> dict | None:
        """What seal() made value of, if it was sealed here under `seconds` ago."""
        body, _, mac = (value or "").partition(".")
        if not body or not hmac.compare_digest(mac.encode(), self._mac(body).encode()):
            return None
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return data if 0 <= time.time() - data.pop("_at") <= seconds else None

    def _mac(self, body: str) -> str:
        mac = hmac.new(self.seal_key, body.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(mac).decode().rstrip("=")

    def limits(self, v: access.Viewer) -> bool:
        """Whether the limits on costly asks (zips, looking for faces again) hold for the viewer: a member's, and in a
        demo everyone's, its admins being anyone who clicked (demo.py)."""
        return v.limited or self.cfg.demo_enabled

    def keep(self, v: access.Viewer, name: tuple, seconds: float, work, through_changes: bool = False, mark=None):
        """kept.get, under a key of the viewer's: an admin's answers are every admin's, a member's their own. What
        depends on who they are in the tree (what people are to them, their line of the family) differs between admins
        too: v.me goes in its name."""
        return self.kept.get(("all" if v.admin else ("member", v.account_id), *name), seconds, work, through_changes,
                             mark)

    def note_if_slow(self, request: Request, seconds: float, status: int) -> None:
        """A request that took over SLOW_PAGE seconds, for the Status page and the container's log. Pictures, videos,
        downloads and uploads aren't: they take as long as they are big."""
        if seconds < SLOW_PAGE or request.url.path.startswith(UNTIMED):
            return
        account = getattr(request.state, "account", None)
        who = (account.get("person_name") or account.get("email") or account["role"]) if account else ""
        path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        at = datetime.now()
        self.slow.appendleft({"at": at.isoformat(timespec="seconds"), "method": request.method, "path": path[:300],
                              "seconds": seconds, "status": status, "who": who})
        print(f"{at:%Y-%m-%d %H:%M:%S}  slow: {request.method} {activity.one_line(path[:300])} took {seconds:.1f} s",
              flush=True)

    def update_ready(self) -> dict | None:
        """The newer release admins see a link to on every page; looked up again every few minutes."""
        if time.monotonic() - self.release["at"] > 300:
            with self.own_con() as c:
                self.release.update(at=time.monotonic(),
                                    found=updates.available(c) if self.shared_cfg().update_check else None)
        return self.release["found"]

    def usage_waiting(self) -> bool:
        """Whether admins are asked to choose what usage reports send (a link in the menu: nothing is sent until
        one has, telemetry.py); looked up again every few minutes, and at once after they choose."""
        if time.monotonic() - self.usage_asked["at"] > 300:
            with self.own_con() as c:
                self.usage_asked.update(at=time.monotonic(), waiting=telemetry.waiting_choice(c, self.cfg))
        return self.usage_asked["waiting"]

    def whisper_health(self, now: Config) -> dict | None:
        """What the speech-to-text service says about itself (what it downloads), asked at most every 20 seconds: the
        Status page reloads every 10, and a sleeping PC takes the whole timeout to not answer."""
        if not (now.transcribe_enabled and now.whisper_url):
            return None
        if time.monotonic() - self.whisper_seen["at"] > 20 or self.whisper_seen["url"] != now.whisper_url:
            self.whisper_seen.update(at=time.monotonic(), url=now.whisper_url, health=speech.Whisper(now).health())
        return self.whisper_seen["health"]

    def later(self, key, work) -> None:
        """work() on the one thread kept for what can wait, after whatever was asked of it before; once, however often
        it is asked meanwhile. One thing at a time, so that a hundred family members opening Home the same morning
        have their new memories made one after another (home.py), never all at once. What goes wrong is logged."""
        with self.waiting_lock:  # held while submitting: a quick work() can't take its key out before it is put in
            if key not in self.waiting:
                self.waiting[key] = self.background.submit(self._do_later, key, work)

    def _do_later(self, key, work) -> None:
        try:
            work()
        except Exception:
            print(f"{datetime.now():%Y-%m-%d %H:%M:%S}  later: {key!r} failed", flush=True)
            traceback.print_exc()
        finally:
            with self.waiting_lock:
                self.waiting.pop(key, None)

    def settle(self, timeout: float = 60) -> None:
        """Wait until what later() was asked to do is done (tests)."""
        with self.waiting_lock:
            pending = list(self.waiting.values())
        wait(pending, timeout)

    def ask_worker(self) -> None:
        """New uploads: the worker starts a pass within 15 seconds. Asked again within ASK_EVERY seconds, it is told
        once they are over: a long upload doesn't start a pass for each file, and its last files, which came after
        the pass had looked for new ones, don't wait for the next scheduled pass."""
        with self.asking_lock:
            if self.asked_worker["again"] is not None:
                return  # it is told after this
            wait_for = self.asked_worker["at"] + ASK_EVERY - time.monotonic()
            if wait_for > 0:
                again = self.asked_worker["again"] = threading.Timer(wait_for, self._ask_again)
                again.daemon = True
                again.start()
                return
            self.asked_worker["at"] = time.monotonic()
        self._tell_worker()

    def _ask_again(self) -> None:
        with self.asking_lock:
            self.asked_worker.update(at=time.monotonic(), again=None)  # what is asked from here on comes after it
        try:
            self._tell_worker()
        except sqlite3.Error:  # the catalog busy for long, or gone: the scheduled pass is left
            print(f"{datetime.now():%Y-%m-%d %H:%M:%S}  the worker could not be asked for a pass", flush=True)

    def _tell_worker(self) -> None:
        with self.own_con() as c:
            settings.put(c, "run_requested", datetime.now().isoformat(timespec="seconds"))

    def _templates(self) -> Jinja2Templates:
        templates = Jinja2Templates(directory=HERE / "templates")
        # {% trans %} and _() in each request's language, and the date, number and size filters (i18n.py)
        i18n.install(templates.env)
        templates.env.filters["duration"] = fmt_duration
        templates.env.filters["gdate"] = events.show_date
        templates.env.filters["fill_ins"] = tours.fill_ins
        # a photo's date as a date box starts with it (Cleanup → Suggested dates, Backs of prints)
        templates.env.filters["date_box"] = lambda p: dates.box_text(p.get("taken_at"), p.get("taken_at_source"),
                                                                     p.get("date_text"))
        g = templates.env.globals
        g["date_source_label"] = DATE_SOURCE_LABEL
        g["tile_alts"] = tiles.tile_alts  # the grids' alt text: who is in each photo (tiles.py)
        g["tile_shapes"] = tiles.tile_shapes  # and each photo's shape, and where its square crop is aimed
        g["network_path"] = lambda rel: locate(self.shared_cfg(), rel)
        g["media_path"] = lambda rel="": media_path(self.cfg, rel)
        g["on_network"] = lambda rel: on_network(self.shared_cfg(), rel)
        g["removed_folder"] = lambda watched: cleanup.removed_folder(self.cfg, watched)
        g.update(help_for=page_help.for_page, help_everywhere=page_help.everywhere, help_go=page_help.go,
                 help_menu=page_help.menu)  # each in the viewer's language
        g["day_names"] = settings.DAY_NAMES
        g["admin_pages"] = ("/", "/status", "/settings")  # not in members' menus
        g["member_pages"] = ("/folders",)  # nor this in admins': their Folders is the library's, at /
        g["page_sizes"] = PAGE_SIZES
        g["zip_most"] = ZIP_MOST  # the tick-photos bar's Download says so before asking for more in one zip
        g["lineagebox_version"] = __version__
        # the help's link to the source code: the repository this copy's releases come from, so a fork's points to it
        g["source_url"] = f"https://github.com/{self.cfg.update_repository}" if self.cfg.update_repository else ""
        # in the stylesheet's and script's URLs, so browsers fetch them again after an update instead of a cached copy
        g["static_version"] = hashlib.sha256(
            b"".join(p.read_bytes() for p in sorted((HERE / "static").iterdir()) if p.is_file())).hexdigest()[:10]
        return templates
