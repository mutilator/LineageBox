import hashlib
import os
import random
import subprocess
import sys
from dataclasses import replace
from datetime import datetime, timezone

import pytest
from PIL import ExifTags, Image, ImageDraw

from lineagebox import catalog, check, cleanup, db, retry, settings, tagging
from lineagebox import scan as scan_module
from lineagebox.catalog import VISIBLE
from lineagebox.ingest import ENDED, ingest
from lineagebox.scan import scan
from tests.conftest import rel, write_jpeg

LAKE = rel("Lake", "scan001.jpg")


def picture(seed: int = 1, size=(300, 200)) -> Image.Image:
    """A picture with something in it, another one for each seed."""
    im, r = Image.new("RGB", size, "lightgray"), random.Random(seed)
    draw = ImageDraw.Draw(im)
    for _ in range(12):
        x, y = r.randrange(size[0]), r.randrange(size[1])
        draw.rectangle((x, y, x + r.randrange(20, 90), y + r.randrange(20, 90)), fill=tuple(r.choices(range(256), k=3)))
    return im


def save(path, im: Image.Image, at: float | None = None, **how):
    """A picture saved by some program, a while (at) after 2020."""
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "JPEG", **{"quality": 92, **how})
    if at is not None:
        os.utime(path, (1.6e9 + at, 1.6e9 + at))
    return path


def a_pass(con, cfg):
    s = scan(con, cfg)
    return s, ingest(con, cfg, show_progress=False)


def image_at(con, path):
    return con.execute("SELECT i.* FROM image i JOIN file f ON f.image_id = i.id WHERE f.path = ? AND NOT f.missing",
                       (path,)).fetchone()


def missing(con, path) -> bool:
    return bool(con.execute("SELECT missing FROM file WHERE path = ?", (path,)).fetchone()[0])


