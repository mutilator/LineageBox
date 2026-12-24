"""SQLite connection and schema migrations (tracked with PRAGMA user_version)."""
import contextlib
import importlib.util
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

from lineagebox import mounts
from lineagebox.config import Config, ConfigError

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
BACKUPS = "backups"  # in the data folder: the catalog as it was before each upgrade
KEEP = 3
AGAIN = 600  # seconds after which an upgrade tried again, with nothing upgraded yet, copies the catalog again
LOCK = ".upgrade.lock"  # in the data folder: held by the process that is upgrading the catalog
MAPPED = 2**30  # bytes of the catalog SQLite reads as memory; what is past that it reads as before


class Connection(sqlite3.Connection):
    """A catalog connection. me: the person the signed-in account is in the family tree, when someone is signed in
    (family.me, kin words); access.scope sets it, with a member's views of only what they may see."""
    me: int | None = None


def unwritable(cfg: Config) -> str | None:
    """Why the catalog folder can't be written by the user LineageBox runs as, if it can't: PUID isn't its owner (a
    folder Docker made as root, an install that ran as root before, rootless Docker). None when it can. Its update
    folder doesn't count: Docker makes it as root for the updater, which gives it to PUID's user once it runs, and the
    others start at the same moment."""
    places = [cfg.data_dir]
    if cfg.data_dir.is_dir():
        places += sorted(p for p in cfg.data_dir.iterdir() if p.name != "update")
    for place in places:
        if place.exists() and not os.access(place, os.W_OK | (os.X_OK if place.is_dir() else 0)):
            st = place.stat()
            me = f"{os.geteuid()}:{os.getegid()}" if hasattr(os, "geteuid") else "this user"
            # rootless Docker and Podman show the person's own files as root's: there, PUID=0 is the person. So does
            # Docker Desktop of a Windows drive WSL shares by virtiofs, where chown says it worked and changes nothing
            rootless = (" With rootless Docker or Podman, and on Docker Desktop where chown changes nothing, that is "
                        "PUID=0 and PGID=0 (user: \"0:0\" in compose.yaml).") if st.st_uid == 0 else ""
            return (f"{place} can't be written by the user LineageBox runs as ({me}); it belongs to "
                    f"{st.st_uid}:{st.st_gid}. Run LineageBox as its owner (the user: line in compose.yaml, or PUID "
                    f"and PGID in .env if you set it up by hand), or give the catalog folder to {me} (sudo chown -R "
                    f"{me} on it).{rootless} See Users and permissions in docs/install.md.")
    return None


def connect(cfg: Config, *, migrate_schema: bool = True, check_same_thread: bool = True) -> sqlite3.Connection:
    if migrate_schema:  # once per process: it starts with the migrations
        _check_data_dir(cfg.data_dir)
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(cfg.db_path, timeout=30, check_same_thread=check_same_thread, factory=Connection)
    con.row_factory = sqlite3.Row
    for attempt in range(50):
        try:
            if con.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                con.execute("PRAGMA journal_mode = WAL")  # needs the database to itself and does not wait for it
            break
        except sqlite3.OperationalError:
            if attempt == 49:
                raise
            time.sleep(0.2)  # another process is opening a new catalog at the same moment
    # Read the catalog as memory the system already holds, rather than copying each page into a cache every connection
    # starts empty (and there is one for each request): what goes through many photos or faces takes a good part less.
    # A mapped file must never be cut short or written over from outside SQLite: a copy is put back with LineageBox
    # stopped (docs/install.md), and the demo's reset goes through SQLite.
    con.execute(f"PRAGMA mmap_size = {MAPPED}")
    con.execute("PRAGMA synchronous = NORMAL")
    con.execute("PRAGMA foreign_keys = ON")
    if migrate_schema:
        migrate(con, cfg)
    return con


def _check_data_dir(data_dir: Path) -> None:
    """Say plainly what is wrong with the catalog folder, instead of SQLite's "unable to open database file"."""
    if mounts.is_network(data_dir):
        # SQLite's locks and WAL shared memory don't work over the network: the catalog would get corrupted
        raise ConfigError(f"The catalog folder {data_dir} is on a network share ({mounts.fs_type(data_dir)}). "
                          "Put data_dir on a disk of the machine LineageBox runs on.")
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    if not os.access(data_dir, os.W_OK):
        who = f"user {os.getuid()}, group {os.getgid()}" if hasattr(os, "getuid") else "this user"
        raise ConfigError(f"The catalog folder {data_dir} cannot be written by {who}. Make that user its owner "
                          "(chown), or run LineageBox as its owner (the user: line in compose.yaml, or PUID and PGID "
                          "in .env if you set it up by hand).")


