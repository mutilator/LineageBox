import os
import re
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from lineagebox import check, cleanup, dedup, quality, search, settings, video
from lineagebox.describe import _record
from lineagebox.folders import FolderIndex
from lineagebox.ingest import ingest
from lineagebox.scan import scan
from lineagebox.web import app as webapp
from lineagebox.web.routes import cleanup as cleanup_routes
from tests.conftest import LAN, rel, write_jpeg
from tests.test_recognition import FakeOllama

APP = {"X-Requested-With": "lineagebox"}
ZOO_A, ZOO_B = rel("2012", "Zoo", "DSC_0001.jpg"), rel("Owen", "Zoo", "DSC_0001.jpg")  # identical files


@pytest.fixture
def lib(con, cfg, library):
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    search.rebuild(con)
    return con


def removed(cfg, path):
    """Where cleanup puts a removed file: in the Removed folder next to its watched folder."""
    return cfg.share_root / path.replace("lib/", "lib-Removed/", 1)


def file_row(con, path):
    return con.execute("SELECT * FROM file WHERE path = ?", (path,)).fetchone()


def folder_id(con, path):
    return con.execute("SELECT id FROM folder WHERE path = ?", (path,)).fetchone()[0]


def test_duplicate_copies_move_out_and_back(lib, cfg, library):
    con = lib
    pairs, total = cleanup.copy_pairs(con)
    assert total == 1 and pairs[0]["shared"] == 1
    zoo_a, zoo_b = folder_id(con, rel("2012", "Zoo")), folder_id(con, rel("Owen", "Zoo"))

    r = cleanup.remove_copies(con, cfg, remove_from=zoo_b, keep_in=zoo_a)
    assert (r.moved, r.errors) == (1, [])
    assert not (cfg.share_root / ZOO_B).exists() and removed(cfg, ZOO_B).is_file()
    assert (cfg.share_root / ZOO_A).is_file()
    f = file_row(con, ZOO_B)
    assert f["missing"] == 1 and f["removed_reason"] == "copies in lib/Owen/Zoo (kept in lib/2012/Zoo)"
    assert cleanup.copy_pairs(con)[1] == 0
    assert [r["id"] for r in search.query(con, "zoo")] == [f["image_id"]]  # the photo itself is still there

    # the last copy is never removed as a "copy"
    r = cleanup.remove_files(con, cfg, [file_row(con, ZOO_A)["id"]], "test")
    assert r.moved == 0 and "only copy" in r.errors[0] and (cfg.share_root / ZOO_A).is_file()

    r = cleanup.restore(con, cfg, batch=f["removed_batch"])
    assert r.moved == 1 and (cfg.share_root / ZOO_B).is_file() and not removed(cfg, ZOO_B).exists()
    f = file_row(con, ZOO_B)
    assert f["missing"] == 0 and f["removed_at"] is None


