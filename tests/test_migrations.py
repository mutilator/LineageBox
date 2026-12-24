"""Upgrading a catalog that has been in use: the copy made of it before, one an upgrade, whatever stops it half way;
the migrations that build a table again keep every row and id, and those that set markers for what is already there
(other apps' names, New for you) treat an old library as old."""
import dataclasses
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from lineagebox import db, outbox, settings
from lineagebox.config import ConfigError
from lineagebox.faces import STAGE_FACES


def older(cfg, tmp_path, upto: int):
    old = dataclasses.replace(cfg, data_dir=tmp_path / f"v{upto}")
    c = db.connect(old, migrate_schema=False)
    db.migrate(c, old, upto=upto)
    return old, c


def _photo(c, sha: str, folder_id: int | None = None) -> int:
    """A photo on the share, its faces looked for."""
    if folder_id is None:
        c.execute("INSERT OR IGNORE INTO folder(id, path, name) VALUES (1, 'lib', 'lib')")
        folder_id = 1
    image = c.execute("INSERT INTO image(sha256, format, stage) VALUES (?, 'jpeg', ?)", (sha, STAGE_FACES)).lastrowid
    c.execute("INSERT INTO file(path, folder_id, size, mtime, last_seen, image_id) VALUES (?, ?, 1, 0, 'x', ?)",
              (f"lib/{sha}.jpg", folder_id, image))
    return image


def test_names_to_the_thousandth_of_a_second_give_their_time(con, cfg):
    """Photos dated the start of the day by a file name with milliseconds take the name's time; the rest stay."""
    con.execute("INSERT INTO folder(id, path, name) VALUES (1, 'lib', 'lib')")
    midnight = "2016-08-11T00:00:00"
    rows = {  # name: (the photo's date, its source, the automatic one behind it)
        "IMG_20160811_182239123.jpg": (midnight, "filename", None),
        "20160811_182239456.jpg": ("2015-01-01T00:00:00", "user", midnight),
        "Screenshot_2016-08-11.png": (midnight, "filename", None),
        "IMG_20160811_182239789.jpg": (midnight, "folder", None)}
    for n, (name, (taken, source, auto)) in enumerate(rows.items(), 1):
        con.execute("""INSERT INTO image(id, sha256, format, taken_at, taken_at_source, auto_taken_at,
                                         auto_taken_at_source) VALUES (?, ?, 'jpeg', ?, ?, ?, ?)""",
                    (n, f"{n:064d}", taken, source, auto, auto and "filename"))
        con.execute("INSERT INTO file(path, folder_id, size, mtime, last_seen, image_id) VALUES (?, 1, 1, 0, 'x', ?)",
                    (f"lib/{name}", n))
    db._module(next(db.MIGRATIONS_DIR.glob("*_names_and_clocks.py")))._names(con)
    assert [tuple(r) for r in con.execute("SELECT taken_at, auto_taken_at FROM image ORDER BY id")] == [
        ("2016-08-11T18:22:39", None), ("2015-01-01T00:00:00", "2016-08-11T18:22:39"), (midnight, None),
        (midnight, None)]
    assert [r[0] for r in con.execute("SELECT image_id FROM search_stale ORDER BY 1")] == [1, 2]


def test_photos_a_camera_clock_put_in_the_future_go_back(cfg, tmp_path):
    """A camera's wrong dates that go on to every later photo stop at the first photo it put in the future: those from
    that one on have the camera's dates again, also behind a date set by hand, but not a date from somewhere else."""
    number = int(next(db.MIGRATIONS_DIR.glob("*_names_and_clocks.py")).name[:3])
    old, c = older(cfg, tmp_path, number - 1)
    now = datetime.now().replace(microsecond=0)
    at = lambda days: (now + timedelta(days=days)).isoformat()
    try:
        c.executemany("""INSERT INTO camera_clock(id, camera, first, last, pins, made_at) VALUES (?, ?, ?, ?, '[]', 'x')""",
                      [(1, "Cam", at(-900), "9999-12-31T23:59:59"), (2, "Other", at(-900), "9999-12-31T23:59:59")])
        rows = [("Cam", at(-170), "exif", None, None, at(-900)), ("Cam", at(728), "exif", None, None, at(-2)),
                ("Cam", "1999-07-01T00:00:00", "user", at(729), "exif", at(-1)),
                ("Other", at(-100), "exif", None, None, at(-300)), ("Cam", at(-5), "import", None, None, at(-1))]
        c.executemany("""INSERT INTO image(sha256, format, camera, taken_at, taken_at_source, auto_taken_at,
                                           auto_taken_at_source, camera_taken_at) VALUES (?, 'jpeg', ?, ?, ?, ?, ?, ?)""",
                      [(f"{n:064d}", *row) for n, row in enumerate(rows)])
        c.commit()
        db.migrate(c, old, upto=number)
        assert [tuple(r) for r in c.execute("SELECT taken_at, auto_taken_at, camera_taken_at FROM image ORDER BY id")] == [
            (at(-170), None, at(-900)), (at(-2), None, None), ("1999-07-01T00:00:00", at(-1), None),
            (at(-100), None, at(-300)), (at(-5), None, at(-1))]
        assert [r[0] for r in c.execute("SELECT right_at FROM camera_clock ORDER BY id")] == [at(-2), None]
    finally:
        c.close()