def migrate(con: sqlite3.Connection, cfg: Config, upto: int | None = None) -> None:
    """Apply every migrations/NNN_*.sql (or NNN_*.py, whose upgrade(con, cfg) can use the settings) newer than the
    database, each in its own transaction.

    The web and worker containers start together and both get here: one copies the catalog and upgrades it while the
    others wait (_one_at_a_time), then find it done. Each migration runs under the write lock and re-checks the
    version too. One cut short, by a restart or a full disk, goes on at the next start from where it stopped.

    A .py migration that rebuilds a table others refer to sets FOREIGN_KEYS_OFF: dropping the old table would
    otherwise delete every row that refers to it (ON DELETE CASCADE). Foreign keys can only be switched off outside a
    transaction, so it is done around this one, and the references are checked before it is committed (SQLite's own
    recipe for changing a table: https://sqlite.org/lang_altertable.html#otheralter).
    """
    con.commit()
    paths = sorted([*MIGRATIONS_DIR.glob("*.sql"), *MIGRATIONS_DIR.glob("*.py")])
    newest = max(int(p.name.split("_", 1)[0]) for p in paths)
    have = _version(con, cfg, newest)
    if have == newest:
        if _started(con):  # this release's catalog is whole: the upgrade past it that a newer one began is no more
            con.execute("DROP TABLE IF EXISTS upgrading")  # another process, started with this one, may have been first
            con.commit()
        return
    with _one_at_a_time(cfg) as held:
        have = _version(con, cfg, newest)  # another process may have upgraded it meanwhile
        copy = _back_up(con, cfg, have, held) if 0 < have < newest and upto is None else None
        try:
            _apply(con, cfg, paths, upto)
        except sqlite3.OperationalError as e:
            if "full" not in str(e):
                raise
            keep = f", but keep {copy}: it is the catalog as it was before the upgrade" if copy else ""
            raise sqlite3.OperationalError(
                f"{e}. The disk filled up while the catalog was being upgraded. Make room on the disk of "
                f"{cfg.data_dir}{keep}. Then start LineageBox again: it goes on where it stopped") from e


def _version(con: sqlite3.Connection, cfg: Config, newest: int) -> int:
    """The catalog's version; refused when it is past the newest this LineageBox knows."""
    have = con.execute("PRAGMA user_version").fetchone()[0]
    if have > newest:  # an older LineageBox on a catalog a newer one changed: it would misread it, or damage it
        raise ConfigError(f"This catalog was upgraded by a newer version of LineageBox (catalog version {have}; this "
                          f"version knows up to {newest}). Install the newer LineageBox again, or put back the "
                          f"copy of the catalog made before that upgrade, in {cfg.data_dir / BACKUPS}.")
    return have


def _apply(con: sqlite3.Connection, cfg: Config, paths: list[Path], upto: int | None) -> None:
    """The migrations not done yet, in order (migrate)."""
    for path in paths:
        version = int(path.name.split("_", 1)[0])
        if version <= con.execute("PRAGMA user_version").fetchone()[0] or (upto is not None and version > upto):
            continue  # done already, or (tests) not wanted yet
        module = _module(path) if path.suffix == ".py" else None
        keys_off = getattr(module, "FOREIGN_KEYS_OFF", False)
        keys_were = con.execute("PRAGMA foreign_keys").fetchone()[0]
        if keys_off:
            con.execute("PRAGMA foreign_keys = OFF")
        con.execute("BEGIN IMMEDIATE")
        try:
            if con.execute("PRAGMA user_version").fetchone()[0] < version:
                if module:
                    module.upgrade(con, cfg)
                else:
                    for statement in _statements(path.read_text(encoding="utf-8")):
                        con.execute(statement)
                if keys_off and (broken := con.execute("PRAGMA foreign_key_check").fetchall()):
                    raise RuntimeError(f"migration {path.name} left {len(broken)} broken references, e.g. "
                                       f"{tuple(broken[0])}")
                con.execute(f"PRAGMA user_version = {version}")
                if path == paths[-1]:
                    con.execute("DROP TABLE IF EXISTS upgrading")  # done (_started)
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            if keys_off:
                con.execute(f"PRAGMA foreign_keys = {'ON' if keys_were else 'OFF'}")