@pytest.fixture
def lake(con, cfg, library) -> int:
    """A scan the family worked on: a face named by hand, someone added, a tag, a date, hidden from members."""
    save(library / "Lake" / "scan001.jpg", picture(), at=0)
    a_pass(con, cfg)
    image = image_at(con, LAKE)["id"]
    ada, rose = (con.execute("INSERT INTO person(name) VALUES (?)", (n,)).lastrowid for n in ("Ada Miller", "Rose Baker"))
    con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, embedding, person_id, assigned_by)
                   VALUES (?, .1, .2, .3, .5, .9, x'00', ?, 'user')""", (image, ada))
    con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-01-01')", (image, rose))
    tagging.add(con, [image], "reunion")
    tagging.set_date(con, [image], "4 July 1987")
    con.execute("UPDATE image SET hidden = 1 WHERE id = ?", (image,))
    con.commit()
    return image


def family_work(con, path) -> dict:
    i = image_at(con, path)
    return {"id": i["id"], "date": (i["taken_at"][:10], i["taken_at_source"]), "hidden": i["hidden"],
            "faces": [tuple(round(v, 3) for v in r) for r in con.execute(
                "SELECT x1, y1, x2, y2 FROM face WHERE image_id = ? AND assigned_by = 'user'", (i["id"],))],
            "people": con.execute("SELECT count(*) FROM image_person WHERE image_id = ?", (i["id"],)).fetchone()[0],
            "tags": con.execute("SELECT count(*) FROM image_tag WHERE image_id = ? AND source = 'user'",
                                (i["id"],)).fetchone()[0]}


def test_scan_records_folders_and_image_files(con, cfg):
    s = scan(con, cfg)
    assert not s.errors
    assert s.files == 6 and s.new == 6  # 4 jpg + png + broken.jpg; notes.txt is not an image
    folders = {r["path"]: r["ignored"] for r in con.execute("SELECT path, ignored FROM folder")}
    assert folders[rel("Portraits", "Thumbs")] == 1
    assert folders[rel("Portraits")] == 0
    assert folders["lib"] == 0
    assert folders[""] == 0


def test_rescan_is_a_no_op(con, cfg):
    scan(con, cfg)
    s = scan(con, cfg)
    assert (s.new, s.changed, s.missing) == (0, 0, 0)


def test_ingest_dedupes_and_extracts_metadata(con, cfg):
    scan(con, cfg)
    s = ingest(con, cfg)
    assert s.pending == 5  # the file under Thumbs is skipped
    assert (s.new_images, s.duplicates, s.decode_errors, s.read_errors) == (4, 1, 1, 0)

    zoo = con.execute("""SELECT i.* FROM image i JOIN file f ON f.image_id = i.id
                         WHERE f.path = ?""", (rel("2012", "Zoo", "DSC_0001.jpg"),)).fetchone()
    assert (zoo["width"], zoo["height"]) == (30, 60)
    assert (zoo["taken_at"], zoo["taken_at_source"], zoo["camera"]) == ("2012-06-03T10:00:00", "exif", "NIKON D7000")
    assert con.execute("SELECT count(DISTINCT image_id) FROM file WHERE path LIKE '%DSC_0001.jpg'").fetchone()[0] == 1

    img = con.execute("""SELECT i.taken_at, i.taken_at_source FROM image i JOIN file f ON f.image_id = i.id
                         WHERE f.path LIKE '%IMG_20160811_182239.jpg'""").fetchone()
    assert tuple(img) == ("2016-08-11T18:22:39", "filename")
    png = con.execute("SELECT * FROM image WHERE format = 'png'").fetchone()
    assert png["taken_at_source"] == "mtime"
    broken = con.execute("SELECT * FROM image WHERE error IS NOT NULL").fetchone()
    assert broken["format"] == "jpeg" and broken["width"] is None

    for r in con.execute("SELECT sha256 FROM image WHERE error IS NULL"):
        assert cfg.preview_path(r["sha256"]).is_file()
        assert cfg.thumb_path(r["sha256"]).is_file()
    assert ingest(con, cfg).pending == 0


def test_retry_errors_rereads_undecodable_files(con, cfg, library):
    scan(con, cfg)
    ingest(con, cfg)
    assert ingest(con, cfg).pending == 0
    write_jpeg(library / "broken.jpg", color="pink")  # no re-scan: --retry-errors alone makes ingest read it again
    s = ingest(con, cfg, retry_errors=True)
    assert (s.pending, s.new_images, s.decode_errors) == (1, 1, 0)
    assert con.execute("SELECT count(*) FROM image WHERE error IS NOT NULL").fetchone()[0] == 0


def test_a_file_from_before_1970_is_read_like_any_other(con, cfg, library):
    old = datetime(1965, 6, 1, 12, tzinfo=timezone.utc).timestamp()  # a scan given its print's date
    os.utime(save(library / "Lake" / "picnic.jpg", picture()), (old, old))
    scan(con, cfg)
    assert ingest(con, cfg, show_progress=False).read_errors == 0
    dated = con.execute("""SELECT i.taken_at, i.taken_at_source FROM image i JOIN file f ON f.image_id = i.id
                           WHERE f.path = ?""", (rel("Lake", "picnic.jpg"),)).fetchone()
    assert (dated["taken_at"][:10], dated["taken_at_source"]) == ("1965-06-01", "mtime")
    assert image_at(con, rel("transparent.png")) is not None  # and those after it too


def worker_that_ends(cfg, on: bytes) -> int:
    """A pass in a process of its own, whose decoder ends the process at a picture with these bytes, as one with a fault
    in it does. Returns its exit code."""
    code = f"""
import os, sys
from pathlib import Path
from lineagebox import db, media
from lineagebox.config import Config
from lineagebox.ingest import ingest
from lineagebox.scan import scan
real = media.decode
def decode(data, *args):
    if {on!r} in data:
        os._exit(77)
    return real(data, *args)
media.decode = decode
cfg = Config(share_root=Path(sys.argv[1]), folders=("lib",), data_dir=Path(sys.argv[2]), ingest_threads=2,
             preview_size=48, thumb_size=16)
