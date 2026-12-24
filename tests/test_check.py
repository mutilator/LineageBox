"""Damaged files (check.py): photos a disk damaged are found by reading them whole, previews that are gone are made
again, and Cleanup → Damaged files removes or keeps them."""
import hashlib
import io
import os
import re

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from lineagebox import check, cli, db, settings
from lineagebox.ingest import STAGE_INGEST, ingest
from lineagebox.scan import scan
from lineagebox.web import app as webapp
from tests.conftest import LAN, rel

APP = {"X-Requested-With": "lineagebox"}


def noisy_jpeg(path, seed, comment=b""):
    """A photo whose picture data is large (noise compresses badly), as a real one is."""
    pixels = np.random.default_rng(seed).integers(0, 255, (400, 600, 3), dtype=np.uint8)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(pixels).save(path, "JPEG", quality=90, comment=comment, exif=Image.Exif())
    return path


def spoil(path, change):
    """Change a file's bytes in place, keeping its size and date, as a disk does."""
    st = path.stat()
    data = bytearray(path.read_bytes())
    change(data)
    path.write_bytes(bytes(data))
    os.utime(path, (st.st_atime, st.st_mtime))


@pytest.fixture
def damaged(con, cfg, library):
    d = library / "Damaged"
    for name, seed in (("good", 1), ("blank", 2), ("changed", 3), ("short", 4)):
        noisy_jpeg(d / f"{name}.jpg", seed, comment=b"a comment of the camera" * 400 if name == "changed" else b"")
    whole = (d / "short.jpg").read_bytes()
    (d / "short.jpg").write_bytes(whole[:len(whole) * 2 // 3])  # cut short before it was ever cataloged
    scan(con, cfg)
    ingest(con, cfg)

    def blank(data):  # a disk block that couldn't be read, in the middle of the picture
        middle = len(data) // 2
        data[middle:middle + 8192] = bytes(8192)
    spoil(d / "blank.jpg", blank)
    spoil(d / "changed.jpg", lambda data: data.__setitem__(slice(data.find(b"a comment"), data.find(b"a comment") + 1),
                                                           b"A"))
    return {n: con.execute("SELECT id FROM file WHERE path = ?", (rel("Damaged", f"{n}.jpg"),)).fetchone()[0]
            for n in ("good", "blank", "changed", "short")}


def test_damage_is_found(con, cfg, damaged):
    checked, found = check.check(con, cfg)
    assert found == 3
    damage = dict(con.execute("SELECT id, damage FROM file WHERE damage IS NOT NULL"))
    assert "blank stretch of 8 KB" in damage[damaged["blank"]]
    assert "bytes changed since it was cataloged" in damage[damaged["changed"]]
    assert "cut short" in damage[damaged["short"]]
    assert damaged["good"] not in damage  # its EXIF and comment are not taken for its picture
    assert check.check(con, cfg) == (0, 0)  # each file once
    assert check.check(con, cfg, every=True)[1] == 3
    assert check.progress(con)["damaged"] == 3


@pytest.mark.parametrize("how", [{"optimize": True}, {"progressive": True}, {}], ids=["optimize", "progressive", "plain"])
def test_an_even_area_is_not_damage(how):
    """A scanned letter, a chat's screenshot, a picture on black: saved with tables of its own, as editors and web sites
    do, its even parts are long runs of zeros, as a lost disk block is."""
    page = Image.new("RGB", (2550, 3300), "white")
    draw = ImageDraw.Draw(page)
    for line in range(20):
        for word in range(12):
            draw.rectangle((300 + word * 160, 300 + line * 70, 420 + word * 160, 330 + line * 70), fill="black")
    out = io.BytesIO()
    page.save(out, "JPEG", quality=90, **how)
    assert check._jpeg(out.getvalue()) is None
    # a block a disk lost in such a file's picture is still told apart: it begins and ends where the disk's blocks do
    out = io.BytesIO()
    Image.effect_noise((800, 600), 60).convert("RGB").save(out, "JPEG", quality=90, **how)
    data = bytearray(out.getvalue())
    at = len(data) // 2 // 4096 * 4096
    data[at:at + 8192] = bytes(8192)
    assert "blank stretch of 8 KB" in check._jpeg(bytes(data))


@pytest.mark.parametrize("keeps_time", [False, True], ids=["new-time", "with-its-time"])
def test_a_good_copy_put_over_a_damaged_file_clears_it(con, cfg, library, keeps_time):
    """What the Damaged files page advises. Windows Explorer and cp -p give the copy the backup's time, the very one the
    damaged file has."""
    path = noisy_jpeg(library / "a.jpg", 1)
    good, at = path.read_bytes(), path.stat()
    scan(con, cfg)
    ingest(con, cfg)
    path.write_bytes(good[:len(good) // 2] + bytes(len(good) - len(good) // 2))
    os.utime(path, ns=(at.st_atime_ns, at.st_mtime_ns))
    check.check(con, cfg)
    checked_at, = [f["checked_at"] for f in check.damaged(con)]
    settings.put(con, check.AGAIN_KEY, "2020-01-01")  # the next day: read again, and damaged still, so nothing is new
    assert check.check(con, cfg) == (0, 0) and [f["checked_at"] for f in check.damaged(con)] == [checked_at]
    if not keeps_time:
        check.mark_fine(con, [f["id"] for f in check.damaged(con)])  # said of the old contents, not of the new
    path.write_bytes(good)
    os.utime(path, ns=(at.st_atime_ns, at.st_mtime_ns + (0 if keeps_time else 60 * 10**9)))
    scan(con, cfg)
    ingest(con, cfg)
    assert check.check(con, cfg) == (1, 0) and not check.damaged(con)
    assert settings.get(con, check.OK_KEY, []) == []


def test_damaged_files_are_not_read_over_and_over(con, cfg, damaged, monkeypatch):
    check.check(con, cfg)
    read, real = [], check.problem
    monkeypatch.setattr(check, "problem", lambda path, *a: read.append(path.name) or real(path, *a))
    monkeypatch.setattr(check, "_written_since", lambda st, row: row["path"].endswith("blank.jpg"))
    check.check(con, cfg)
    assert read == ["blank.jpg"]  # the disk says it was written to
    settings.put(con, check.AGAIN_KEY, "2020-01-01")
    check.check(con, cfg)
    assert sorted(read) == ["blank.jpg", "blank.jpg", "changed.jpg", "short.jpg"]  # once a day, all of them


def test_a_photo_turned_while_files_are_checked_is_not_damaged(con, cfg, damaged):
    """Turned with a tag it had already, a file keeps its size, and LineageBox keeps its time."""
    path, version = cfg.share_root / rel("Damaged", "good.jpg"), slice(11, 13)  # a byte of its header

    def meanwhile():  # asked when the list of files has been read, before the first is
        spoil(path, lambda data: data.__setitem__(version, b"\x01\x02"))
        web = db.connect(cfg, migrate_schema=False)  # as writeback does: the new contents, in the file and here
        web.execute("UPDATE image SET sha256 = ? WHERE id = (SELECT image_id FROM file WHERE id = ?)",
                    (hashlib.sha256(path.read_bytes()).hexdigest(), damaged["good"]))
        web.commit()
        web.close()
        return False
    check.check(con, cfg, stop=meanwhile)
    row = con.execute("SELECT checked_at, damage FROM file WHERE id = ?", (damaged["good"],)).fetchone()
    assert row[:] == (None, None)
    assert check.check(con, cfg) == (1, 0)  # checked the next time, as it is now


def test_good_copies_elsewhere_are_those_on_the_disk(con, cfg, damaged, library):
    good = library / "Damaged" / "good.jpg"
    for name in ("a", "b", "c", "d"):
        (library / "Backup" / f"{name}.jpg").parent.mkdir(exist_ok=True)
        (library / "Backup" / f"{name}.jpg").write_bytes(good.read_bytes())
    scan(con, cfg)
    ingest(con, cfg)
    spoil(good, lambda data: data.__setitem__(slice(-2000, None), bytes(2000)))
    check.check(con, cfg)
    copies = lambda: next(f["good_copies"] for f in check.damaged(con, cfg) if f["path"].endswith("good.jpg"))
    assert copies() == 4
    (library / "Backup" / "a.jpg").unlink()  # by hand, since the last scan
    (library / "Backup" / "b.jpg").write_bytes(b"cut")
    (library / "Backup" / "c.jpg").write_bytes(good.read_bytes() + b"written into")
    assert copies() == 1
    scan(con, cfg)
    assert copies() == 1  # a changed file is no copy until it is read


def test_a_changed_file_is_the_scans(con, cfg, damaged, library):
    path = library / "Damaged" / "good.jpg"
    path.write_bytes(path.read_bytes() + b"more")  # its size changed: read again, not "damaged"
    check.check(con, cfg)
    assert con.execute("SELECT checked_at, damage FROM file WHERE id = ?", (damaged["good"],)).fetchone()[:] == (None,
                                                                                                                 None)


def test_previews_that_are_gone_are_made_again(con, cfg, damaged):
    sha = con.execute("SELECT i.sha256 FROM image i JOIN file f ON f.image_id = i.id WHERE f.id = ?",
                      (damaged["good"],)).fetchone()[0]
    cfg.preview_path(sha).unlink()
    assert check.rebuild_derivatives(con, cfg) == 1
    assert not con.execute("SELECT stage & ? FROM image WHERE sha256 = ?", (STAGE_INGEST, sha)).fetchone()[0]
    ingest(con, cfg)  # the worker's next pass
    assert cfg.preview_path(sha).is_file() and check.missing_derivatives(con, cfg) == []


def test_the_damaged_files_page(con, cfg, damaged):
    check.check(con, cfg)
    c = TestClient(webapp.create_app(cfg), client=LAN)
    page = c.get("/cleanup/damaged").text
    assert re.search(r'<input type="checkbox" name="image" value="\d+" aria-label="[^"]*changed\.jpg"', page)
    assert "blank stretch" in page and "the only copy" in page and "Damaged files" in c.get("/cleanup").text
    assert c.post("/api/damaged/ok", json={"image_ids": [damaged["changed"]]}, headers=APP).status_code == 200
    assert "changed.jpg" not in c.get("/cleanup/damaged").text
    assert check.check(con, cfg, every=True)[1] == 2  # fine as it is: not checked again
    r = c.post("/api/damaged/remove", json={"image_ids": [damaged["blank"], damaged["good"]], "reason": "damaged"},
               headers=APP)
    assert r.json()["moved"] == 1  # only damaged files are removed, even when others are sent
    assert (cfg.share_root / f"{cfg.folders[0]}-Removed" / "Damaged" / "blank.jpg").is_file()


def test_the_check_files_command(con, cfg, damaged, capsys, monkeypatch):
    monkeypatch.setattr(cli.config, "load", lambda path=None: cfg)
    cli.main(["check-files"])
    out = capsys.readouterr().out
    assert "3 damaged" in out and "previews: none gone" in out


def test_videos_are_hashed_a_piece_at_a_time(tmp_path, monkeypatch):
    """A video can be gigabytes: it is never read into memory whole, and still found changed."""
    import hashlib
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 400)
    sha = hashlib.sha256(video.read_bytes()).hexdigest()
    monkeypatch.setattr(check, "PIECE", 1000)
    monkeypatch.setattr(type(video), "read_bytes", lambda self: pytest.fail("read whole"))
    assert check.problem(video, sha, "mp4") is None
    with open(video, "r+b") as f:
        f.seek(50_000)
        f.write(b"\xff")
    assert "bytes changed" in check.problem(video, sha, "mp4")