@contextlib.contextmanager
def _one_at_a_time(cfg: Config):
    """Held through an upgrade: web, worker and copies start together, and one of them copies the catalog and upgrades
    it while the others wait, then find it done. (Each copying it for itself filled small disks in the middle of the
    upgrade.) The system lets go of it when the process ends, however it ends. Yields whether it is held: a file
    system without locks goes on without, and each migration still runs under the catalog's own write lock."""
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    with open(cfg.data_dir / LOCK, "a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                while True:
                    try:
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except PermissionError:  # another has it
                        time.sleep(0.1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX)
            held = True
        except OSError:
            held = False
        try:
            yield held
        finally:
            if held and os.name == "nt":
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def _started(con: sqlite3.Connection) -> sqlite3.Row | tuple | None:
    """The upgrade this catalog is in the middle of: (the version it had, the name of the copy made then), or None.
    It is written in the catalog itself, after the copy, so that a copy put back knows nothing of it."""
    if con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'upgrading'").fetchone() is None:
        return None
    return con.execute("SELECT from_version, copy FROM upgrading").fetchone()


def _back_up(con: sqlite3.Connection, cfg: Config, version: int, held: bool) -> Path | None:
    """A copy of the catalog as it is, before an update's migrations change it: <data>/backups/catalog-vN-<date>.db,
    the last KEEP of them kept. One for each upgrade, whatever copies are there: after someone went back to an older
    release, an earlier upgrade's copy knows nothing of what they did since. An upgrade that was cut short goes on
    with the copy it has: a copy of the half-upgraded catalog would open in neither release, and push out one that
    does. That holds when the copy isn't there any more too: moved to another disk, most likely, to make the room the
    upgrade needs. Returns the copy. held: no other process is at this (_one_at_a_time)."""
    folder = cfg.data_dir / BACKUPS
    begun = _started(con)
    before = folder / begun[1] if begun and (folder / begun[1]).is_file() else None
    if begun and (begun[0] < version or before is not None and 0 <= time.time() - before.stat().st_mtime < AGAIN):
        return before
    size = con.execute("PRAGMA page_count").fetchone()[0] * con.execute("PRAGMA page_size").fetchone()[0]
    part = folder / f".catalog-v{version}-{os.getpid()}-{threading.get_ident()}.part"  # each its own
    target = None
    try:
        folder.mkdir(exist_ok=True)
        for left in folder.glob(".catalog-v*.part") if held else ():  # by a copy cut off: a restart, a power cut
            remove_part(left)
        need, free = size + size // 10, shutil.disk_usage(folder).free  # the migrations need some room too
        if free < need:
            raise OSError(f"it needs about {need / 1e6:,.0f} MB, and {free / 1e6:,.0f} MB are free")
        dest = sqlite3.connect(part)
        try:
            con.backup(dest)
            whole = dest.execute("PRAGMA user_version").fetchone()[0] == version
        finally:
            dest.close()
        if not whole:  # another process upgraded it meanwhile: only where files can't be locked
            remove_part(part)
            return None
        name, n = f"catalog-v{version}-{time.strftime('%Y%m%d-%H%M%S')}", 1
        while (path := folder / f"{name}{f'-{n}' if n > 1 else ''}.db").exists():
            n += 1
        os.replace(part, path)
        target = path
        con.execute("BEGIN IMMEDIATE")
        con.execute("CREATE TABLE IF NOT EXISTS upgrading(from_version INTEGER NOT NULL, copy TEXT NOT NULL)")
        con.execute("DELETE FROM upgrading")
        con.execute("INSERT INTO upgrading VALUES (?, ?)", (version, target.name))
        con.commit()
    except (OSError, sqlite3.Error) as e:
        con.rollback()
        for leftover in (part, target):  # a whole copy too: each try would leave one more, on a disk short of room
            if leftover is not None:
                remove_part(leftover)
        raise ConfigError(f"Before upgrading the catalog, LineageBox makes a copy of it in {folder}, and that failed "
                          f"({e}). Nothing was changed. Make room there (the copy is as big as lineagebox.db), then "
                          f"start LineageBox again, or go on with the version you had.") from None

    def age(path):
        try:
            return path.stat().st_mtime
        except OSError:  # another process pruned it just now
            return 0

    if before is not None:  # of this same upgrade, tried before and not begun: the new copy has all it has
        before.unlink(missing_ok=True)
    for old in sorted((p for p in folder.glob("catalog-v*.db") if p != target), key=age)[:-(KEEP - 1)]:
        old.unlink(missing_ok=True)
    return target


def remove_part(part: Path) -> None:
    """Delete a copy that wasn't finished, with what SQLite keeps beside it while it writes."""
    for leftover in (part, part.with_name(part.name + "-journal"), part.with_name(part.name + "-wal")):
        try:
            leftover.unlink(missing_ok=True)
        except OSError:
            pass


def _statements(sql: str):
    """Split a script into statements (executescript would commit first, giving up the lock)."""
    buf = ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            yield buf
            buf = ""


def _module(path: Path):
    spec = importlib.util.spec_from_file_location(f"lineagebox.migrations.m{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