con = db.connect(cfg)
scan(con, cfg)
ingest(con, cfg, show_progress=False)
"""
    return subprocess.run([sys.executable, "-c", code, str(cfg.share_root), str(cfg.data_dir)], timeout=120).returncode


def test_a_file_that_ends_the_worker_doesnt_keep_the_others_from_being_read(cfg, library):
    bad = b"a picture no decoder can take"
    (library / "2012" / "bad.jpg").write_bytes(bad)
    assert worker_that_ends(cfg, bad) == 77  # it was being read, with others beside it
    assert worker_that_ends(cfg, bad) == 77  # those alone, one after another: it was this one
    assert worker_that_ends(cfg, bad) == 0
    con = db.connect(cfg)
    waiting = con.execute("""SELECT f.path FROM file f JOIN folder d ON d.id = f.folder_id
                             WHERE f.image_id IS NULL AND NOT d.ignored""").fetchall()
    assert [w["path"] for w in waiting] == [rel("2012", "bad.jpg")]
    assert [(w["count"], w["error"]) for w in retry.summary(con)] == [(1, ENDED)]
    con.execute("UPDATE retry SET next_at = 0")  # an hour later
    con.commit()
    assert worker_that_ends(cfg, bad) == 77
    assert worker_that_ends(cfg, bad) == 0
    assert con.execute("SELECT attempts FROM retry").fetchone()[0] == 2  # and waits longer every time
    con.execute("UPDATE retry SET next_at = 0")
    con.commit()
    assert worker_that_ends(cfg, b"another") == 0  # a decoder that has learned to
    assert image_at(con, rel("2012", "bad.jpg"))["error"] and retry.summary(con) == []
    con.close()


def test_many_copies_in_flight_decode_once(con, cfg, library):
    original = write_jpeg(library / "burst" / "copy00.jpg", color="orange")
    for i in range(1, 16):
        (library / "burst" / f"copy{i:02d}.jpg").write_bytes(original.read_bytes())
    scan(con, cfg)
    s = ingest(con, replace(cfg, ingest_threads=6))
    assert s.new_images == 5 and s.duplicates == 16  # 4 from the base library + 1 burst; 15 burst copies + 1
    linked = con.execute("""SELECT count(*), count(DISTINCT image_id) FROM file
                            WHERE path LIKE 'lib/burst%' AND image_id IS NOT NULL""").fetchone()
    assert tuple(linked) == (16, 1)


def test_changed_and_deleted_files(con, cfg, library):
    scan(con, cfg)
    ingest(con, cfg)
    changed = library / "2016" / "IMG_20160811_182239.jpg"
    write_jpeg(changed, size=(70, 30), color="purple")
    os.utime(changed, (1_600_000_000, 1_600_000_000))
    os.remove(library / "Owen" / "Zoo" / "DSC_0001.jpg")

    was = image_at(con, rel("2016", changed.name))["id"]
    s = scan(con, cfg)
    assert (s.new, s.changed, s.missing) == (0, 1, 1)
    assert image_at(con, rel("2016", changed.name))["id"] == was  # it goes on as it was until it is read again
    assert catalog.stats(con)["files_pending"] == 1
    s = ingest(con, cfg)
    assert (s.pending, s.new_images) == (1, 1)  # another picture (a blue one, then a purple one of other proportions)
    assert image_at(con, rel("2016", changed.name))["id"] != was


# ---- a file another program saved again: which photo it is ----------------------------------------------------------

def note_added(path):
    data = path.read_bytes()
    path.write_bytes(data[:2] + b"\xff\xfe\x00\x07rated" + data[2:])


def smaller_and_brighter(path):
    with Image.open(path) as im:
        im = im.convert("RGB").resize((240, 160)).point(lambda v: min(255, v + 25))
    im.save(path, "JPEG", quality=70)


@pytest.mark.parametrize("how", [note_added, smaller_and_brighter])
def test_a_photo_another_program_saved_again_keeps_what_people_gave_it(con, cfg, library, lake, how):
    path, before, old = library / "Lake" / "scan001.jpg", family_work(con, LAKE), image_at(con, LAKE)["sha256"]
    assert before == {"id": lake, "date": ("1987-07-04", "user"), "hidden": 1, "faces": [(.1, .2, .3, .5)],
                      "people": 1, "tags": 1}
    how(path)
    s, i = a_pass(con, cfg)
    assert (s.changed, i.kept, i.new_images, i.replaced) == (1, 1, 0, [])
    assert family_work(con, LAKE) == before
    now = image_at(con, LAKE)
    with Image.open(path) as im:
        assert (now["width"], now["height"]) == im.size
    assert now["sha256"] != old and cfg.preview_path(now["sha256"]).is_file()
    assert not cfg.preview_path(old).exists() and not cfg.thumb_path(old).exists()
    s, i = a_pass(con, cfg)
    assert (s.changed, i.pending) == (0, 0)


def test_a_photo_turned_by_another_program_has_its_faces_turned(con, cfg, library, lake):
    path = library / "Lake" / "scan001.jpg"
    with Image.open(path) as im:
        turned = im.transpose(Image.Transpose.ROTATE_270)  # clockwise, by its pixels
    save(path, turned, at=60)
    a_pass(con, cfg)
    now = family_work(con, LAKE)
    assert now["id"] == lake and now["faces"] == [(.5, .1, .8, .3)]


def test_another_picture_under_a_photos_name_is_a_new_photo(con, cfg, library, lake):
    """A scanner that starts again from scan001: the names stay with the old picture. The new one is hidden as that was,
    until someone who may see it says otherwise."""
    save(library / "Lake" / "scan001.jpg", picture(2), at=60)
    s, i = a_pass(con, cfg)
    assert (s.changed, i.kept, i.new_images, i.replaced) == (1, 0, 1, [LAKE])
    now = family_work(con, LAKE)
    assert now["id"] != lake and (now["faces"], now["people"], now["tags"], now["hidden"]) == ([], 0, 0, 1)
    assert now["date"][1] != "user"
    # two photos' files written over with one picture: hidden, as one of them was
    save(library / "Lake" / "a.jpg", picture(5), at=0)
    save(library / "Lake" / "scan001.jpg", picture(6), at=90)
    a_pass(con, cfg)
    for name in ("a.jpg", "scan001.jpg"):
        save(library / "Lake" / name, picture(7), at=120)
    a_pass(con, replace(cfg, ingest_threads=1))
    assert image_at(con, LAKE)["hidden"] and image_at(con, LAKE)["id"] == image_at(con, rel("Lake", "a.jpg"))["id"]
    # the old picture put back under any name is the photo it was
    save(library / "Lake" / "found.jpg", picture(), at=0)
    a_pass(con, cfg)
    assert family_work(con, rel("Lake", "found.jpg"))["id"] == lake


def test_the_next_shot_under_a_photos_name_is_a_new_photo(con, cfg, library):
    """A camera that started its numbers again, or a program that keeps the best of a few shots under one name: hardly
    another picture, but the camera says when it was taken. The same picture with its date put right stays itself."""
    path, at, cfg = library / "Lake" / "DSC_0001.jpg", rel("Lake", "DSC_0001.jpg"), replace(cfg, preview_size=400)

    def shot(second, nudged=0, when=0):
        exif = Image.Exif()
        exif.get_ifd(ExifTags.IFD.Exif)[ExifTags.Base.DateTimeOriginal] = f"2012:06:03 10:00:{second:02}"
        im = picture()
        im.paste(im.crop((100, 60, 160, 120)), (100 + nudged, 60))
        save(path, im, at=when, exif=exif)
        a_pass(con, cfg)
        return image_at(con, at)
    first = shot(1)
    dated = shot(2, when=60)
    assert dated["id"] == first["id"] and dated["taken_at"].endswith("10:00:02")
    assert shot(2, nudged=4, when=120)["id"] == first["id"]  # an edit: the camera's date is as it was
    assert shot(5, nudged=12, when=180)["id"] != first["id"]


def test_the_next_scan_of_a_form_is_a_new_paper(con, cfg, library, lake):
    """Two certificates on the same printed form, scanned under one name: hidden like the first, but not hers."""
    con.execute("INSERT INTO document(image_id, kind, title, created_at) VALUES (?, 'Letter', 'Ada', '2026')", (lake,))
    con.commit()
    filled_in = picture()
    ImageDraw.Draw(filled_in).line((20, 180, 60, 190, 90, 178, 140, 192), fill="darkblue", width=3)
    save(library / "Lake" / "scan001.jpg", filled_in, at=60)
    cfg = replace(cfg, preview_size=400)
    _, i = a_pass(con, cfg)
    now = family_work(con, LAKE)
    assert i.replaced == [LAKE] and now["id"] != lake and now["people"] == 0 and now["hidden"] == 1


def test_a_photo_with_a_copy_as_it_was_stays_that_one(con, cfg, library, lake):
    (library / "Backup").mkdir()
    (library / "Backup" / "scan001.jpg").write_bytes((library / "Lake" / "scan001.jpg").read_bytes())
    a_pass(con, cfg)
    assert image_at(con, rel("Backup", "scan001.jpg"))["id"] == lake
    smaller_and_brighter(library / "Lake" / "scan001.jpg")
    _, i = a_pass(con, cfg)
    assert (i.kept, i.new_images, i.replaced) == (0, 1, [])
    assert family_work(con, rel("Backup", "scan001.jpg"))["people"] == 1
    changed = family_work(con, LAKE)
    assert changed["id"] != lake and changed["hidden"] == 1  # a photo of its own, but not one members see


def test_every_copy_saved_again_alike_is_still_one_photo(con, cfg, library, lake):
    (library / "Backup").mkdir()
    (library / "Backup" / "scan001.jpg").write_bytes((library / "Lake" / "scan001.jpg").read_bytes())
    a_pass(con, cfg)
    for folder in ("Backup", "Lake"):
        note_added(library / folder / "scan001.jpg")
    _, i = a_pass(con, cfg)
    assert (i.kept, i.new_images) == (1, 0)
    assert image_at(con, rel("Backup", "scan001.jpg"))["id"] == lake == image_at(con, LAKE)["id"]


def test_new_file_times_alone_change_nothing(con, cfg, library, lake):
    """A library copied to a new disk without its files' times: read again, but on the site all the while, with its
    previews."""
    def shown():
        return con.execute(f"SELECT count(*) FROM image i WHERE {VISIBLE}").fetchone()[0]
    before, sha = shown(), image_at(con, LAKE)["sha256"]
    made = cfg.preview_path(sha).stat().st_mtime_ns
    for p in library.rglob("*.*"):
        if p.is_file():
            os.utime(p, (p.stat().st_atime, p.stat().st_mtime + 3600))
    s = scan(con, cfg)
    assert s.changed == s.files and shown() == before
    assert cleanup.drop_derivatives(con, cfg) == 0
    i = ingest(con, cfg, show_progress=False)
    assert (i.new_images - i.decode_errors, i.kept, i.rebuilt, shown()) == (0, 0, 0, before)
    assert image_at(con, LAKE)["id"] == lake and cfg.preview_path(sha).stat().st_mtime_ns == made
    assert scan(con, cfg).changed == 0


def test_a_photo_half_written_waits_and_is_damaged_when_it_stays_so(con, cfg, library, lake):
    path, whole = library / "Lake" / "scan001.jpg", (library / "Lake" / "scan001.jpg").read_bytes()

    def half(at):
        path.write_bytes(whole[:len(whole) // 2])
        os.utime(path, (1.6e9 + at, 1.6e9 + at))
    half(60)
    _, i = a_pass(con, cfg)
    assert (i.read_errors, i.new_images) == (1, 0) and image_at(con, LAKE)["id"] == lake
    assert con.execute("SELECT count(*) FROM retry WHERE stage = 'ingest'").fetchone()[0] == 1
    assert ingest(con, cfg, show_progress=False).pending == 0  # not at once: the other program may still be writing
    for _ in range(2):
        con.execute("UPDATE retry SET next_at = 0")
        con.commit()
        ingest(con, cfg, show_progress=False)
    damaged, = check.damaged(con)
    assert damaged["path"] == LAKE and damaged["image_id"] == lake and "cut short" in damaged["damage"]
    assert a_pass(con, cfg)[1].pending == 0 and check.check(con, cfg)[1] == 0  # nothing more to do about it
    check.mark_fine(con, [damaged["id"]])  # they may say so: the photo goes on as it is
    assert a_pass(con, cfg)[1].pending == 0 and check.check(con, cfg) == (0, 0) and not check.damaged(con)
    assert family_work(con, LAKE)["people"] == 1
    path.write_bytes(whole)  # then its backup is copied over it, or the program is done
    os.utime(path, (1.6e9 + 120, 1.6e9 + 120))
    scan(con, cfg)
    check.mark_fine(con, [damaged["id"]])  # said of what it was, on a page opened before: this one is read
    a_pass(con, cfg)
    check.check(con, cfg)
    assert family_work(con, LAKE)["people"] == 1 and not check.damaged(con)
    assert image_at(con, LAKE)["sha256"] == hashlib.sha256(whole).hexdigest() and settings.get(con, check.OK_KEY) == []


def test_a_date_another_program_puts_in_the_file_is_taken(con, cfg, library):
    """The camera's date, put right elsewhere; but not the day the file was saved, as editors note it (with it copied over
    the photo that day, or days later), nor over a date set by hand."""
    path, at = library / "Lake" / "scan001.jpg", rel("Lake", "scan001.jpg")

    def dated(tag, value, when):
        exif = Image.Exif()
        (exif if tag == ExifTags.Base.DateTime else exif.get_ifd(ExifTags.IFD.Exif))[tag] = value
        save(path, picture(), at=when, exif=exif)
        a_pass(con, cfg)
        i = image_at(con, at)
        return i["taken_at"], i["taken_at_source"], i["auto_taken_at"]
    first = dated(ExifTags.Base.DateTimeOriginal, "2011:01:01 00:00:00", 0)
    image = image_at(con, at)["id"]
    assert first == ("2011-01-01T00:00:00", "exif", None)
    assert dated(ExifTags.Base.DateTimeOriginal, "1994:08:02 15:00:00", 60)[:2] == ("1994-08-02T15:00:00", "exif")
    assert dated(ExifTags.Base.DateTimeOriginal, "2020:09:13 14:00:00", 120)[0] == "1994-08-02T15:00:00"
    assert dated(ExifTags.Base.DateTime, "2020:09:02 14:00:00", 150)[0] == "1994-08-02T15:00:00"
    tagging.set_date(con, [image], "1987")
    con.commit()
    now = dated(ExifTags.Base.DateTimeOriginal, "1995:08:02 15:00:00", 180)
    assert now[0].startswith("1987") and now[1:] == ("user", "1995-08-02T15:00:00")
    assert image_at(con, at)["id"] == image


# ---- what is gone, and what only wasn't seen --------------------------------------------------------------------------

def test_a_folder_that_cannot_be_listed_keeps_only_its_own_files(con, cfg, library, monkeypatch):
    """One the system keeps to itself stops nobody's deleted photo from going."""
    save(library / "locked" / "kept.jpg", picture(3))
    a_pass(con, cfg)
    real = os.scandir

    def scandir(path="."):
        if str(path).endswith("locked"):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)
    monkeypatch.setattr(scan_module.os, "scandir", scandir)
    (library / "2016" / "IMG_20160811_182239.jpg").unlink()
    s = scan(con, cfg)
    assert len(s.errors) == 1 and not s.away and s.missing == 1
    assert missing(con, rel("2016", "IMG_20160811_182239.jpg")) and not missing(con, rel("locked", "kept.jpg"))