def test_papers_get_the_days_their_dates_mean(con):
    """A paper dated as letters write it is no longer undated; one that has its days keeps them."""
    papers = [("Thursday, June 4th, 1931", None, "1931-06-04"), ("Sept. 1912", None, "1912-09-01"),
              ("Sunday evening", None, None), ("June 4th, 1931", "1931-01-01", "1931-01-01"), (None, None, None)]
    for n, (written, first, _) in enumerate(papers, 1):
        con.execute("INSERT INTO image(id, sha256, format) VALUES (?, ?, 'jpeg')", (n, f"{n:064d}"))
        con.execute("""INSERT INTO document(image_id, kind, title, created_at, source, written, written_from, written_to)
                       VALUES (?, 'Letter', 'x', 'x', 'auto', ?, ?, ?)""", (n, written, first, first))
    db._module(next(db.MIGRATIONS_DIR.glob("*_names_and_clocks.py")))._papers(con)
    kept = con.execute("SELECT written, written_from, written_to FROM document ORDER BY image_id").fetchall()
    assert [(r[0], r[1]) for r in kept] == [(written, first) for written, _, first in papers]
    assert kept[1][2] == "1912-09-30"


# ---- the copy made before an upgrade ----------------------------------------------------------------------------------

BEFORE = 48  # the catalog version of an older release


def catalog(cfg, version=BEFORE):
    """The catalog as a release that knows up to this version opens it."""
    con = db.connect(cfg, migrate_schema=False)
    if con.execute("PRAGMA user_version").fetchone()[0] < version:
        db.migrate(con, cfg, upto=version)
    return con


def add(con, name):
    con.execute("INSERT INTO person(name) VALUES (?)", (name,))
    con.commit()


def kept_before(cfg):
    """The copies made before upgrades, oldest first: the version and the people of each."""
    out = []
    for path in sorted((cfg.data_dir / db.BACKUPS).glob("catalog-v*.db")):
        c = sqlite3.connect(path)
        assert not c.execute("SELECT 1 FROM sqlite_master WHERE name = 'upgrading'").fetchone()
        out.append((c.execute("PRAGMA user_version").fetchone()[0], {r[0] for r in c.execute("SELECT name FROM person")}))
        c.close()
    return out


def stops_at(monkeypatch, con, version, error):
    """The upgrade stops with this error when the catalog is at version, before the migration after it."""
    statements = db._statements

    def cut(sql):
        if con.execute("PRAGMA user_version").fetchone()[0] == version:
            raise error
        return statements(sql)
    monkeypatch.setattr(db, "_statements", cut)


def test_every_upgrade_has_its_own_copy(cfg):
    """Upgraded, then back to the copy made before it (docs/install.md), weeks of work, and upgraded again: the work
    of those weeks is in a copy too, though one of that catalog version is there already."""
    con = catalog(cfg)
    add(con, "Ann Miller")
    db.migrate(con, cfg)
    con.close()
    [first] = (cfg.data_dir / db.BACKUPS).glob("catalog-v*.db")
    for end in ("", "-wal", "-shm"):
        cfg.db_path.with_name(cfg.db_path.name + end).unlink(missing_ok=True)
    shutil.copy(first, cfg.db_path)
    os.rename(first, first.with_name(f"catalog-v{BEFORE}-20260101-080000.db"))  # made weeks ago
    con = catalog(cfg)
    add(con, "Bob Baker")
    db.migrate(con, cfg)
    con.close()
    assert kept_before(cfg) == [(BEFORE, {"Ann Miller"}), (BEFORE, {"Ann Miller", "Bob Baker"})]
    db.connect(cfg).close()  # nothing to upgrade: no copy
    assert len(kept_before(cfg)) == 2


def test_the_catalog_is_read_as_memory(cfg):
    """Every connection reads the catalog mapped, a member's and the upgrade's too, and what one writes the others
    read; a catalog that shrinks under them is read on."""
    con = db.connect(cfg)
    other = db.connect(cfg, migrate_schema=False)
    assert con.execute("PRAGMA mmap_size").fetchone()[0] == other.execute("PRAGMA mmap_size").fetchone()[0] == db.MAPPED
    con.executemany("INSERT INTO person(name, notes) VALUES (?, ?)", ((f"Ann Miller {n}", "x" * 900) for n in range(3000)))
    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert other.execute("SELECT count(*), sum(length(notes)) FROM person").fetchone()[:] == (3000, 2_700_000)
    con.execute("DELETE FROM person WHERE id > 1")
    con.commit()
    con.execute("VACUUM")
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert [r[0] for r in other.execute("SELECT name FROM person")] == ["Ann Miller 0"]
    assert other.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    other.close()
    con.close()


def test_an_upgrade_cut_short_goes_on_with_the_copy_it_has(cfg, monkeypatch):
    """The disk had room for one copy and filled up half way. The next start needs no room for another, of the
    half-upgraded catalog, and says until then which file to keep."""
    con = catalog(cfg, 18)
    add(con, "Ann Miller")
    with monkeypatch.context() as m:
        stops_at(m, con, 21, sqlite3.OperationalError("database or disk is full"))
        with pytest.raises(sqlite3.OperationalError, match="Make room .* but keep .*catalog-v18-"):
            db.migrate(con, cfg)
    con.close()
    assert kept_before(cfg) == [(18, {"Ann Miller"})]
    monkeypatch.setattr(db.shutil, "disk_usage", lambda path: SimpleNamespace(free=0))
    con = db.connect(cfg)
    assert con.execute("PRAGMA user_version").fetchone()[0] > 21
    assert not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'upgrading'").fetchone()
    con.close()
    assert kept_before(cfg) == [(18, {"Ann Miller"})]


