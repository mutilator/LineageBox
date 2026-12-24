"""Docker's health check: python -m lineagebox.health. Healthy when the catalog can be read and is this version's, the
media root is there, and, in the web app's container, the web server answers.

Kept to the config and sqlite3, so it starts fast; it runs every minute in each container.
"""
import contextlib
import os
import sqlite3
import sys
from pathlib import Path

from lineagebox import config, setup

# Said while the catalog is older than this version. The updater waits for it to end before it takes a new container
# as good, and reads it in what Docker keeps of this check (updater.py): the words are the same in every version.
UPGRADING = "the catalog is being upgraded"
MIGRATIONS = Path(__file__).parent / "migrations"
ANSWERS_IN = 8  # seconds the web server has, within Docker's 20 for the whole check


def main() -> int:
    if setup.first_start():   # the image's setup wizard, before there is a catalog: running is all there is to it
        print("ok: the setup wizard")
        return 0
    try:
        cfg = config.load()
        with contextlib.closing(sqlite3.connect(f"file:{cfg.db_path.as_posix()}?mode=ro", uri=True, timeout=10)) as con:
            con.execute("SELECT 1 FROM settings LIMIT 1").fetchone()
            version = con.execute("PRAGMA user_version").fetchone()[0]
    except (OSError, ValueError, sqlite3.Error) as e:
        print(f"unhealthy: {e}")
        return 1
    if version < max(int(p.name.split("_", 1)[0]) for p in MIGRATIONS.glob("[0-9]*_*")):
        print(f"unhealthy: {UPGRADING} (it is at version {version})")
        return 1
    if not cfg.share_root.is_dir():
        print(f"unhealthy: the media root {cfg.share_root} is not there")
        return 1
    if (where := web_server()) and (problem := silent(*where)):
        print(f"unhealthy: {problem}")
        return 1
    print("ok")
    return 0


def web_server(process: Path = Path("/proc/1/cmdline")) -> tuple[str, int] | None:
    """Where this container's web server answers, from the command the container runs (`serve --host ... --port ...`);
    None in the worker's and the copies', which run none."""
    try:
        args = process.read_bytes().decode("utf-8", "replace").split("\0")
    except OSError:
        return None
    if "serve" not in args:
        return None

    def given(option: str, default: str) -> str:
        for i, arg in enumerate(args):
            if arg.startswith(option + "="):
                return arg.split("=", 1)[1]
            if arg == option and i + 1 < len(args):
                return args[i + 1]
        return default
    host = given("--host", os.environ.get("LINEAGEBOX_HOST", "127.0.0.1"))
    port = given("--port", os.environ.get("LINEAGEBOX_PORT", "8000"))
    here = {"0.0.0.0": "127.0.0.1", "": "127.0.0.1", "::": "::1"}
    return (here.get(host, host), int(port)) if port.isdigit() else None


def silent(host: str, port: int) -> str:
    """What is wrong with the web server's answer; "" when it answers. The address asked, /healthz, needs one of its
    threads and the catalog, as every page does. Over HTTP, then HTTPS: whichever it serves now. Its certificate is
    for the name people open it by, not for this address, so it isn't looked at."""
    import http.client
    import ssl
    unchecked = ssl.create_default_context()
    unchecked.check_hostname, unchecked.verify_mode = False, ssl.CERT_NONE
    problem = ""
    for connection in (http.client.HTTPConnection(host, port, timeout=ANSWERS_IN),
                       http.client.HTTPSConnection(host, port, timeout=ANSWERS_IN, context=unchecked)):
        with contextlib.closing(connection):
            try:
                connection.request("GET", "/healthz")
                status = connection.getresponse().status
                return "" if status < 500 else f"the web server answered {status}"
            except TimeoutError:
                return f"the web server at {host}:{port} didn't answer in {ANSWERS_IN} seconds"
            except (OSError, http.client.HTTPException) as e:
                problem = f"the web server at {host}:{port} doesn't answer ({type(e).__name__})"
    return problem


if __name__ == "__main__":
    sys.exit(main())