def test_a_disk_that_is_away_keeps_only_its_own_files(con, cfg, library):
    cfg = replace(cfg, folders=("lib", "more"))
    more = library.parent / "more"
    save(more / "a.jpg", picture(3))
    a_pass(con, cfg)
    more.rename(library.parent / "elsewhere")
    (library / "2016" / "IMG_20160811_182239.jpg").unlink()
    for there in (False, True):  # its folder gone, then an empty one: what an unmounted disk leaves
        if there:
            more.mkdir()
        s = scan(con, cfg)
        assert s.away and not missing(con, "more/a.jpg")
    assert missing(con, rel("2016", "IMG_20160811_182239.jpg"))


def test_the_systems_own_folders_are_not_walked(con, cfg, library):
    for name in ("lost+found", "$RECYCLE.BIN", "System Volume Information"):
        save(library / name / "a.jpg", picture(3))
    scan(con, cfg)
    assert con.execute("SELECT count(*) FROM file WHERE path LIKE '%/a.jpg'").fetchone()[0] == 0


def test_a_name_that_is_not_readable_text_is_left_out_and_named(con, cfg, library, monkeypatch):
    """An old Windows or Mac wrote it in letters of its own: on Linux it comes with stand-ins for its bytes, which the
    catalog can't hold."""
    odd = library / "2016" / "No\udceb\u006c 2004.jpg"
    try:
        odd.write_bytes((library / "2016" / "IMG_20160811_182239.jpg").read_bytes())
        (library / "Caf\udce9").mkdir()
    except (OSError, UnicodeError):
        pytest.skip("this file system has no such names")
    s = scan(con, cfg)
    assert (s.new, s.errors, s.away) == (6, [], False)
    assert sorted(s.unnamed) == sorted([rel("2016", "No?l 2004.jpg"), rel("Caf?")])