def test_an_upgrade_goes_on_when_its_copy_was_moved_to_make_room(cfg, monkeypatch, tmp_path):
    """The disk filled up half way, and the biggest file to move off it was the copy, kept as the message asks: what is
    left of the upgrade makes no other, of the half-upgraded catalog, for which there would be no room again."""
    con = catalog(cfg, 18)
    add(con, "Ann Miller")
    with monkeypatch.context() as m:
        stops_at(m, con, 21, sqlite3.OperationalError("database or disk is full"))
        with pytest.raises(sqlite3.OperationalError):
            db.migrate(con, cfg)
    [copy] = (cfg.data_dir / db.BACKUPS).glob("catalog-v*.db")
    shutil.move(copy, tmp_path / copy.name)
    monkeypatch.setattr(db.shutil, "disk_usage", lambda path: SimpleNamespace(free=1000))
    db.migrate(con, cfg)
    assert con.execute("SELECT name FROM person").fetchone()[0] == "Ann Miller" and kept_before(cfg) == []
    assert not con.execute("SELECT 1 FROM sqlite_master WHERE name = 'upgrading'").fetchone()
    con.close()


def test_a_copy_that_comes_to_nothing_is_taken_away(cfg):
    """Another program holds the catalog as the upgrade begins: the copy just made goes again, or each start tried
    after this one would leave one more on the disk."""
    con, other = catalog(cfg), sqlite3.connect(cfg.db_path)
    other.execute("BEGIN IMMEDIATE")
    con.execute("PRAGMA busy_timeout = 50")
    with pytest.raises(ConfigError, match="locked.*Nothing was changed"):
        db.migrate(con, cfg)
    assert list((cfg.data_dir / db.BACKUPS).iterdir()) == []
    other.close()
    db.migrate(con, cfg)
    assert len(kept_before(cfg)) == 1
    con.close()


def test_going_back_before_the_first_change_forgets_the_upgrade(cfg, monkeypatch):
    """A newer release copied the catalog and stopped before changing it; the release before it, put back, goes on with
    a whole catalog. Its processes start together, and each may be the one to find that out."""
    con = db.connect(cfg)
    con.execute("CREATE TABLE upgrading(from_version INTEGER NOT NULL, copy TEXT NOT NULL)")
    con.execute("INSERT INTO upgrading VALUES (1, 'catalog-v1-20260101-080000.db')")
    con.commit()
    started = db._started

    def seen_by_both(c):
        found = started(c)
        other = sqlite3.connect(cfg.db_path)
        other.execute("DROP TABLE upgrading")  # the other was a moment faster
        other.close()
        return found
    with monkeypatch.context() as m:
        m.setattr(db, "_started", seen_by_both)
        db.migrate(con, cfg)
    assert db._started(con) is None
    con.close()


def test_an_upgrade_tried_again_and_again_keeps_the_real_copies(cfg, monkeypatch):
    """Stopped at three places, and before its first migration by one that fails: the copies of earlier upgrades stay,
    and there is one copy of this one."""
    folder = cfg.data_dir / db.BACKUPS
    con = catalog(cfg, 18)
    folder.mkdir()
    for name in ("catalog-v9-20250101-080000.db", "catalog-v12-20250601-080000.db"):
        shutil.copy(cfg.db_path, folder / name)
        os.utime(folder / name, (1_700_000_000,) * 2)
    for at in (18, 18, 18, 18, 22, 34, 41):
        with monkeypatch.context() as m:
            stops_at(m, con, at, KeyboardInterrupt())  # the container is stopped here
            with pytest.raises(KeyboardInterrupt):
                db.migrate(con, cfg)
        for path in folder.glob("catalog-v18-*.db"):  # an hour passes before the next start
            os.utime(path, (path.stat().st_mtime - 3600,) * 2)
    db.migrate(con, cfg)
    con.close()
    assert sorted(p.name.split("-")[1] for p in folder.glob("catalog-v*.db")) == ["v12", "v18", "v9"]


def test_no_upgrade_begins_without_room_for_the_copy(cfg, monkeypatch):
    con = catalog(cfg)
    monkeypatch.setattr(db.shutil, "disk_usage", lambda path: SimpleNamespace(free=1000))
    with pytest.raises(ConfigError, match="Nothing was changed. Make room there"):
        db.migrate(con, cfg)
    assert con.execute("PRAGMA user_version").fetchone()[0] == BEFORE and kept_before(cfg) == []
    con.close()


def test_a_copy_cut_off_is_cleared_away_by_the_next_upgrade(cfg):
    con = catalog(cfg)
    folder = cfg.data_dir / db.BACKUPS
    folder.mkdir()
    for end in (".part", ".part-journal"):  # as a killed process leaves them
        (folder / f".catalog-v{BEFORE}-1-140000000000000{end}").write_bytes(b"half a copy")
    db.migrate(con, cfg)
    con.close()
    assert not list(folder.glob(".catalog-v*")) and len(kept_before(cfg)) == 1


START = """
import sys, time
from pathlib import Path
from lineagebox import db
from lineagebox.config import Config
root = Path(sys.argv[1])
back_up = db._back_up
def slowly(*args):  # the others have started by the time this one goes on
    time.sleep(1)
    return back_up(*args)
db._back_up = slowly
db.connect(Config(share_root=root, folders=("lib",), data_dir=root / "data")).close()
"""


def test_processes_started_together_make_one_copy(cfg):
    """Web, worker and copies start at the same moment: one copies the catalog and upgrades it, the others wait."""
    con = catalog(cfg, 18)
    add(con, "Ann Miller")
    con.close()
    started = [subprocess.Popen([sys.executable, "-c", START, str(cfg.share_root)],
                                cwd=Path(db.__file__).parents[1]) for _ in range(3)]
    assert [p.wait(120) for p in started] == [0, 0, 0]
    assert kept_before(cfg) == [(18, {"Ann Miller"})]
    con = db.connect(cfg)
    assert con.execute("SELECT name FROM person").fetchone()[0] == "Ann Miller"
    con.close()


# ---- what the migrations keep ------------------------------------------------------------------------------------------