def spoil(path):
    """The second half of a file blank, its size and time as they were: what a failing disk does."""
    st, data = path.stat(), path.read_bytes()
    path.write_bytes(data[:len(data) // 2] + bytes(len(data) - len(data) // 2))
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


def two_copies(con, cfg, library):
    """A photo in lib/A and lib/B, cataloged: its two files, and the ids of their folders."""
    a = write_jpeg(library / "A" / "IMG_1.jpg", size=(600, 400), color="purple")
    b = library / "B" / "IMG_1.jpg"
    b.parent.mkdir()
    shutil.copy2(a, b)
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    return a, b, folder_id(con, rel("A")), folder_id(con, rel("B"))


@pytest.mark.parametrize("how", ["damaged", "deleted", "written over", "to be read again"])
def test_the_only_good_copy_is_never_removed_as_a_copy(con, cfg, library, how):
    """What counts as another copy is one that is on the disk now, whole: not a damaged one, nor a row of the catalog
    whose file was deleted or changed since the last scan."""
    a, b, in_a, in_b = two_copies(con, cfg, library)
    if how == "damaged":
        spoil(b)
        check.check(con, cfg)
        assert [r["path"] for r in check.damaged(con)] == [rel("B", "IMG_1.jpg")]
        page = TestClient(webapp.create_app(cfg), client=LAN).get("/cleanup/copies").text
        assert "1 of these copies is damaged" in page
    elif how == "deleted":
        b.unlink()
    elif how == "to be read again":  # scan saw it changed: what it holds now isn't known, whatever its size and time
        con.execute("UPDATE file SET changed = 1 WHERE path = ?", (rel("B", "IMG_1.jpg"),))
        con.commit()
    else:
        write_jpeg(b, size=(610, 400), color="pink")
    r = cleanup.remove_copies(con, cfg, remove_from=in_a, keep_in=in_b)
    assert r.moved == 0 and "damaged or no longer there" in r.errors[0]
    r = cleanup.remove_files(con, cfg, [file_row(con, rel("A", "IMG_1.jpg"))["id"]], "a copy removed on its photo page")
    assert r.moved == 0
    cleanup.empty_removed(con, cfg)
    assert a.is_file()
    if how == "damaged":  # the other way round is fine: the good one stays
        assert cleanup.remove_copies(con, cfg, remove_from=in_b, keep_in=in_a).moved == 1 and a.is_file()


def test_copies_that_came_damaged_are_copies_all_the_same(con, cfg, library):
    """A photo cut short before it came here, and copied like any other: one copy of it is as good as the other, so
    one can go. Empty keeps it too, when it turns out to be all there is."""
    a = write_jpeg(library / "A" / "IMG_1.jpg", size=(600, 400), color="purple")
    a.write_bytes(a.read_bytes()[:-400])
    b = library / "B" / "IMG_1.jpg"
    b.parent.mkdir()
    shutil.copy2(a, b)
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    check.check(con, cfg)
    assert len(check.damaged(con)) == 2
    in_a, in_b = folder_id(con, rel("A")), folder_id(con, rel("B"))
    r = cleanup.remove_copies(con, cfg, remove_from=in_a, keep_in=in_b)
    assert (r.moved, r.errors) == (1, []) and b.is_file()
    b.unlink()
    assert cleanup.empty_removed(con, cfg).moved == 0 and removed(cfg, rel("A", "IMG_1.jpg")).is_file()
    assert cleanup.restore(con, cfg, [file_row(con, rel("A", "IMG_1.jpg"))["id"]]).moved == 1
    scan(con, cfg)
    assert cleanup.remove_files(con, cfg, [file_row(con, rel("A", "IMG_1.jpg"))["id"]], "test").moved == 0


def test_a_copy_saved_again_since_it_was_read_is_kept(con, cfg, library):
    """Someone edited one of two copies a moment ago: it is a copy of nothing now, and Empty would delete the only file
    with their work in it. Once it has been read again, it is a photo of its own."""
    a, b, in_a, in_b = two_copies(con, cfg, library)
    write_jpeg(a, size=(600, 400), color="orange")
    os.utime(a, (1_700_000_000, 1_700_000_000))
    r = cleanup.remove_copies(con, cfg, in_a, in_b)
    assert r.moved == 0 and "hasn't been read again yet" in r.errors[0] and a.is_file()
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    assert cleanup.remove_copies(con, cfg, in_a, in_b).moved == 0 and a.is_file() and b.is_file()


def test_emptying_keeps_a_damaged_file_that_is_all_there_is(con, cfg, library):
    """The damaged copy went, the good one stayed, and that was deleted by hand since: half a photo is better than none.
    A damaged file whose photo has another file there still, damaged too, goes as asked."""
    a, b, in_a, in_b = two_copies(con, cfg, library)
    spoil(a)
    check.check(con, cfg)
    assert cleanup.remove_copies(con, cfg, in_a, in_b).moved == 1
    whole = b.read_bytes()
    b.unlink()
    assert cleanup.empty_removed(con, cfg).moved == 0 and removed(cfg, rel("A", "IMG_1.jpg")).is_file()
    b.write_bytes(whole[:300])
    assert cleanup.empty_removed(con, cfg).moved == 1


def test_a_videos_720p_copy_goes_next_to_one_that_is_there(con, cfg, library):
    """The catalog still lists a copy in a folder renamed since: the 720p copy isn't put in that folder, made anew."""
    a, b, in_a, in_b = two_copies(con, cfg, library)
    (library / "Longer").mkdir()
    shutil.copy2(b, library / "Longer" / "IMG_1.jpg")
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    video.copy_path(a).write_bytes(b"720p")
    (library / "B").rename(library.parent / "elsewhere")
    assert cleanup.remove_files(con, cfg, [file_row(con, rel("A", "IMG_1.jpg"))["id"]], "test").moved == 1
    assert video.copy_path(library / "Longer" / "IMG_1.jpg").is_file() and not (library / "B").exists()


def test_extra_copies_in_one_folder_leave_a_good_one(con, cfg, library):
    first = write_jpeg(library / "A" / "a.jpg", size=(600, 400), color="purple")
    for name in ("a copy.jpg", "a copy 2.jpg"):
        shutil.copy2(first, library / "A" / name)
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    spoil(first)  # the shortest name, which would be the one to keep
    check.check(con, cfg)
    folder = folder_id(con, rel("A"))
    r = cleanup.remove_copies(con, cfg, folder, folder)
    assert (r.moved, r.errors) == (2, [])
    assert [p.name for p in (library / "A").iterdir()] == ["a copy.jpg"]


def test_a_file_listed_under_two_paths_is_no_copy_of_itself(con, cfg, library):
    """One folder reached by two names (mounted twice, or a link to it) lists each file twice: moved as a copy of
    itself, the photo's only file would go. A second name of the file itself (a hard link) is one that stays."""
    write_jpeg(library / "A" / "IMG_1.jpg", size=(600, 400), color="purple")
    try:
        os.symlink(library / "A", library / "B", target_is_directory=True)
    except OSError:
        pytest.skip("links can't be made here")
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    f = file_row(con, rel("A", "IMG_1.jpg"))
    folder = con.execute("INSERT INTO folder(path, name) VALUES (?, 'B')", (rel("B"),)).lastrowid
    twin = con.execute("""INSERT INTO file(path, folder_id, image_id, size, mtime, last_seen)
                          VALUES (?, ?, ?, ?, ?, '')""",
                       (rel("B", "IMG_1.jpg"), folder, f["image_id"], f["size"], f["mtime"])).lastrowid
    con.commit()
    assert cleanup.remove_files(con, cfg, [twin], "test").moved == 0 and (library / "A" / "IMG_1.jpg").is_file()
    os.link(library / "A" / "IMG_1.jpg", library / "linked.jpg")
    con.execute("UPDATE file SET path = ? WHERE id = ?", (rel("linked.jpg"), twin))
    con.commit()
    assert cleanup.remove_files(con, cfg, [f["id"]], "test").moved == 1 and (library / "linked.jpg").is_file()


def test_empty_keeps_a_photo_whose_other_copy_went_meanwhile(con, cfg, library):
    """Removed as a copy, with another that stayed: emptying the Removed folder looks for that one once more. A photo
    removed altogether on purpose is deleted, whatever the catalog remembers of files long gone."""
    a, b, in_a, in_b = two_copies(con, cfg, library)
    assert cleanup.remove_copies(con, cfg, in_a, in_b).moved == 1
    b.unlink()
    for _ in range(2):  # before the scan has seen that it is gone, and after
        r = cleanup.empty_removed(con, cfg)
        assert r.moved == 0 and "restore this one" in r.errors[0] and removed(cfg, rel("A", "IMG_1.jpg")).is_file()
        scan(con, cfg)
    batch = file_row(con, rel("A", "IMG_1.jpg"))["removed_batch"]
    assert cleanup.restore(con, cfg, batch=batch).moved == 1 and a.is_file()
    cleanup.remove_images(con, cfg, [file_row(con, rel("A", "IMG_1.jpg"))["image_id"]], "blurry")
    r = cleanup.empty_removed(con, cfg)
    assert (r.moved, r.errors) == (1, []) and not removed(cfg, rel("A", "IMG_1.jpg")).exists()


def test_removed_photos_leave_every_list_until_restored(lib, cfg, library):
    con = lib
    image_id = file_row(con, ZOO_A)["image_id"]
    client = TestClient(webapp.create_app(cfg), client=LAN)
    r = client.post("/api/images/remove", json={"image_ids": [image_id], "reason": "test"})
    assert r.status_code == 403  # only from the app's own pages
    r = client.post("/api/images/remove", json={"image_ids": [image_id], "reason": "test"}, headers=APP)
    assert r.json() == {"moved": 2, "errors": [], "more_errors": 0,  # said at the foot of the page
                        "message": "Moved 1 photo (2 files) to Removed. Cleanup → Removed puts them back."}
    assert not (cfg.share_root / ZOO_A).exists() and not (cfg.share_root / ZOO_B).exists()
    assert search.query(con, "zoo") == []
    assert f'href="/image/{image_id}' not in client.get(f"/folder/{folder_id(con, rel('2012', 'Zoo'))}").text
    page = client.get(f"/image/{image_id}").text
    assert page.count("in the Removed folder (test)") == 2 and "Restore" in page
    # said first of all, with Restore, before when it was taken
    first = page[page.index('class="note put-away"'):page.index('class="photo-summary"')]
    assert "In the Removed folder" in first and re.search(r'data-api="/api/files/\d+/restore"', first)

    removed = client.get("/cleanup/removed").text
    assert "2 files in" in removed and "test" in removed
    batch = file_row(con, ZOO_A)["removed_batch"]
    back = client.post(f"/api/removed/restore?batch={batch}", headers=APP).json()
    assert back["moved"] == 2 and back["message"] == "Put 1 photo (2 files) back where they were."
    assert (cfg.share_root / ZOO_A).is_file() and (cfg.share_root / ZOO_B).is_file()
    assert len(search.query(con, "zoo")) == 1
    assert "put-away" not in client.get(f"/image/{image_id}").text


def test_empty_deletes_for_good(lib, cfg, library):
    con = lib
    cleanup.remove_images(con, cfg, [file_row(con, ZOO_A)["image_id"]], "test")
    assert removed(cfg, ZOO_A).is_file()
    r = cleanup.empty_removed(con, cfg)
    assert (r.moved, r.errors) == (2, [])
    assert file_row(con, ZOO_A) is None and file_row(con, ZOO_B) is None
    assert list((cfg.share_root / "lib-Removed").iterdir()) == []  # no empty folders left behind
    assert scan(con, cfg).new == 0  # and the photos stay gone


def test_name_clash_in_removed_folder(lib, cfg, library):
    con = lib
    removed(cfg, ZOO_A).parent.mkdir(parents=True)
    removed(cfg, ZOO_A).write_bytes(b"removed earlier")
    cleanup.remove_files(con, cfg, [file_row(con, ZOO_A)["id"]], "test")
    assert file_row(con, ZOO_A)["removed_path"] == "lib-Removed/2012/Zoo/DSC_0001 (2).jpg"
    assert removed(cfg, ZOO_A).read_bytes() == b"removed earlier"


def test_put_back_by_hand_is_noticed(lib, cfg, library):
    con = lib
    cleanup.remove_files(con, cfg, [file_row(con, ZOO_B)["id"]], "test")
    removed(cfg, ZOO_B).rename(cfg.share_root / ZOO_B)
    scan(con, cfg)
    f = file_row(con, ZOO_B)
    assert f["missing"] == 0 and f["removed_at"] is None


def test_files_deleted_in_the_removed_folder_by_hand_are_forgotten(lib, cfg, library):
    """The scan never walks the Removed folders, so nothing noticed a file deleted there by hand: its row went on
    claiming room on the storage meter and offering to put the photo back, and its preview was kept for ever."""
    con = lib
    image_id = file_row(con, ZOO_A)["image_id"]
    sha = con.execute("SELECT sha256 FROM image WHERE id = ?", (image_id,)).fetchone()[0]
    cleanup.remove_images(con, cfg, [image_id], "test")
    assert removed(cfg, ZOO_A).is_file() and removed(cfg, ZOO_B).is_file()
    assert cfg.preview_path(sha).is_file()
    assert cleanup.forget_deleted(con, cfg) == 0  # both files are there to be put back

    removed(cfg, ZOO_A).unlink()  # deleted over the share
    assert cleanup.forget_deleted(con, cfg) == 1
    assert file_row(con, ZOO_A) is None and file_row(con, ZOO_B)["removed_at"] is not None
    assert cleanup.drop_derivatives(con, cfg) == 0 and cfg.preview_path(sha).is_file()  # the other copy can come back

    removed(cfg, ZOO_B).unlink()
    assert cleanup.forget_deleted(con, cfg) == 1 and file_row(con, ZOO_B) is None
    assert con.execute("SELECT count(*) FROM file WHERE removed_at IS NOT NULL").fetchone()[0] == 0
    assert cleanup.drop_derivatives(con, cfg) == 1 and not cfg.preview_path(sha).is_file()
    assert cleanup.forget_deleted(con, cfg) == 0


def test_a_file_back_in_removed_as_it_is_forgotten_keeps_its_row(lib, cfg, library):
    """The worker looks for the file first and drops its row after: someone who put it back and removed it again in
    between would have a file in the Removed folder that the site knows nothing of."""
    cleanup.remove_images(lib, cfg, [file_row(lib, ZOO_A)["image_id"]], "test")
    row = file_row(lib, ZOO_A)
    assert removed(cfg, ZOO_A).is_file() and cleanup._forget(lib, [row["id"]], cfg) == 0
    assert file_row(lib, ZOO_A)["removed_path"] == row["removed_path"]


def test_emptying_forgets_nothing_while_the_disk_is_away(lib, cfg, library):
    """An unmounted share is an empty folder: what was removed from it stays listed, to put back or delete once it is
    back; what was removed from a folder that is there goes."""
    con, root = lib, library.parent
    write_jpeg(root / "more" / "one.jpg", color="purple")
    cfg = replace(cfg, folders=("lib", "more"))
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    cleanup.remove_images(con, cfg, [file_row(con, ZOO_A)["image_id"], file_row(con, "more/one.jpg")["image_id"]], "test")
    write_jpeg(root / "more" / "two.jpg", color="orange")
    away = root.parent / "away"
    away.mkdir()
    shutil.move(root / "lib-Removed", away / "lib-Removed")
    shutil.move(library, away / "lib")
    library.mkdir()
    r = cleanup.empty_removed(con, cfg)
    assert r.moved == 1 and len(r.errors) == 1 and r.errors[0].startswith("lib: its disk")
    assert not (root / "more-Removed" / "one.jpg").exists() and file_row(con, ZOO_A)["removed_at"]
    r = cleanup.empty_removed(con, replace(cfg, folders=("more",)))  # nor when it isn't watched any more
    assert r.moved == 0 and file_row(con, ZOO_A)["removed_at"]
    library.rmdir()
    shutil.move(away / "lib", library)
    shutil.move(away / "lib-Removed", root / "lib-Removed")
    assert cleanup.empty_removed(con, cfg).moved == 2 and not removed(cfg, ZOO_A).exists()


def test_emptying_when_nothing_is_left_in_the_watched_folder(lib, cfg, library):
    """Everything in it was moved elsewhere by hand, which looks like a disk that is away for as long as it is
    watched. What was removed from it can be seen all the same, so it can be deleted."""
    con = lib
    cleanup.remove_images(con, cfg, [file_row(con, ZOO_A)["image_id"]], "test")
    shutil.move(library, library.parent / "elsewhere")
    library.mkdir()
    assert scan(con, cfg).errors
    r = cleanup.empty_removed(con, cfg)
    assert (r.moved, r.errors) == (2, []) and not removed(cfg, ZOO_A).exists()


STOPPED = """
import os, sys
from pathlib import Path
from lineagebox import cleanup, db
from lineagebox.config import Config
root, at = Path(sys.argv[1]), int(sys.argv[2])
cfg = Config(share_root=root, folders=("lib",), data_dir=root / "data", update_repository="", telemetry_url="")
con, real, moved = db.connect(cfg), cleanup.move_file, []
def move_file(*args, **kw):
    real(*args, **kw)
    moved.append(1)
    if len(moved) == at:
        os._exit(9)  # the power goes, or Docker stops the container
cleanup.move_file = move_file
cleanup.remove_images(con, cfg, [r[0] for r in con.execute("SELECT id FROM image ORDER BY id")], "blurry")
"""


@pytest.mark.parametrize("first", ["the web app", "the worker"])
def test_a_removal_cut_short_is_recorded_at_the_next_start(lib, cfg, library, first):
    """LineageBox stopped while it moved photos to Removed: those it had moved are on the Removed page, with their
    previews, and can be put back; those it hadn't are in the library as before."""
    con, root = lib, library.parent
    (library / "2012" / "Zoo" / "DSC_0001.jpg.xmp").write_text("x")
    before = sorted(p.relative_to(root).as_posix() for p in library.rglob("*") if p.is_file())
    done = subprocess.run([sys.executable, "-c", STOPPED, str(root), "2"], cwd=Path(cleanup.__file__).parents[1])
    assert done.returncode == 9
    away = {p.relative_to(root).as_posix() for p in (root / "lib-Removed").rglob("*") if p.is_file()}
    assert len(away) == 2
    if first == "the web app":
        webapp.create_app(cfg)
    s = scan(con, cfg)
    assert not s.errors
    cleanup.forget_deleted(con, cfg)
    assert cleanup.drop_derivatives(con, cfg) == 0
    rows = con.execute("SELECT * FROM file WHERE removed_path IS NOT NULL").fetchall()
    assert {r["removed_path"] for r in rows} == away - {r["removed_path"] + ".xmp" for r in rows}
    assert all(r["missing"] and r["removed_at"] and r["removed_reason"] == "blurry" for r in rows)
    [batch] = cleanup.removed_batches(con)
    assert cleanup.restore(con, cfg, batch=batch["batch"]).errors == []
    assert sorted(p.relative_to(root).as_posix() for p in library.rglob("*") if p.is_file()) == before
    assert not con.execute("SELECT 1 FROM file WHERE missing OR removed_path IS NOT NULL").fetchone()


def test_nothing_is_forgotten_while_a_watched_folder_is_away(lib, cfg, library):
    """An unmounted share is an empty folder, where every file would look deleted."""
    con = lib
    cleanup.remove_files(con, cfg, [file_row(con, ZOO_B)["id"]], "test")
    away = replace(cfg, folders=("nowhere",))
    removed(cfg, ZOO_B).unlink()
    assert cleanup.forget_deleted(con, away) == 0 and file_row(con, ZOO_B) is not None
    assert cleanup.forget_deleted(con, replace(cfg, folders=())) == 0
    assert cleanup.forget_deleted(con, cfg) == 1  # the folder is there: the file really is gone


def test_similar_shots_keep_the_group_searchable(lib, cfg):
    con = lib
    a, b = [r[0] for r in con.execute("SELECT id FROM image WHERE error IS NULL AND format = 'jpeg' ORDER BY id LIMIT 2")]
    con.execute("UPDATE image SET dup_group_id = ?, width = 100, height = 100, taken_at_source = 'exif', sharpness = 50 WHERE id = ?", (a, a))
    con.execute("UPDATE image SET dup_group_id = ?, width = 100, height = 100, taken_at_source = 'exif', sharpness = 80 WHERE id = ?", (a, b))
    _record(con, a, "fake", FakeOllama(cfg).chat_json("", "Catalog this photo.", {}, b"x")[0], FolderIndex(con))
    con.commit()
    groups, total = cleanup.similar_groups(con)
    assert total == 1 and [m["id"] for m in groups[0]["members"] if m["keep"]] == [b]  # same size: the sharper

    cleanup.remove_images(con, cfg, [a], "similar shots")  # the group's representative goes
    assert con.execute("SELECT dup_group_id FROM image WHERE id = ?", (b,)).fetchone()[0] == b
    assert [r["id"] for r in search.query(con, "goat")] == [b]  # still found, with the shared description
    assert cleanup.similar_groups(con)[1] == 0


def test_sharpness_and_lists(lib, cfg):
    con = lib
    assert quality.measure(con, cfg, show_progress=False) > 0
    assert con.execute("SELECT count(*) FROM image WHERE error IS NULL AND sharpness IS NULL").fetchone()[0] == 0
    flat, total = cleanup.blurry(con, below=1e9)
    assert total == len(flat) > 0 and [r["sharpness"] for r in flat] == sorted(r["sharpness"] for r in flat)

    image_id = file_row(con, ZOO_A)["image_id"]
    answer = FakeOllama(cfg).chat_json("", "Catalog this photo.", {}, b"x")[0]
    _record(con, image_id, "fake", {**answer, "caption": "Exposed wiring inside an electrical box.", "people_count": 0},
            FolderIndex(con))
    con.commit()
    found = cleanup.reference_photos(con)
    assert [p["id"] for p in found["repairs"]] == [image_id] and found["repairs"][0]["matched"] == "wiring"
    con.execute("UPDATE analysis SET people_count = 2 WHERE image_id = ?", (image_id,))
    assert cleanup.reference_photos(con)["repairs"] == []  # photos with people are never "reference photos"


def test_cleanup_pages(lib, cfg):
    client = TestClient(webapp.create_app(cfg), client=LAN)
    for url in ("/cleanup", "/cleanup/copies", "/cleanup/similar", "/cleanup/blurry", "/cleanup/reference/papers",
                "/cleanup/removed", "/search?q=zoo&select=1"):
        r = client.get(url)
        assert r.status_code == 200, url
    copies = client.get("/cleanup/copies").text
    assert "Remove the copies from this folder" in copies and "1 pair of folders holds" in copies
    # each folder's side has a class of its own: .side is the menu at the side, whose rules hid them on a phone
    assert copies.count('class="copy-side"') == 2 and copies.count('class="side"') == 1
    assert client.get("/cleanup/reference/nope").status_code == 404


def test_the_cleanup_page_opens_before_its_numbers_are_worked_out(lib, cfg):
    settings.put(lib, "photo_backs", True)  # Backs of prints' card shows only when they are read
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/cleanup").text
    cards = len(re.findall(r'class="card[ "]', page))  # Private papers' card has a class of its own too
    assert page.count('class="num loading"') == cards > 10  # every card waits for its number
    for part in cleanup_routes.COUNTS:
        assert f'data-later="/cleanup/counts/{part}"' in page, part
        r = client.get(f"/cleanup/counts/{part}")
        assert r.status_code == 200 and "loading" not in r.text, part
    copies = client.get("/cleanup/counts/copies").text  # ZOO_A and ZOO_B are the same photo
    assert 'href="/cleanup/copies"' in copies and '<span class="num">1</span>' in copies
    assert page.count('href="/cleanup/reference/') == len(cleanup.REFERENCE_LABELS)
    # every card waits under Loading, then says where it goes (app.js data-goes): Needs attention with something to
    # look at, else No issues, and the lists of what was done always No issues, so the page doesn't shuffle
    loading = page[page.index('id="cleanup-loading"'):page.index('id="cleanup-needs-part"')]
    assert loading.count('class="num loading"') == cards and "data-goes" not in loading
    assert 'id="cleanup-needs"' in page and 'id="cleanup-clear"' in page
    assert 'href="/cleanup/copies" data-goes="#cleanup-needs"' in copies
    assert 'href="/cleanup/damaged" data-goes="#cleanup-clear"' in client.get("/cleanup/counts/damaged").text
    assert 'href="/cleanup/removed" data-goes="#cleanup-clear"' in client.get("/cleanup/counts/removed").text
    assert 'data-goes="#cleanup-clear"' in client.get("/cleanup/counts/changes").text
    assert client.get("/cleanup/counts/nope").status_code == 404


def test_kept_photos_are_not_suggested_again(lib, cfg):
    con = lib
    quality.measure(con, cfg, show_progress=False)
    blurry_ids = lambda: [r["id"] for r in cleanup.blurry(con, below=1e9)[0]]
    image_id = file_row(con, ZOO_A)["image_id"]
    answer = FakeOllama(cfg).chat_json("", "Catalog this photo.", {}, b"x")[0]
    _record(con, image_id, "fake", {**answer, "caption": "A stack of receipts.", "people_count": 0}, FolderIndex(con))
    con.commit()
    assert image_id in blurry_ids() and [p["id"] for p in cleanup.reference_photos(con)["papers"]] == [image_id]

    assert cleanup.keep_images(con, [image_id]) == 1
    assert image_id not in blurry_ids() and cleanup.reference_photos(con)["papers"] == []
    assert cleanup.summary(con, 1e9)["kept"] == 1 and [r["id"] for r in cleanup.kept(con)[0]] == [image_id]
    # the Cleanup card counts the photos and the folder pairs kept, as its page lists both
    con.execute("INSERT INTO kept_copies(folder_a, folder_b, kept_at) VALUES (1, 2, '2026-11-08T10:00:00')")
    con.commit()
    card = TestClient(webapp.create_app(cfg), client=LAN).get("/cleanup/counts/kept").text
    assert '<span class="num">2</span>' in card and "1 photo,\n1 folder pair." in card
    con.execute("DELETE FROM kept_copies")
    cleanup.keep_images(con, [image_id], keep=False)
    assert image_id in blurry_ids()

    a, b = [r[0] for r in con.execute("SELECT id FROM image WHERE error IS NULL AND format = 'jpeg' ORDER BY id LIMIT 2")]
    con.execute("UPDATE image SET dup_group_id = ? WHERE id IN (?, ?)", (a, a, b))
    con.commit()
    assert cleanup.similar_groups(con)[1] == 1
    cleanup.keep_group(con, a)
    assert cleanup.similar_groups(con)[1] == 0

    # every photo kept but the suggested keep: nothing left to clear, so neither the page nor its card has the group
    cleanup.keep_images(con, [a, b], keep=False)
    con.execute("UPDATE image SET width = 200, height = 200 WHERE id = ?", (b,))  # b: the larger, the suggested keep
    con.commit()
    card = lambda: TestClient(webapp.create_app(cfg), client=LAN).get("/cleanup/counts/similar").text  # noqa: E731
    assert '<span class="num">1</span>' in card()
    cleanup.keep_images(con, [a])
    assert cleanup.similar_groups(con)[1] == 0 and cleanup.summary(con, 1e9, {"similar_groups"})["similar_groups"] == 0
    assert '<span class="num">0</span>' in card()  # a new app each time: the card's number is kept a minute

    pair = cleanup.copy_pairs(con)[0][0]
    cleanup.keep_copies(con, pair["b"], pair["a"])  # either order
    assert cleanup.copy_pairs(con)[1] == 0 and cleanup.kept(con)[1][0]["a"] == pair["a"]
    cleanup.keep_copies(con, pair["a"], pair["b"], keep=False)
    assert cleanup.copy_pairs(con)[1] == 1


def test_the_copies_card_counts_what_its_page_lists(con, cfg, library):
    """Folders someone chose to keep both of are no longer work to do, on the page or on the card."""
    a, b, in_a, in_b = two_copies(con, cfg, library)
    count = lambda: cleanup.summary(con, 1, {"redundant_copies"})["redundant_copies"]  # noqa: E731
    assert (cleanup.copy_pairs(con)[1], count()) == (2, 2)  # these two, and the library's Zoo folders
    cleanup.keep_copies(con, in_a, in_b)
    assert (cleanup.copy_pairs(con)[1], count()) == (1, 1)
    for name in ("C", "D"):  # two more copies: one of them can go for the kept pair, and one stay for the other
        shutil.copytree(library / "A", library / name)
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    in_c, in_d = folder_id(con, rel("C")), folder_id(con, rel("D"))
    assert count() == 3
    cleanup.keep_copies(con, in_c, in_a)
    cleanup.keep_copies(con, in_b, in_c)
    assert count() == 2  # A, B and C are kept together: D's is one too many, and one of the Zoo's
    for f in (in_a, in_b, in_c):
        cleanup.keep_copies(con, f, in_d)
    assert (cleanup.copy_pairs(con)[1], count()) == (1, 1)


def test_a_file_saved_again_is_no_copy_until_it_is_read(con, cfg, library):
    """The scan saw that another program saved it: it may be another picture now, so it isn't listed or counted."""
    a, b, in_a, in_b = two_copies(con, cfg, library)
    count = lambda: cleanup.summary(con, 1, {"redundant_copies"})["redundant_copies"]  # noqa: E731
    con.execute("UPDATE file SET changed = 1 WHERE path = ?", (rel("B", "IMG_1.jpg"),))
    con.commit()
    assert (cleanup.copy_pairs(con)[1], count()) == (1, 1)  # the library's Zoo folders alone
    cleanup.keep_copies(con, folder_id(con, rel("2012", "Zoo")), in_a)  # a kept pair takes the count another way
    assert (cleanup.copy_pairs(con)[1], count()) == (1, 1)


def test_keep_through_the_pages(lib, cfg):
    con = lib
    client = TestClient(webapp.create_app(cfg), client=LAN)
    image_id = file_row(con, ZOO_A)["image_id"]
    assert client.post("/api/images/keep", json={"image_ids": [image_id]}).status_code == 403
    assert client.post("/api/images/keep", json={"image_ids": [image_id]}, headers=APP).json() == {"kept": 1}
    assert "Undo" in client.get(f"/image/{image_id}").text
    assert f'value="{image_id}"' in client.get("/cleanup/kept").text
    pair = cleanup.copy_pairs(con)[0][0]
    assert client.post(f"/api/cleanup/copies/keep?a={pair['a']}&b={pair['b']}", headers=APP).status_code == 200
    assert "Nothing" not in client.get("/cleanup/kept").text and "List again" in client.get("/cleanup/kept").text
    assert client.post("/api/images/unkeep", json={"image_ids": [image_id]}, headers=APP).json() == {"kept": 1}
    assert "Keep (don" in client.get(f"/image/{image_id}").text


def _photo(con, id_, group, w, h, fmt="jpeg", taken="2012-06-03T10:00:00", source="exif", phash=0, sharp=50.0):
    con.execute("""INSERT INTO image(id, sha256, format, width, height, phash, taken_at, taken_at_source, sharpness,
                                     dup_group_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (id_, f"{id_:064x}", fmt, w, h, phash, taken, source, sharp, group))
    folder = con.execute("SELECT id FROM folder WHERE path = 'lib'").fetchone()[0]
    con.execute("INSERT INTO file(path, folder_id, image_id, size, mtime, last_seen) VALUES (?, ?, ?, ?, 1, '')",
                (f"lib/x/{id_}.{fmt}", folder, id_, w * h))


def test_similar_shots_by_kind(lib, cfg):
    con = lib
    _photo(con, 101, 101, 4000, 3000)                                   # a photo...
    _photo(con, 102, 101, 1000, 750)                                    # ...a small copy of it...
    _photo(con, 103, 101, 4000, 3000, taken="2012-06-03T10:00:05", sharp=90)  # ...and the next shot of a burst
    _photo(con, 201, 201, 3008, 2000, fmt="nef")                        # RAW + JPEG of one shot
    _photo(con, 202, 201, 3008, 2000)
    _photo(con, 301, 301, 2000, 1500, taken="2010-01-01T09:00:00")      # one copy kept its camera date...
    _photo(con, 302, 301, 2000, 1500, taken="2010-01-01T00:00:00", source="folder", phash=1)  # ...one lost it
    con.commit()

    def ticked(kind, keep_raw=True):
        return sorted(cleanup.similar_ticked(con, kind, keep_raw))

    assert ticked("smaller") == [102]                  # not the burst shot in the same group
    assert ticked("raw") == [202] and ticked("raw", keep_raw=False) == [201]
    assert ticked("undated") == [302]
    assert ticked("same") == [202, 302]                # same picture, same size
    assert ticked("burst") == [101, 102]               # the sharpest shot is suggested
    assert ticked("all") == [101, 102, 202, 302]
    counts = cleanup.similar_counts(con)
    assert (counts["smaller"], counts["raw"], counts["undated"], counts["burst"], counts["big"]) == (1, 1, 1, 1, 0)

    cleanup.keep_images(con, [102])  # kept on purpose: never ticked again
    assert ticked("smaller") == [] and 102 not in ticked("all")

    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/cleanup/similar?kind=raw&keep=jpeg").text
    assert 'aria-current="true">RAW + JPEG' in page and "the RAW file</span>" in page
    assert 'value="201" checked' in page and 'value="202" checked' not in page
    assert "Move the ticked photos in all 1 groups" in page
    assert "Move the ticked photos in all" not in client.get("/cleanup/similar?kind=burst").text  # look first
    assert client.get("/cleanup/similar?kind=nope").status_code == 404
    assert client.post("/api/similar/remove-all?kind=burst", headers=APP).status_code == 400


def test_the_similar_groups_are_read_once_a_page(lib, cfg, monkeypatch):
    """Reading every group takes a second or more on a big library: the page's list, its counts and what "Move all"
    would take share one reading, and the counts are kept while paging."""
    con = lib
    for n in range(60):
        _photo(con, 1000 + 2 * n, 1000 + 2 * n, 2000, 1500, sharp=90, taken=f"2012-06-03T10:{n:02d}:00")
        _photo(con, 1001 + 2 * n, 1000 + 2 * n, 2000, 1500, taken=f"2012-06-03T10:{n:02d}:00")
    con.commit()
    reads, counted, read, count = [], [], cleanup.similar_members, cleanup.similar_counts
    monkeypatch.setattr(cleanup, "similar_members", lambda *a, **k: reads.append(1) or read(*a, **k))
    monkeypatch.setattr(cleanup, "similar_counts", lambda *a, **k: counted.append(1) or count(*a, **k))
    client = TestClient(webapp.create_app(cfg), client=LAN)
    ticked = lambda html: len(re.findall(r'name="image" value="\d+" checked', html))  # noqa: E731
    page = client.get("/cleanup/similar?kind=same").text
    assert "all 60 groups (60 photos)" in page and ticked(page) == 25 and len(reads) == 1
    assert 'value="1001" checked' in page and 'value="1000" checked' not in page
    assert client.get("/cleanup/similar?kind=smaller").status_code == 200
    assert ticked(client.get("/cleanup/similar?kind=same&page=2").text) == 25
    assert len(reads) == 3 and len(counted) == 1


def big_and_small(con, cfg, library, cut=0):
    """The same picture twice, large in a/ and small in b/, in one group: their files and the photos' ids. cut: how
    many bytes are missing at the end of each."""
    im = Image.linear_gradient("L").resize((1200, 800)).convert("RGB")
    im.paste((200, 30, 30), (100, 80, 500, 700))
    im.paste((30, 30, 200), (650, 300, 1100, 500))
    big, small = library / "a" / "big.jpg", library / "b" / "small.jpg"
    for path in (big, small):
        path.parent.mkdir()
    im.save(big)
    im.resize((600, 400)).save(small)
    if cut:
        for path in (big, small):
            path.write_bytes(path.read_bytes()[:-cut])
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    dedup.group(con)
    ids = [file_row(con, rel(*p))["image_id"] for p in (("a", "big.jpg"), ("b", "small.jpg"))]
    return big, small, *ids


def test_similar_shots_are_kept_when_the_one_to_stay_is_gone(con, cfg, library):
    """The larger photo was deleted by hand since the last scan: neither "Move all" nor the ticked photos of the page
    take the smaller one, which is all there is of the picture. A group ticked whole goes, as asked."""
    big, small, big_id, small_id = big_and_small(con, cfg, library)
    client = TestClient(webapp.create_app(cfg), client=LAN)
    away = big.rename(library.parent / "big.jpg")
    assert cleanup.similar_ticked(con, "smaller") == [small_id]  # the catalog doesn't know yet
    r = client.post("/api/similar/remove-all?kind=smaller", headers=APP).json()
    assert r["moved"] == 0 and "the photo that would stay instead" in r["errors"][0] and small.is_file()
    assert 'data-select-api="/api/similar/remove"' in client.get("/cleanup/similar?kind=smaller").text
    body = {"image_ids": [small_id], "reason": "similar shots: smaller copies"}
    assert client.post("/api/similar/remove", json=body, headers=APP).json()["moved"] == 0 and small.is_file()
    away.rename(big)
    assert client.post("/api/similar/remove", json=body, headers=APP).json()["moved"] == 1 and not small.exists()
    # and once more as the Removed folder is emptied
    big.rename(away)
    for _ in range(2):
        r = cleanup.empty_removed(con, cfg)
        assert r.moved == 0 and removed(cfg, rel("b", "small.jpg")).is_file()
        scan(con, cfg)
    away.rename(big)
    scan(con, cfg)
    assert cleanup.empty_removed(con, cfg).moved == 1


def test_similar_shots_of_a_page_open_for_a_while(con, cfg, library):
    """The smaller one was moved, and then the larger is ticked on the page as it was before (gone back to in the
    browser): that would leave neither, though the page shows one that stays."""
    big, small, big_id, small_id = big_and_small(con, cfg, library)
    move = lambda *ids: cleanup.remove_images(con, cfg, list(ids), "similar shots: all groups", similar=True)  # noqa: E731
    assert move(small_id).moved == 1
    r = move(big_id)
    assert r.moved == 0 and "no longer there" in r.errors[0] and big.is_file()
    dedup.group(con)  # the worker's next pass: it has no group any more
    assert move(big_id).moved == 0
    cleanup.restore(con, cfg, [file_row(con, rel("b", "small.jpg"))["id"]])
    dedup.group(con)
    assert move(big_id).moved == 1 and small.is_file()


def test_similar_shots_that_are_all_damaged(con, cfg, library):
    """A damaged photo goes for another of its group that is damaged too, as read; a whole one never does."""
    _, _, _, small_id = big_and_small(con, cfg, library, cut=200)
    check.check(con, cfg)
    assert len(check.damaged(con)) == 2
    con.execute("UPDATE file SET damage = NULL WHERE image_id = ?", (small_id,))
    con.commit()
    assert cleanup.remove_images(con, cfg, [small_id], "similar shots: all groups", similar=True).moved == 0
    con.execute("UPDATE file SET damage = 'is cut short' WHERE image_id = ?", (small_id,))
    con.commit()
    assert cleanup.remove_images(con, cfg, [small_id], "similar shots: all groups", similar=True).moved == 1


def test_all_of_a_similar_group_can_go(con, cfg, library):
    big, small, big_id, small_id = big_and_small(con, cfg, library)
    r = cleanup.remove_images(con, cfg, [big_id, small_id], "similar shots: all groups", similar=True)
    assert (r.moved, r.errors) == (2, [])
    r = cleanup.empty_removed(con, cfg)
    assert (r.moved, r.errors) == (2, []) and not removed(cfg, rel("b", "small.jpg")).exists()


def test_similar_shots_never_leave_only_a_damaged_photo(lib, cfg):
    """A photo known to be damaged is no reason to clear another: it isn't the suggested keep, and what it would
    leave alone with it isn't ticked."""
    con = lib
    _photo(con, 701, 701, 4000, 3000, sharp=90)                             # damaged, the largest and sharpest
    _photo(con, 702, 701, 1000, 750)                                        # a smaller copy of it
    _photo(con, 711, 711, 2000, 1500, sharp=90)                             # damaged...
    _photo(con, 712, 711, 2000, 1500)                                       # ...and a whole one of the same size
    _photo(con, 721, 721, 3008, 2000, fmt="nef")                            # a damaged RAW and its JPEG
    _photo(con, 722, 721, 3008, 2000)
    con.execute("UPDATE file SET damage = 'cut short' WHERE image_id IN (701, 711, 721)")
    con.commit()
    assert cleanup.similar_ticked(con, "smaller") == []
    assert sorted(cleanup.similar_ticked(con, "same")) == [711, 721]
    assert cleanup.similar_ticked(con, "raw") == [] and cleanup.similar_ticked(con, "raw", keep_raw=False) == [721]
    assert sorted(cleanup.similar_ticked(con, "all")) == [701, 711, 721]
    page = TestClient(webapp.create_app(cfg), client=LAN).get("/cleanup/similar").text
    assert page.count("damaged file</span>") == 3


def test_similar_shots_say_what_only_one_holds(lib, cfg):
    """A copy holding what the photos staying don't (a date set by hand, people, tags, an album...) is left unticked,
    saying what, and out of "Move all"; its date can be given to the suggested keep, and then it is ticked."""
    con = lib
    _photo(con, 401, 401, 4000, 3000, taken="2026-01-05T08:00:00", source="mtime")  # the original, dated by file time
    _photo(con, 402, 401, 1000, 750, taken="1987-07-16T00:00:00", source="user")    # a small copy, dated by hand
    con.execute("UPDATE image SET date_text = 'summer 1987', date_from = '1987-06-01', date_to = '1987-08-31' "
                "WHERE id = 402")
    _photo(con, 501, 501, 2000, 1500)                                      # the same picture twice, both dated
    _photo(con, 502, 501, 2000, 1500, sharp=90)                            # by the camera: the sharper is kept...
    pid = con.execute("INSERT INTO person(name) VALUES ('Anna Miller')").lastrowid
    con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (501, ?, '2026-12-07T10:00:00')",
                (pid,))  # ...but people were added to the other by hand,
    tag = con.execute("INSERT INTO tag(name) VALUES ('picnic')").lastrowid
    con.execute("INSERT INTO image_tag(image_id, tag_id, source) VALUES (501, ?, 'user')", (tag,))  # a tag,
    album = con.execute("INSERT INTO album(name, created_at, changed_at) VALUES ('Summer', '', '')").lastrowid
    con.execute("INSERT INTO album_photo(album_id, image_id, position, added_at) VALUES (?, 501, 0, '')", (album,))
    con.execute("INSERT INTO comment(image_id, kind, text, at) VALUES (501, 'caption', 'At the lake', '')")
    con.execute("INSERT INTO favourite(image_id, at) VALUES (501, '')")  # an album, a caption and a heart
    _photo(con, 601, 601, 2000, 1500)                                      # a camera's date...
    _photo(con, 602, 601, 2000, 1500, source="user")                       # ...and one set by hand: a person's
    con.execute("UPDATE image SET date_text = 'Jun 3, 2012' WHERE id = 602")  # word wins, and the camera's goes
    con.commit()

    assert cleanup.similar_ticked(con, "smaller") == [] and cleanup.similar_counts(con)["smaller"] == 1
    assert sorted(cleanup.similar_ticked(con, "same")) == [601]
    groups = {g["id"]: {m["id"]: m for m in g["members"]} for g in cleanup.similar_groups(con, "all")[0]}
    assert groups[401][401]["keep"] and groups[401][402]["only"] == {"date": "user"}
    assert groups[501][502]["keep"] and not groups[501][501]["tick"]
    assert groups[501][501]["only"] == {"people": ["Anna Miller"], "tags": ["picnic"], "albums": ["Summer"],
                                        "caption": True, "favorite": True}
    assert groups[601][602]["keep"] and groups[601][601]["tick"] and not groups[601][601]["only"]

    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/cleanup/similar?kind=smaller").text
    assert "<b>summer 1987</b> · set by hand" in page and "Jan 5, 2026 · file time" in page
    assert "no camera date" not in page and 'value="402" checked' not in page
    assert "only this one has: the date set by hand (summer 1987)." in page
    assert """data-api="/api/images/401/date" data-body='{"date": "summer 1987"}'""" in page
    page = client.get("/cleanup/similar").text
    assert ("only this one has: Anna Miller named; the tag “picnic”; the album “Summer”; a caption; "
            "a favorite ♡.") in page
    assert 'data-api="/api/images/502/date"' not in page  # nothing to give: it has a camera date too

    assert client.post("/api/images/401/date", json={"date": "summer 1987"}, headers=APP).status_code == 200
    assert cleanup.similar_ticked(con, "smaller") == [402]  # the keep has its date: the small copy can go


def test_page_sizes(lib, cfg):
    con = lib
    for n in range(60):
        _photo(con, 500 + n, None, 100, 100, sharp=1.0 + n / 100)  # 60 blank photos, worst first
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    tiles = lambda html: html.count('name="image"')

    page = client.get("/cleanup/blurry").text
    assert tiles(page) == 60 and "1–60 of 60" in page  # 100 to start with
    page = client.get("/cleanup/blurry?per=25&page=2").text
    assert tiles(page) == 25 and "26–50 of 60" in page and "page 2 of 3" in page
    assert 'href="?per=50&amp;page=1"' in page  # a bigger page that still starts with photo 26
    past = client.get("/cleanup/blurry?per=25&page=9").text  # the last page's photos were just moved: what is last now
    assert tiles(past) == 10 and "Nothing here." not in past
    assert client.cookies.get("per_blurry") == "25"
    page = client.get("/cleanup/blurry").text  # remembered for this list...
    assert tiles(page) == 25
    assert tiles(client.get("/cleanup/blurry?per=all").text) == 60
    assert tiles(client.get("/cleanup/blurry?per=7").text) == 60  # ...and only the offered sizes are taken
    assert "per_similar" not in client.cookies  # ...but not for the others


def test_similar_shots_survive_odd_rows(lib, cfg):
    """A photo listed twice in its group (a damaged index did that) or without a known size never breaks the page."""
    from lineagebox.cleanup import _mark
    a = {"id": 1, "pixels": 0, "dated": True, "taken_at": "t", "phash": 0, "sharpness": 1.0, "bytes": 1,
         "kept_at": None, "format": "jpeg"}
    for kind in cleanup.SIMILAR_KINDS:
        _mark(kind, [a, dict(a)], True)  # the same photo twice, size unknown
        _mark(kind, [a, {**a, "id": 2}], True)  # two photos of unknown size: neither is a "smaller copy"
    assert not _mark("smaller", [a, {**a, "id": 2}], True)


def test_members_clean_up_what_they_see(con, cfg, library):
    """Blank and blurry, and Similar shots, for a member: of the photos they see, never one they don't. Their own
    uploads they move to Removed as before; the rest they suggest for removal (tests/test_member_cleanup.py)."""
    from lineagebox import settings
    from tests import family_fixture as fx
    from tests.test_uploads import client, jpeg, upload

    site = fx.build(con, cfg, library)
    p, photos = site["people"], site["photos"]
    fx.account(con, p["Sam"], "sam@example.com", "admin")
    cora = fx.account(con, p["Cora"], "cora@example.com")
    settings.save(con, cfg, {"accounts_enabled": True})
    for name, color in (("a.jpg", "red"), ("b.jpg", "green"), ("c.jpg", "blue")):
        assert upload(client(cfg, con, cora), name, jpeg(color), folder="Trip").status_code == 200
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    up = {n: con.execute("SELECT image_id FROM file WHERE path LIKE ?", (f"%/Trip/{n}",)).fetchone()[0]
          for n in ("a.jpg", "b.jpg", "c.jpg")}
    hers_too = photos["cora_bart.jpg"]  # a photo she sees, not one she uploaded
    con.execute("UPDATE image SET sharpness = 80, dup_group_id = NULL")
    con.execute("UPDATE image SET dup_group_id = ? WHERE id IN (?, ?, ?)", (up["a.jpg"], up["a.jpg"], up["b.jpg"],
                                                                            hers_too))
    con.execute("UPDATE image SET sharpness = 1 WHERE id IN (?, ?, ?)", (up["c.jpg"], hers_too, photos["zed.jpg"]))
    con.commit()

    as_cora = client(cfg, con, cora)
    page = as_cora.get("/cleanup").text
    assert 'data-later="/cleanup/counts/blurry"' in page and 'data-later="/cleanup/counts/similar"' in page
    assert 'data-later="/cleanup/counts/copies"' not in page
    assert '<span class="num">2</span>' in as_cora.get("/cleanup/counts/blurry").text
    assert '<span class="num">1</span>' in as_cora.get("/cleanup/counts/similar").text
    blurry = as_cora.get("/cleanup/blurry").text
    assert f'value="{up["c.jpg"]}"' in blurry and f'value="{hers_too}"' in blurry
    assert f'value="{photos["zed.jpg"]}"' not in blurry and "/api/images/keep" not in blurry
    similar = as_cora.get("/cleanup/similar").text
    assert all(f'value="{i}"' in similar for i in (up["a.jpg"], up["b.jpg"], hers_too))
    assert "Keep all" not in similar and "Suggest 0 for removal" in similar
    assert as_cora.post("/api/similar/remove-all?kind=same", headers=APP).status_code in (403, 404)

    r = as_cora.post("/api/images/remove", json={"image_ids": [up["c.jpg"]], "reason": "blank or blurry"}, headers=APP)
    assert r.status_code == 200 and r.json()["moved"] == 1, r.text
    assert as_cora.post("/api/images/remove", json={"image_ids": [hers_too]}, headers=APP).status_code == 404

    sam = client(cfg, con, fx.account(con, p["Bart"], "bart@example.com", "admin"))
    everyone = sam.get("/cleanup/blurry").text  # an admin's: the whole library's
    assert f'value="{hers_too}"' in everyone and f'value="{photos["zed.jpg"]}"' in everyone