# ---- Cleanup and the scan ------------------------------------------------------------------------------------------------

def while_walking(monkeypatch, cfg, do):
    """do(connection) once the folders have been walked, before what was found is written down."""
    real = scan_module.looks_offline

    def after(*args):
        monkeypatch.setattr(scan_module, "looks_offline", real)
        web = db.connect(cfg, migrate_schema=False)
        do(web)
        web.close()
        return real(*args)
    monkeypatch.setattr(scan_module, "looks_offline", after)


def test_a_photo_removed_or_put_back_while_the_scan_walks_is_as_that_left_it(con, cfg, library, lake, monkeypatch):
    away = library.parent / "lib-Removed" / "Lake" / "scan001.jpg"
    while_walking(monkeypatch, cfg, lambda web: cleanup.remove_images(web, cfg, [lake], "blurry"))
    scan(con, cfg)
    for _ in range(2):
        assert missing(con, LAKE) and away.is_file()
        batch, = cleanup.removed_batches(con)
        scan(con, cfg)
    while_walking(monkeypatch, cfg, lambda web: cleanup.restore(web, cfg, batch=batch["batch"]))
    assert scan(con, cfg).missing == 0
    assert not missing(con, LAKE) and not away.exists() and image_at(con, LAKE)["id"] == lake