def test_shares_are_kept_whole_when_albums_can_be_shared_too(cfg, tmp_path):
    """028 builds share again (its CHECK gains album_id): every share, with its id, who made it and whom with."""
    old, c = older(cfg, tmp_path, 27)
    try:
        c.execute("INSERT INTO account(id, email, role, created_at) VALUES (1, 'sam@example.com', 'admin', 'x'), "
                  "(2, 'cora@example.com', 'member', 'x')")
        folder = c.execute("INSERT INTO folder(path, name) VALUES ('lib/Picnic', 'Picnic')").lastrowid
        photo = _photo(c, "a" * 64, folder)
        tour = c.execute("INSERT INTO tour(name, spec, created_at, account_id) "
                         "VALUES ('Summer', '{}', 'x', 2)").lastrowid
        rows = [(4, 1, folder, None, None, None, "2026-01-01"), (9, 2, None, photo, None, 1, "2026-01-02"),
                (17, 2, None, None, tour, None, "2026-01-03")]
        c.executemany("INSERT INTO share(id, account_id, folder_id, image_id, tour_id, with_id, created_at) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        c.commit()
        db.migrate(c, old, upto=28)
        assert [tuple(r) for r in c.execute("SELECT id, account_id, folder_id, image_id, tour_id, with_id, created_at "
                                            "FROM share ORDER BY id")] == rows
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        album = c.execute("INSERT INTO album(name, created_at, changed_at) VALUES ('Zoo', 'x', 'x')").lastrowid
        c.execute("INSERT INTO share(account_id, album_id, created_at) VALUES (1, ?, 'x')", (album,))
        with pytest.raises(Exception):  # still one thing a share is of
            c.execute("INSERT INTO share(account_id, album_id, tour_id, created_at) VALUES (1, ?, ?, 'x')",
                      (album, tour))
        with pytest.raises(Exception):  # and once
            c.execute("INSERT INTO share(account_id, album_id, created_at) VALUES (2, ?, 'y')", (album,))
        c.rollback()
        c.execute("DELETE FROM tour WHERE id = ?", (tour,))  # its share still goes with it
        assert not c.execute("SELECT 1 FROM share WHERE tour_id = ?", (tour,)).fetchone()
    finally:
        c.close()


def test_a_share_table_changed_since_is_never_built_again_without_it(cfg, tmp_path):
    """028 rebuilds share from the columns 019 made: a column added since would be lost, so it refuses, and the
    catalog stays as it was."""
    old, c = older(cfg, tmp_path, 27)
    try:
        c.execute("ALTER TABLE share ADD COLUMN note TEXT")
        c.commit()
        with pytest.raises(RuntimeError, match="share's columns"):
            db.migrate(c, old, upto=28)
        assert c.execute("PRAGMA user_version").fetchone()[0] == 27
        assert "note" in [r[1] for r in c.execute("PRAGMA table_info(share)")]
    finally:
        c.close()


def test_an_old_library_is_not_news_when_new_for_you_comes(cfg, tmp_path):
    """031: the photos and damaged files a catalog had before New for you aren't told of; what comes after is."""
    old, c = older(cfg, tmp_path, 30)
    try:
        for n in range(3):
            _photo(c, f"{n}" * 64)
        c.execute("UPDATE file SET checked_at = '2026-11-01T10:00:00', damage = 'cut short' WHERE id = 1")
        c.commit()
        db.migrate(c, old)
        cfg_now = settings.current(c, old)
        assert outbox.after_pass(c, cfg_now) == 0
        assert not c.execute("SELECT 1 FROM outbox").fetchone()
        new = _photo(c, "n" * 64)
        c.execute("UPDATE file SET checked_at = '2026-11-08T10:00:00', damage = 'cut short' WHERE image_id = ?", (new,))
        c.commit()
        assert outbox.after_pass(c, cfg_now) == 2
        told = {r["kind"]: json.loads(r["data"]) for r in c.execute("SELECT kind, data FROM outbox")}
        assert told == {"new_photos": {"ids": [new]}, "damaged": {"files": 1}}
    finally:
        c.close()


def test_a_new_catalog_tells_nothing_of_its_first_reading(cfg, tmp_path):
    """031 on an empty catalog: the whole library read the first time is all new, so none of it is news."""
    old, c = older(cfg, tmp_path, 30)
    try:
        db.migrate(c, old)
        assert settings.get(c, outbox.PHOTOS_AFTER) == 0 and settings.get(c, outbox.DAMAGE_AFTER) == ""
        for n in range(2):
            _photo(c, f"{n}" * 64)
        c.commit()
        assert outbox.new_photos(c, settings.current(c, old)) == 0
        assert settings.get(c, outbox.PHOTOS_AFTER) == 2
    finally:
        c.close()


def test_the_only_admins_albums_and_tours_become_theirs(cfg, tmp_path):
    """039: with one admin, the albums and tours with no account are that admin's, so a partner sees them like the
    rest (access.partner_shares); with several admins there is no telling whose they are, and they stay as they are."""
    old, c = older(cfg, tmp_path, 38)
    try:
        c.execute("INSERT INTO account(id, email, role, created_at) VALUES (1, 'sam@example.com', 'admin', 'x'), "
                  "(2, 'cora@example.com', 'member', 'x')")
        c.execute("INSERT INTO album(id, name, created_at, changed_at) VALUES (1, 'Admins', 'x', 'x')")
        c.execute("INSERT INTO album(id, name, created_at, changed_at, account_id) VALUES (2, 'Cora', 'x', 'x', 2)")
        c.execute("INSERT INTO tour(id, name, spec, created_at) VALUES (1, 'Admins', '{}', 'x')")
        c.execute("INSERT INTO tour(id, name, spec, created_at, account_id) VALUES (2, 'Cora', '{}', 'x', 2)")
        c.commit()
        db.migrate(c, old, upto=39)
        assert dict(c.execute("SELECT id, account_id FROM album").fetchall()) == {1: 1, 2: 2}
        assert dict(c.execute("SELECT id, account_id FROM tour").fetchall()) == {1: 1, 2: 2}
    finally:
        c.close()
    old, c = older(cfg, tmp_path / "two admins", 38)
    try:
        c.execute("INSERT INTO account(id, email, role, created_at) VALUES (1, 'sam@example.com', 'admin', 'x'), "
                  "(2, 'nell@example.com', 'admin', 'x')")
        c.execute("INSERT INTO album(id, name, created_at, changed_at) VALUES (1, 'Admins', 'x', 'x')")
        c.execute("INSERT INTO tour(id, name, spec, created_at) VALUES (1, 'Admins', '{}', 'x')")
        c.commit()
        db.migrate(c, old, upto=39)
        assert c.execute("SELECT account_id FROM album").fetchone()[0] is None
        assert c.execute("SELECT account_id FROM tour").fetchone()[0] is None
    finally:
        c.close()


def test_photos_dated_a_day_there_never_was_are_put_right(cfg, tmp_path):
    """A folder's slip ("6.31.15") had dated its photos June 31, which no page could show."""
    old, c = older(cfg, tmp_path, 51)
    try:
        saved = datetime.fromtimestamp(86400 * 365 * 40).isoformat(timespec="seconds")
        dates = {"2015-06-31T00:00:00": "2015-06-01T00:00:00", "2015-13-01T00:00:00": "2015-01-01T00:00:00",
                 "2015-06-30T10:20:30": "2015-06-30T10:20:30", "1923-05-01T00:00:00": "1923-05-01T00:00:00",
                 "12015-01-01T00:00:00": saved, "0085-06-01T00:00:00": saved}  # a year there never was: the file's time
        photos = {}
        for n, taken in enumerate(dates):
            photos[taken] = _photo(c, f"{n:064d}")
            c.execute("UPDATE image SET taken_at = ?, taken_at_source = 'folder' WHERE id = ?", (taken, photos[taken]))
        c.execute("UPDATE file SET mtime = ?", (86400 * 365 * 40,))
        others = {}
        for source in ("exif", "filename", "copy", "mtime", "import"):  # dates that can be so, whoever gave them
            others[source] = _photo(c, source.ljust(64, "0"))
            c.execute("UPDATE image SET taken_at = '1799-12-31T23:59:59', taken_at_source = ? WHERE id = ?",
                      (source, others[source]))
        behind = _photo(c, "b" * 64)  # behind a date set by hand, which stays
        c.execute("""UPDATE image SET taken_at = '1990-06-15T00:00:00', taken_at_source = 'user',
                     auto_taken_at = '2015-02-30T00:00:00', auto_taken_at_source = 'folder' WHERE id = ?""", (behind,))
        c.execute("INSERT INTO folder(path, name, year, month, day) VALUES ('a', 'a', 2015, 6, 31), "
                  "('b', 'b', 2015, 13, NULL), ('c', 'c', 2015, 6, 30), ('d', 'd', 85, 6, 3), ('e', 'e', 1985, NULL, NULL)")
        c.commit()
        db.migrate(c, old)
        for taken, now in dates.items():
            row = c.execute("SELECT taken_at, taken_at_source FROM image WHERE id = ?", (photos[taken],)).fetchone()
            assert tuple(row) == (now, "mtime" if now == saved else "folder")
        stale = {r[0] for r in c.execute("SELECT image_id FROM search_stale")}
        assert stale == {behind} | {photos[taken] for taken, now in dates.items() if now != taken}
        for source, image_id in others.items():
            assert tuple(c.execute("SELECT taken_at, taken_at_source FROM image WHERE id = ?", (image_id,)).fetchone()) \
                == ("1799-12-31T23:59:59", source)
        assert tuple(c.execute("SELECT taken_at, auto_taken_at FROM image WHERE id = ?", (behind,)).fetchone()) == \
            ("1990-06-15T00:00:00", "2015-02-01T00:00:00")
        assert [tuple(r) for r in c.execute("SELECT year, month, day FROM folder WHERE path < 'l' ORDER BY path")] == \
            [(2015, 6, None), (2015, None, None), (2015, 6, 30), (None, 6, 3), (1985, None, None)]
    finally:
        c.close()


def test_a_model_kept_as_latest_goes_by_its_short_name(cfg, tmp_path):
    """Kept as "gemma3:latest" is gemma3 to Ollama, and nothing made under the longer name is made again."""
    old, c = older(cfg, tmp_path, 51)
    try:
        one, both = _photo(c, "1" * 64), _photo(c, "2" * 64)
        c.executemany("INSERT INTO analysis(image_id, model, prompt_version, created_at, caption, raw_json) "
                      "VALUES (?, ?, 1, ?, ?, '{}')",
                      [(one, "gemma3:latest", "2026-01-01", "a cat"), (both, "gemma3", "2026-01-01", "older"),
                       (both, "gemma3:latest", "2026-02-01", "newer"), (both, "qwen3.5:4b", "2026-03-01", "another")])
        c.execute("INSERT INTO embedding(image_id, model, text_sha, vector, made_at) "
                  "VALUES (?, 'words:latest', '', '', '')", (one,))
        settings.put(c, "ollama_model", "gemma3:latest", commit=False)
        c.commit()
        db.migrate(c, old)
        assert [tuple(r) for r in c.execute("SELECT image_id, model, caption FROM analysis ORDER BY image_id, model")] \
            == [(one, "gemma3", "a cat"), (both, "gemma3", "newer"), (both, "qwen3.5:4b", "another")]
        assert c.execute("SELECT model FROM embedding").fetchone()[0] == "words"
        assert settings.current(c, old).ollama_model == "gemma3"
    finally:
        c.close()


def test_papers_that_missed_a_change_are_put_right(cfg, tmp_path):
    """Papers whose pages came or went since they were summed up are summed up again, and those whose names were
    matched wrongly: no others, and never those the family summed up. Files left out by mistake are read again."""
    old, c = older(cfg, tmp_path, 51)
    try:
        ids = [_photo(c, f"{n:064d}") for n in range(12)]
        joined, page, alone, theirs, clipping, bens, read_since, uploaded, whole, back, fewer, put_back = ids
        for paper in (joined, alone, theirs, clipping, bens, read_since, whole, fewer, put_back):
            c.execute("""INSERT INTO document(image_id, kind, title, created_at, source, card_at, card_model)
                         VALUES (?, 'Letter', 'A letter', 'x', 'auto', '2026-12-01T10:00:00', ?)""",
                      (paper, "family" if paper == theirs else "m"))
            c.execute("""INSERT INTO paper_page(paper_id, n, image_id, text, read_at)
                         VALUES (?, 1, ?, 'Dear Ada', '2026-12-01T09:00:00')""", (paper, paper))
        for paper, image, when in ((joined, page, "2026-12-02T08:00:00"), (theirs, uploaded, "2026-12-02T08:00:00"),
                                   (whole, back, "2026-12-01T08:00:00")):  # put together before it was summed up
            c.execute("INSERT INTO paper_page(paper_id, n, image_id, text) VALUES (?, 2, ?, 'Love, Ben')",
                      (paper, image))
            c.execute("INSERT INTO paper_check(image_id, is_paper, by, at) VALUES (?, 1, 'user', ?)", (image, when))
        for paper, undone in ((fewer, None), (put_back, "2026-12-03T09:00:00")):
            c.execute("""INSERT INTO change_log(at, kind, summary, undo, undone_at) VALUES ('2026-12-03T08:00:00',
                         'documents', 'Took page 2 out of a document', ?, ?)""",
                      (json.dumps({"before": {"paper_page": {f"[{paper}, 2]": {"paper_id": paper, "n": 2}}},
                                   "after": {}}), undone))
        c.execute("UPDATE paper_page SET read_at = '2026-12-01T11:00:00' WHERE paper_id = ?", (read_since,))
        c.execute("INSERT INTO person(id, name) VALUES (1, 'John Miller'), (2, 'Ben Baker, Jr.'), (3, 'Ada Miller')")
        c.execute("UPDATE person SET sex = 'female' WHERE id = 3")
        c.executemany("INSERT INTO paper_person(paper_id, person_id, role, name, state, at) "
                      "VALUES (?, ?, 'named', ?, ?, 'x')",
                      [(clipping, 1, "Mrs. John Miller", "auto"), (bens, 2, "Ben Baker", "auto"),
                       (alone, 3, "Mrs. Ada Miller", "auto"), (alone, 2, "Ben Baker Jr", "auto"),
                       (alone, 1, "Mrs. John Miller", "user")])
        c.execute("INSERT INTO retry(stage, item_id, attempts, failed_at, next_at) VALUES ('papers', ?, 3, 'x', 0)",
                  (joined,))
        # files left out: a web page and a Word file read again; a text file, and one someone uploaded, are not
        c.execute("INSERT INTO account(id, email, role, created_at) VALUES (1, 'sam@example.com', 'admin', 'x')")
        for n, (fmt, error) in enumerate((("html", "not a paper: too few words"), ("docx", "paper: damaged"),
                                          ("txt", "not a paper: too few words"), ("docx", "paper: damaged")), 90):
            image = _photo(c, f"{n:064d}")
            c.execute("UPDATE image SET media = 'document', format = ?, error = ? WHERE id = ?", (fmt, error, image))
        c.execute("INSERT INTO upload(image_id, account_id, uploaded_at) VALUES (?, 1, 'x')", (image,))
        c.execute("DELETE FROM search_stale")
        c.commit()
        db.migrate(c, old)
        again = {r[0] for r in c.execute("SELECT image_id FROM document WHERE card_at IS NULL")}
        assert again == {joined, clipping, bens, read_since, fewer}
        assert {r[0] for r in c.execute("SELECT image_id FROM search_stale")} >= {joined, theirs}
        assert not c.execute("SELECT 1 FROM retry").fetchone()
        assert [r[0] for r in c.execute("SELECT error FROM image WHERE error IS NOT NULL ORDER BY id")] == \
            ["not a paper: too few words", "paper: damaged"]
        assert c.execute("SELECT count(*) FROM file WHERE image_id IS NULL").fetchone()[0] == 2
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        c.close()


def test_videos_a_missing_share_was_held_against_are_tried_again(cfg, tmp_path):
    """What ffmpeg said while the disk or share was away was kept as if the videos were damaged or silent. Those
    are forgotten, to be tried again; videos ffmpeg really can't read, and what Whisper answered, stay as they were."""
    old, c = older(cfg, tmp_path, 51)
    try:
        gone = "Error opening input files: No such file or directory"
        for n, error in enumerate((gone, "/photos/a.mts: Input/output error", "Invalid data found", None)):
            image = _photo(c, f"{n:064d}")
            c.execute("UPDATE image SET media = 'video', playable = ? WHERE id = ?",
                      (f"failed: {error}" if error else "copy", image))
            raw = {"error": error, "segments": []} if error else {"segments": [], "duration": 3}
            c.execute("""INSERT INTO transcript(image_id, model, version, created_at, text, segments, raw)
                         VALUES (?, ?, 1, 'x', '', '[]', ?)""", (image, "" if error else "turbo", json.dumps(raw)))
            c.execute("INSERT INTO video_chapters VALUES (?, 1, 'x', '[]', ?)", (image, error))
            c.execute("""INSERT INTO story(image_id, file, mime, bytes, at, heard, raw, model)
                         VALUES (?, ?, 'audio/wav', 1, 'x', '', ?, ?)""",
                      (image, f"{n}.wav", json.dumps(raw), "" if error else "turbo"))
        broken = [_photo(c, f"{n:064d}") for n in (7, 8, 9)]
        for image, error in zip(broken, (gone, "moov atom not found", gone)):
            c.execute("UPDATE image SET media = 'video', error = ? WHERE id = ?", (f"video: {error}", image))
        ada = c.execute("INSERT INTO person(name) VALUES ('Ada Miller')").lastrowid
        c.execute("INSERT INTO image_person VALUES (?, ?, 'x')", (broken[2], ada))  # said to be in it: not forgotten
        elsewhere = _photo(c, f"{10:064d}")  # sent to a wrong address
        c.execute("UPDATE image SET playable = ? WHERE id = ?", ("failed: [out#0/mp4] Nothing was written into output file, "
                  "because at least one of its streams received no packets.", elsewhere))  # a disk with no room at all
        c.execute("""INSERT INTO transcript(image_id, model, version, created_at, text, segments, raw)
                     VALUES (?, '', 1, 'x', '', '[]', ?)""", (elsewhere, json.dumps({"error": "HTTP 404", "segments": []})))
        c.commit()
        db.migrate(c, old)
        for table in ("transcript", "video_chapters"):
            assert [r[0] for r in c.execute(f"SELECT image_id FROM {table} ORDER BY image_id")] == [3, 4]
        assert [r[0] for r in c.execute("SELECT heard FROM story ORDER BY id")] == [None, None, "", ""]
        assert [r[0] for r in c.execute("SELECT playable FROM image WHERE id < 5 ORDER BY id")] == [
            "needed", "needed", "failed: Invalid data found", "copy"]
        assert c.execute("SELECT playable FROM image WHERE id = ?", (elsewhere,)).fetchone()[0] == "needed"
        assert [r[0] for r in c.execute("SELECT id FROM image WHERE id > 4")] == [broken[1], broken[2], elsewhere]
        assert c.execute("SELECT count(*) FROM file WHERE image_id IS NULL").fetchone()[0] == 1
    finally:
        c.close()


def test_ids_of_people_removed_before_are_not_given_again(cfg, tmp_path):
    """The tables of people and what goes with them are built again whole, and count on from every id a change keeps
    for its undo."""
    number = int(next(db.MIGRATIONS_DIR.glob("*_ids_not_given_again.py")).name[:3])
    old, c = older(cfg, tmp_path, number - 1)
    try:
        photo = _photo(c, "a" * 64)
        ruth, ada = (c.execute("INSERT INTO person(name) VALUES (?)", (name,)).lastrowid
                     for name in ("Ruth Baker", "Ada Baker"))
        c.execute("INSERT INTO face(image_id, x1, y1, x2, y2, embedding, person_id, assigned_by) "
                  "VALUES (?, 0, 0, 1, 1, x'00', ?, 'user')", (photo, ruth))
        c.execute("INSERT INTO parent(child_id, parent_id) VALUES (?, ?)", (ada, ruth))
        c.execute("INSERT INTO event(person_id, tag, date, sort_date) VALUES (?, 'BIRT', '1950', '1950')", (ruth,))
        c.execute("INSERT INTO document(image_id, kind, title, created_at) VALUES (?, 'Letter', 'x', 'x')", (photo,))
        c.execute("INSERT INTO paper_person(paper_id, person_id, role, state, at) VALUES (?, ?, 'named', 'user', 'x')",
                  (photo, ada))
        removed = {"before": {"person": {"[7]": {"id": 7}}, "event": {"[9]": {"id": 9}}}, "after": {"person": {}}}
        c.execute("INSERT INTO change_log(at, kind, summary, undo) VALUES ('x', 'people', 'Removed Tom', ?)",
                  (json.dumps(removed),))
        c.execute("DELETE FROM search_stale")
        c.commit()

        def shape():
            return {tuple(r) for r in c.execute("""SELECT type, name, tbl_name FROM sqlite_master
                                                   WHERE name NOT LIKE 'sqlite_%'""")}
        was = shape()
        rows = {t: [tuple(r) for r in c.execute(f"SELECT * FROM {t}")] for t in ("person", "event", "face")}
        c.execute("PRAGMA foreign_keys = ON")
        db.migrate(c, old, upto=number)
        assert was <= shape()  # every table, index and trigger is still there
        assert {t: [tuple(r)[:len(rows[t][0])] for r in c.execute(f"SELECT * FROM {t}")] for t in rows} == rows
        assert c.execute("SELECT image_id FROM search_stale").fetchall()[0][0] == photo  # found by the name she has now
        assert [c.execute(f"PRAGMA {p}").fetchone()[0] for p in ("foreign_keys", "legacy_alter_table")] == [1, 0]
        zoe = c.execute("INSERT INTO person(name) VALUES ('Zoe Baker')").lastrowid
        assert zoe == 8 and c.execute("INSERT INTO event(person_id, tag) VALUES (?, 'BIRT')", (zoe,)).lastrowid == 10
        c.execute("UPDATE face SET person_id = NULL")
        c.execute("DELETE FROM person WHERE id IN (?, ?)", (zoe, ruth))  # what points to them still goes with them
        assert c.execute("SELECT count(*) FROM event").fetchone()[0] == c.execute(
            "SELECT count(*) FROM parent").fetchone()[0] == 0
        assert c.execute("INSERT INTO person(name) VALUES ('Cora Miller')").lastrowid == 9
    finally:
        c.close()


def test_documents_with_no_page_get_theirs(cfg, tmp_path):
    """Scans a family tree's import made documents had no page: each gets it, before the pages put with it since."""
    old, c = older(cfg, tmp_path, 51)
    try:
        bare, since, whole, p1, p2, p3 = (_photo(c, k * 64) for k in "abcdef")
        pdf = c.execute("INSERT INTO image(sha256, format, media) VALUES ('p', 'pdf', 'document')").lastrowid
        c.executemany("INSERT INTO document(image_id, kind, title, created_at) VALUES (?, 'Other', 'x', 'x')",
                      [(i,) for i in (bare, since, whole, pdf)])
        c.executemany("INSERT INTO paper_page(paper_id, n, image_id, text) VALUES (?, ?, ?, ?)", [
            (since, 1, p1, "one"), (since, 2, p2, "two"), (whole, 1, whole, "own"), (whole, 2, p3, "next"),
            (pdf, 1, None, "words")])
        c.executemany("INSERT INTO person(id, name) VALUES (?, ?)", [(1, "Ada Miller"), (2, "Ben Baker")])
        c.executemany("""INSERT INTO paper_person(paper_id, person_id, role, state, at, pages)
                         VALUES (?, ?, 'named', 'user', 'x', ?)""",
                      [(since, 1, "[1, 2]"), (since, 2, None), (whole, 1, "[2]")])
        c.commit()
        db.migrate(c, old)
        pages = lambda i: [tuple(r) for r in c.execute(  # noqa: E731
            "SELECT n, image_id, text FROM paper_page WHERE paper_id = ? ORDER BY n", (i,))]
        assert pages(bare) == [(1, bare, None)]
        assert pages(since) == [(1, since, None), (2, p1, "one"), (3, p2, "two")]
        assert pages(whole) == [(1, whole, "own"), (2, p3, "next")] and pages(pdf) == [(1, None, "words")]
        on = {(r[0], r[1]): r[2] and json.loads(r[2]) for r in c.execute(
            "SELECT paper_id, person_id, pages FROM paper_person")}
        assert on == {(since, 1): [2, 3], (since, 2): None, (whole, 1): [2]}
    finally:
        c.close()


def test_a_library_described_before_keeps_its_model_when_the_default_changes(cfg, tmp_path):
    """047: a library whose photos ministral-3 described keeps it, as if chosen on the Settings page, rather than
    describing every photo again with the new default; a model someone chose, or a library not described yet, is left
    to its choice or to the new default."""
    assert cfg.ollama_model == "qwen3.5:4b"

    def described(where, models, model_cfg=cfg, chosen=None):
        old, c = older(model_cfg, where, 46)
        for n, model in enumerate(models):
            image = _photo(c, f"{n:064d}")
            c.execute("INSERT INTO analysis(image_id, model, prompt_version, created_at, raw_json) "
                      "VALUES (?, ?, 1, 'x', '{}')", (image, model))
        if chosen:
            settings.put(c, "ollama_model", chosen, commit=False)
        c.commit()
        db.migrate(c, old, upto=47)
        try:
            return settings.get(c, "ollama_model"), settings.current(c, old).ollama_model
        finally:
            c.close()

    assert described(tmp_path / "a", ["ministral-3", "ministral-3", "gemma3:12b"]) == ("ministral-3", "ministral-3")
    assert described(tmp_path / "b", []) == (None, "qwen3.5:4b")
    assert described(tmp_path / "c", ["qwen3.5:4b", "qwen3.5:4b", "ministral-3"]) == (None, "qwen3.5:4b")
    assert described(tmp_path / "d", ["ministral-3"], chosen="gemma3:12b") == ("gemma3:12b", "gemma3:12b")
    in_toml = dataclasses.replace(cfg, ollama_model="llava:13b")
    assert described(tmp_path / "e", ["ministral-3"], model_cfg=in_toml) == (None, "llava:13b")


def test_news_goes_on_above_what_was_seen_before(cfg, tmp_path):
    """The events keep their numbers and what they are of, and the next one's is above every number seen, also
    where the events were cleared away and numbered from 1 again since."""
    old, c = older(cfg, tmp_path, 51)
    try:
        photo = _photo(c, "a" * 64)
        c.execute("INSERT INTO outbox(id, at, kind, image_id, data) VALUES (2, '2026-12-01T10:00:00', 'share', ?, "
                  "'{\"x\": 1}')", (photo,))
        c.execute("INSERT INTO outbox_seen(account_id, seen_id) VALUES (0, 300)")
        c.commit()
        db.migrate(c, old)
        assert tuple(c.execute("SELECT id, kind, image_id, data FROM outbox").fetchone()) == (
            2, "share", photo, '{"x": 1}')
        assert outbox.add(c, "new_photos", data={"ids": [photo]}) == 301
        c.execute("DELETE FROM file")
        c.execute("DELETE FROM image WHERE id = ?", (photo,))  # it goes with its photo, as ever
        assert [r[0] for r in c.execute("SELECT id FROM outbox")] == [301]
        assert not c.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        c.close()


def test_every_photo_is_made_ready_for_search_again(cfg, tmp_path):
    """What photos are searched by is worked out differently, so each is done again by the worker, and found as
    it was until then; one of each group of similar shots."""
    old, c = older(cfg, tmp_path, 51)
    try:
        a, b, alone, new = (_photo(c, x * 64) for x in "abcd")
        c.execute("UPDATE image SET dup_group_id = ? WHERE id IN (?, ?)", (a, a, b))
        c.executemany("INSERT INTO search_fts(rowid, tags) VALUES (?, 'goat')", [(a,), (b,), (alone,)])
        c.commit()
        db.migrate(c, old)
        assert {r[0] for r in c.execute("SELECT image_id FROM search_stale")} == {a, alone}  # new: not searched yet
        assert c.execute("SELECT count(*) FROM search_fts WHERE search_fts MATCH 'goat'").fetchone()[0] == 3
    finally:
        c.close()