def test_a_new_file_of_a_removed_ones_name_leaves_it_on_removed(con, cfg, library, lake):
    cleanup.remove_images(con, cfg, [lake], "blurry")
    save(library / "Lake" / "scan001.jpg", picture(2), at=60)  # the scanner starts again from 001
    a_pass(con, cfg)
    assert image_at(con, LAKE)["id"] != lake
    batch, = cleanup.removed_batches(con)
    result = cleanup.restore(con, cfg, batch=batch["batch"])
    assert (result.moved, result.errors) == (1, [])
    assert family_work(con, rel("Lake", "scan001 (2).jpg"))["id"] == lake
    s, i = a_pass(con, cfg)
    assert (s.new, s.changed, s.missing, i.pending) == (0, 0, 0, 0)


def test_ingest_can_keep_to_a_folder(con, cfg):
    scan(con, cfg)
    s = ingest(con, cfg, folder=rel("2016"))
    assert (s.pending, s.new_images, s.decode_errors) == (1, 1, 0)  # only that folder
    img = con.execute("SELECT i.* FROM image i JOIN file f ON f.image_id = i.id WHERE f.path LIKE '%IMG_2016%'").fetchone()
    assert img["error"] is None and img["taken_at_source"] == "filename"
    assert ingest(con, cfg).pending == 4  # the rest of the library is still to read
