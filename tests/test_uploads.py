"""Members' uploads (into their own folder, checked, never half-read), downloads as zips of only what they see, and
photos and folders an admin hides from members."""
import asyncio
import io
import os
import shutil
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from lineagebox import access, accounts, clock, settings, tools, tours, uploads
from lineagebox.ingest import ingest
from lineagebox.scan import scan
from lineagebox.web import app as webapp
from lineagebox.web.site import ASK_EVERY
from tests import family_fixture as fx
from tests.conftest import LAN

APP = {"X-Requested-With": "lineagebox"}


def jpeg(color="red") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (120, 90), color).save(out, "JPEG")
    return out.getvalue()


@pytest.fixture
def site(con, cfg, library):
    fam = fx.build(con, cfg, library)
    p = fam["people"]
    fam["who"] = {"Sam": fx.account(con, p["Sam"], "sam@example.com", "admin"),
                  "Cora": fx.account(con, p["Cora"], "cora@example.com"),
                  "Tina": fx.account(con, p["Tina"], "tina@example.com")}
    settings.save(con, cfg, {"accounts_enabled": True})
    return fam


def client(cfg, con, account, app=None):
    """A browser signed in as account; clients of one app share what it keeps (each account's view)."""
    c = TestClient(app or webapp.create_app(cfg), client=LAN, follow_redirects=False)
    c.cookies.set(accounts.COOKIE, accounts.new_session(con, account["id"], 30))
    return c


def upload(c, path, data, folder=""):
    return c.post("/api/upload", params={"path": path, "folder": folder}, content=data, headers=APP)


def test_uploads_go_into_their_own_folder(site, cfg, con, library):
    cora = client(cfg, con, site["who"]["Cora"])
    pid = site["people"]["Cora"]
    r = upload(cora, "Trip/beach.jpg", jpeg(), folder="Summer 2025")
    assert r.status_code == 200, r.text
    folder = f"{library.name}/Family uploads/{pid}"
    assert r.json()["saved"] == f"{folder}/Summer 2025/Trip/beach.jpg"
    assert (cfg.share_root / folder / "Summer 2025" / "Trip" / "beach.jpg").read_bytes() == jpeg()
    assert accounts.get(con, site["who"]["Cora"]["id"])["upload_folder"] == folder
    assert settings.get(con, "run_requested")  # the worker is asked to come
    again = upload(cora, "Trip/beach.jpg", jpeg("blue"), folder="Summer 2025")
    assert again.json()["saved"].endswith("Trip/beach (2).jpg")  # never over another
    for sent_again, kept in ((jpeg(), "beach.jpg"), (jpeg("blue"), "beach (2).jpg")):  # shared again: kept once
        same = upload(cora, "Trip/beach.jpg", sent_again, folder="Summer 2025").json()
        assert same == {"saved": f"{folder}/Summer 2025/Trip/{kept}", "already": True}
    assert sorted(p.name for p in (cfg.share_root / folder / "Summer 2025" / "Trip").iterdir()) == [
        "beach (2).jpg", "beach.jpg"]
    assert "Uploaded so far" not in cora.get("/upload").text  # nothing read yet: the worker hasn't come
    scan(con, cfg)
    ingest(con, cfg)
    page = cora.get("/upload").text
    assert "Uploaded so far" in page and "your uploads folder" in page
    assert page.index("Which kinds?") < page.index("JPG, ") < page.index("Uploaded so far")


def test_the_last_files_of_an_upload_start_a_pass_too(site, cfg, con, library):
    """The worker is asked at most once a minute, but never forgets an ask: the files that land after the pass the
    first one started had looked for new ones are read once the minute is over."""
    app = webapp.create_app(cfg)
    cora = client(cfg, con, site["who"]["Cora"], app)
    assert upload(cora, "one.jpg", jpeg("red")).status_code == 200
    first = settings.get(con, "run_requested")
    started = clock.now()  # the pass it asked for, which reads one.jpg
    time.sleep(1.1)  # times are to the second
    for color in ("blue", "green"):
        assert upload(cora, f"{color}.jpg", jpeg(color)).status_code == 200
    assert settings.get(con, "run_requested") == first  # not over again for every file
    again = app.state.site.asked_worker["again"]
    again.cancel()
    assert 0 < again.interval <= ASK_EVERY
    again.function()  # the minute is over
    assert settings.get(con, "run_requested") > started  # which starts the next pass (worker.run_forever)
    assert app.state.site.asked_worker["again"] is None


def test_no_uploads_while_the_photo_folder_is_away(site, cfg, con, library):
    """An unmounted share is an empty folder: an upload written there would be hidden once it is mounted again."""
    scan(con, cfg)
    for entry in list(library.iterdir()):  # the mount point, with nothing mounted on it
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()
    r = upload(client(cfg, con, site["who"]["Cora"]), "beach.jpg", jpeg())
    assert r.status_code == 400 and "can't be reached" in r.json()["detail"]
    assert not any(library.iterdir())


@pytest.mark.parametrize("path, data, why", [
    ("../../evil.jpg", None, "dot"), (".hidden.jpg", None, "dot"), ("x.svg", b"<svg onload=alert(1)>", "only photos"),
    ("page.html", b"<script>", "only photos"), ("fake.jpg", b"<html><script>alert(1)</script></html>", "isn't a JPG"),
    ("empty.jpg", b"", "is empty"), ("clip.mp4", b"\xff\xd8\xff not a video at all", "isn't a MP4"),
    ("Thumbs/a.jpg", None, "never shown here"), ("Trip-Removed/a.jpg", None, "never shown here"),
])
def test_uploads_that_are_refused(site, cfg, con, path, data, why):
    cora = client(cfg, con, site["who"]["Cora"])
    r = upload(cora, path, jpeg() if data is None else data)
    assert r.status_code == 400 and why in r.json()["detail"]
    assert len(r.json()["detail"]) < 150  # one sentence: which kinds are taken is on the page, for whoever asks
    root = cfg.share_root
    assert not list(root.rglob("evil.jpg")) and not list(root.rglob("*.part"))
    assert not [p for p in root.rglob("*") if p.suffix in (".svg", ".html")]


def test_recordings_can_be_uploaded(site, cfg, con):
    cora = client(cfg, con, site["who"]["Cora"])
    for name, start in [("tape.mp3", b"ID3\x04\x00"), ("memo.mp3", b"\xff\xfb\x90\x64"),
                        ("tape.wav", b"RIFF\x24\x00\x00\x00WAVEfmt "), ("memo.m4a", b"\x00\x00\x00\x20ftypM4A "),
                        ("tape.flac", b"fLaC\x00\x00\x00\x22"), ("tape.ogg", b"OggS\x00\x02"),
                        ("note.amr", b"#!AMR\n"), ("tape.aiff", b"FORM\x00\x00\x10\x00AIFFCOMM")]:
        r = upload(cora, name, start + bytes(400))
        assert r.status_code == 200, (name, r.text)


@pytest.mark.parametrize("name, start", [
    ("tape.wav", b"RIFF\x24\x00\x00\x00AVI "), ("clip.avi", b"RIFF\x24\x00\x00\x00WAVE"), ("tape.mp3", b"#EXTM3U"),
    ("00001.MTS", b"\x00\x00\x00\x00\x47" + bytes(300)),  # one packet's start alone
])
def test_videos_and_recordings_must_look_like_their_kind(site, cfg, con, name, start):
    r = upload(client(cfg, con, site["who"]["Cora"]), name, start + bytes(400))
    assert r.status_code == 400 and "isn't a" in r.json()["detail"]


def test_no_huge_bodies_once_signed_in(site, cfg, con):
    """FastAPI reads a body whole before anything checks it: only the routes that take files may be sent more than
    common.BODY_MOST, and they read theirs in pieces, to limits of their own."""
    from lineagebox.web import common
    cora = client(cfg, con, site["who"]["Cora"])
    huge = b'{"name": "' + b"x" * common.BODY_MOST + b'"}'
    r = cora.post("/api/albums", content=huge, headers={**APP, "Content-Type": "application/json"})
    assert r.status_code == 413 and "too large" in r.json()["detail"]

    def pieces():  # sent with no length said
        yield b'{"name": "'
        yield b'Summer"}'

    r = cora.post("/api/albums", content=pieces(), headers={**APP, "Content-Type": "application/json"})
    assert r.status_code == 413
    assert upload(cora, "big.jpg", jpeg() + bytes(common.BODY_MOST)).status_code == 200  # a file: as before
    assert cora.post("/api/albums", json={"name": "Summer"}, headers=APP).status_code == 200
    assert set(webapp.BODIES) <= set(webapp.ROUTES)  # each is a route's own path


def test_names_are_cleaned_and_stay_inside(site, cfg, con, library):
    cora = client(cfg, con, site["who"]["Cora"])
    folder = cfg.share_root / library.name / "Family uploads" / str(site["people"]["Cora"])
    for path in ("C:\\Users\\me\\a.jpg", "/etc/b.jpg", "x/../../c.jpg", "d\x00e.jpg", "con.jpg", "f<>:|?.jpg"):
        r = upload(cora, path, jpeg())
        if r.status_code == 200:
            saved = cfg.share_root / r.json()["saved"]
            assert folder in saved.parents and saved.is_file()
    assert {p.name for p in folder.rglob("*.jpg")} >= {"a.jpg", "b.jpg", "de.jpg", "_con.jpg", "f.jpg"}


def test_a_long_name_keeps_its_type(site, cfg, con):
    r = upload(client(cfg, con, site["who"]["Cora"]), "é" * 110 + ".jpg", jpeg())  # 224 bytes, as disks count
    assert r.status_code == 200 and r.json()["saved"].endswith("é.jpg")
    assert len(r.json()["saved"].rpartition("/")[2].encode()) == uploads.NAME_BYTES


def test_two_accounts_never_share_a_folder(site, cfg, con, library):
    """An account tied to the wrong person keeps the folder it uploaded into once it is put right."""
    p = site["people"]
    first = fx.account(con, p["Bart"], "first@example.com")
    assert upload(client(cfg, con, first), "a.jpg", jpeg()).status_code == 200
    con.execute("UPDATE account SET person_id = ? WHERE id = ?", (p["Milo"], first["id"]))
    con.commit()
    bart = fx.account(con, p["Bart"], "bart@example.com")
    r = upload(client(cfg, con, bart), "b.jpg", jpeg())
    assert r.json()["saved"] == f"{library.name}/Family uploads/{p['Bart']}-{bart['id']}/b.jpg"


def test_uploads_follow_the_watched_folders(site, cfg, con, library):
    cora = client(cfg, con, site["who"]["Cora"])
    pid = site["people"]["Cora"]
    assert upload(cora, "one.jpg", jpeg()).status_code == 200
    (cfg.share_root / "Newer").mkdir()
    settings.watch(con, cfg, "Newer")
    settings.unwatch(con, cfg, library.name)
    cora = client(cfg, con, site["who"]["Cora"])  # a site that has seen the change
    r = upload(cora, "two.jpg", jpeg())  # her folder is no longer read, so it moves, keeping its name
    assert r.status_code == 200 and r.json()["saved"] == f"Newer/Family uploads/{pid}/two.jpg"
    settings.watch(con, cfg, library.name)
    settings.save(con, cfg, {"uploads_into": "Newer"})
    with pytest.raises(settings.Invalid, match="Members' uploads go into Newer"):
        settings.unwatch(con, cfg, "Newer")
    with pytest.raises(settings.Invalid, match="skipped"):
        settings.save(con, cfg, {"uploads_folder": "Previews"})


def test_a_full_disk_or_a_folder_that_cant_be_written(site, cfg, con, monkeypatch):
    cora = client(cfg, con, site["who"]["Cora"])
    real = shutil.disk_usage

    def usage(path):  # the uploads folder's disk is full; the media root's own disk is not
        u = real(path)
        return u._replace(free=0) if "Family uploads" in str(path) else u

    monkeypatch.setattr(uploads.shutil, "disk_usage", usage)
    r = upload(cora, "a.jpg", jpeg())
    assert r.status_code == 400 and "nearly full" in r.json()["detail"]
    monkeypatch.setattr(uploads.shutil, "disk_usage", real)

    async def refused(*args):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(uploads, "receive", refused)
    r = upload(cora, "a.jpg", jpeg())
    assert r.status_code == 503 and "Tell an admin" in r.json()["detail"]
    assert con.execute("SELECT 1 FROM activity WHERE message LIKE '%cora@example.com%Permission denied%'").fetchone()


def test_a_disk_that_fills_up_during_an_upload_keeps_none_of_it(tmp_path, monkeypatch):
    """The free space is looked at again as a big file arrives, not only before it."""
    async def chunks():
        for _ in range(5):
            yield b"\xff\xd8\xff" + b"x" * 1000
    looked, real = [], shutil.disk_usage

    def usage(folder):
        looked.append(folder)
        return real(folder)._replace(free=2**40 if len(looked) < 3 else 0)

    monkeypatch.setattr(uploads, "ROOM_EVERY", 1000)
    monkeypatch.setattr(uploads.shutil, "disk_usage", usage)
    with pytest.raises(uploads.Problem, match="nearly full"):
        asyncio.run(uploads.receive(chunks(), tmp_path / "long.jpg", 10**6))
    assert len(looked) == 3 and list(tmp_path.iterdir()) == []


def test_too_big_and_half_written(cfg, tmp_path):
    async def chunks():
        for _ in range(4):
            yield b"\xff\xd8\xff" + b"x" * 1000
    target = tmp_path / "big.jpg"
    with pytest.raises(uploads.TooBig):
        asyncio.run(uploads.receive(chunks(), target, 2500))
    assert not target.exists() and not list(tmp_path.glob(".*.part"))  # nothing kept


def test_photos_of_one_name_sent_at_once_are_all_kept(tmp_path):
    """An iPhone's files are often all called image.jpg, and the Upload page sends three at a time: each has a .part of
    its own, one that fails deletes only its own, and each is told the name it was kept under."""
    target = tmp_path / "Cora" / "image.jpg"
    photos = [jpeg(c) for c in ("red", "blue", "green")]

    async def go():
        begun, go_on = [asyncio.Event() for _ in range(4)], asyncio.Event()

        async def body(n, data):
            yield data[:400]
            begun[n].set()
            await go_on.wait()
            yield data[400:]

        async def cut_off():
            yield photos[0][:400]
            begun[3].set()
            raise ConnectionError("the phone went to sleep")
        sent = [asyncio.create_task(uploads.receive(body(n, p), target, 10**6)) for n, p in enumerate(photos)]
        await asyncio.gather(*(b.wait() for b in begun[:3]))
        with pytest.raises(ConnectionError):
            await uploads.receive(cut_off(), target, 10**6)
        go_on.set()
        return await asyncio.gather(*sent)
    kept = asyncio.run(asyncio.wait_for(go(), 30))
    assert [p.read_bytes() for p in kept] == photos
    assert sorted(p.name for p in target.parent.iterdir()) == ["image (2).jpg", "image (3).jpg", "image.jpg"]


def test_two_uploads_of_one_name_are_answered_with_their_own(site, cfg, con, library, monkeypatch):
    """Both picked their name before either was there."""
    cora = client(cfg, con, site["who"]["Cora"])
    monkeypatch.setattr(uploads, "free_name", lambda target: target)
    folder = f"{library.name}/Family uploads/{site['people']['Cora']}"
    assert upload(cora, "image.jpg", jpeg()).json() == {"saved": f"{folder}/image.jpg"}
    assert upload(cora, "image.jpg", jpeg("blue")).json() == {"saved": f"{folder}/image (2).jpg"}
    assert upload(cora, "image.jpg", jpeg("blue")).json() == {"saved": f"{folder}/image (2).jpg", "already": True}
    assert (cfg.share_root / folder / "image (2).jpg").read_bytes() == jpeg("blue")
    monkeypatch.setattr(uploads, "free_name", lambda target: target.with_name("image (2).jpg"))
    assert upload(cora, "image.jpg", jpeg("green")).json() == {"saved": f"{folder}/image (3).jpg"}
    assert upload(cora, "image.jpg", jpeg()).json() == {"saved": f"{folder}/image.jpg", "already": True}


def test_a_folder_made_by_another_upload_just_then_is_no_reason_to_refuse(tmp_path, monkeypatch):
    """Windows writes a path another way (\\\\?\\C:\\...) when its folder is made while it is looked up."""
    real, calls = Path.resolve, []

    def resolve(self, strict=False):
        calls.append(self)
        return Path("/elsewhere", *self.parts[1:]) if len(calls) == 2 else real(self, strict)
    monkeypatch.setattr(Path, "resolve", resolve)
    target, rel = uploads.destination(tmp_path, "Family uploads/9", "Summer", "image.jpg", {".jpg"})
    assert target == real(tmp_path) / "Family uploads" / "9" / "Summer" / "image.jpg"
    assert rel == "Family uploads/9/Summer/image.jpg"


def test_an_upload_is_whole_from_the_moment_it_has_its_name(site, cfg, con, library, monkeypatch):
    """The worker may be reading the folder just then. On a disk without second names (exFAT) its name is taken by an
    empty file first."""
    over, replace = [], os.replace
    monkeypatch.setattr(uploads.os, "replace", lambda src, dst: (over.append(dst), replace(src, dst)))
    cora = client(cfg, con, site["who"]["Cora"])
    folder = cfg.share_root / library.name / "Family uploads" / str(site["people"]["Cora"])
    assert upload(cora, "image.jpg", jpeg()).status_code == 200 and not over

    def refused(*args):
        raise PermissionError(1, "Operation not permitted")
    monkeypatch.setattr(uploads.os, "link", refused)
    assert upload(cora, "image.jpg", jpeg("blue")).status_code == 200
    assert [p.read_bytes() for p in sorted(folder.iterdir())] == [jpeg("blue"), jpeg()]


def test_an_upload_is_on_the_disk_before_it_is_said_to_be(site, cfg, con, monkeypatch):
    """Whoever sent it may delete theirs from the phone then."""
    synced, folders, real = [], [], os.fsync
    monkeypatch.setattr(uploads.os, "fsync", lambda fd: (synced.append(os.fstat(fd).st_size), real(fd)))
    monkeypatch.setattr(tools, "sync_folder", lambda folder: folders.append(folder.name))
    assert upload(client(cfg, con, site["who"]["Cora"]), "Trip/a.jpg", jpeg()).status_code == 200
    assert synced == [len(jpeg())] and {"Trip", str(site["people"]["Cora"])} <= set(folders)


def test_what_a_restart_left_half_sent_is_deleted_a_day_later(site, cfg, con, library):
    cora = client(cfg, con, site["who"]["Cora"])
    upload(cora, "a.jpg", jpeg())
    folder = library / "Family uploads" / str(site["people"]["Cora"])
    left, now, other = (folder / f".{name}.part" for name in ("video.mp4.1a2b", "b.jpg.3c4d", "lineagebox-original-c.jpg"))
    for part in (left, now, other):
        part.write_bytes(b"half")
    long_ago = time.time() - uploads.LEFT_OVER - 60
    os.utime(left, (long_ago, long_ago))
    os.utime(other, (long_ago, long_ago))  # not an upload's: a photo being written into (writeback.py)
    assert uploads.clear_leftovers(con, cfg.share_root, f"{library.name}/Family uploads") == 1
    assert not left.exists() and now.exists() and other.exists() and (folder / "a.jpg").exists()


def test_part_files_are_never_scanned(site, cfg, con, library):
    part = library / "Family uploads" / "9" / ".half.jpg.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(jpeg()[:100])
    scan(con, cfg)
    assert not con.execute("SELECT 1 FROM file WHERE path LIKE '%half%'").fetchone()


def test_who_sees_an_upload(site, cfg, con, library):
    cora, tina = client(cfg, con, site["who"]["Cora"]), client(cfg, con, site["who"]["Tina"])
    upload(cora, "garden.jpg", jpeg("green"))
    scan(con, cfg)
    ingest(con, cfg)
    image = con.execute("SELECT image_id FROM file WHERE path LIKE '%garden.jpg'").fetchone()[0]
    assert cora.get(f"/image/{image}").status_code == 200  # hers, with nobody in it
    assert "You uploaded it" in cora.get(f"/image/{image}").text and "Remove photo" in cora.get(f"/image/{image}").text
    assert tina.get(f"/image/{image}").status_code == 404
    # someone Tina sees is in it: then she does too
    con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding, person_id, assigned_by)
                   VALUES (?, 0.1, 0.1, 0.5, 0.5, 0.9, 25, ?, ?, 'user')""",
                (image, fx.unit(5).tobytes(), site["people"]["Gus"]))
    con.commit()
    tina = client(cfg, con, site["who"]["Tina"])
    assert tina.get(f"/image/{image}").status_code == 200
    assert "Remove photo" not in tina.get(f"/image/{image}").text  # not hers to remove
    # recorded as hers, so it stays hers when an admin moves the file into the library
    assert accounts.claim_uploads(con) == 1
    src = next(cfg.share_root.rglob("garden.jpg"))
    src.rename(library / "Family" / "garden.jpg")
    scan(con, cfg)
    ingest(con, cfg)
    assert image in access.compute(con, accounts.get(con, site["who"]["Cora"]["id"])).images
    # she can remove only what she uploaded: the copy now in the library is the admins'
    assert cora.post(f"/api/images/{image}/remove", headers=APP).status_code == 404


def test_removing_her_own_upload(site, cfg, con):
    cora = client(cfg, con, site["who"]["Cora"])
    upload(cora, "oops.jpg", jpeg("purple"))
    scan(con, cfg)
    ingest(con, cfg)
    image = con.execute("SELECT image_id FROM file WHERE path LIKE '%oops.jpg'").fetchone()[0]
    r = cora.post(f"/api/images/{image}/remove", headers=APP)
    assert r.status_code == 200 and r.json()["moved"] == 1  # her only copy too: it is hers
    assert r.json()["message"] == "Moved 1 photo to Removed. An admin can put it back."
    assert not (cfg.share_root / r.json().get("path", "lib/Family uploads/9/oops.jpg")).exists()
    assert list(cfg.share_root.glob("lib-Removed/Family uploads/*/oops.jpg"))  # in the Removed folder, to put back


def test_uploading_needs_an_account(cfg, con, library):
    c = TestClient(webapp.create_app(cfg), client=LAN)
    r = c.post("/api/upload", params={"path": "a.jpg"}, content=jpeg(), headers=APP)
    assert r.status_code == 400 and "family accounts" in r.json()["detail"]


def test_downloads_hold_only_what_they_see(site, cfg, con):
    cora = client(cfg, con, site["who"]["Cora"])
    ph = site["photos"]
    ids = [ph["cora_bart.jpg"], ph["rex.jpg"], ph["zed.jpg"], ph["hank.jpg"]]
    r = cora.post("/download", data={"image": [str(i) for i in ids]})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = z.namelist()
    assert sorted(n for n in names if not n.endswith(".xmp")) == ["cora_bart.jpg", "rex.jpg"]
    assert "cora_bart.jpg.xmp" in names  # its names, beside it (sidecars.py), only those she sees
    assert fx.SECRET not in "".join(z.read(n).decode("utf-8") for n in names if n.endswith(".xmp"))
    only_hidden = cora.post("/download", data={"image": [str(ph["zed.jpg"])]})
    assert only_hidden.status_code == 404
    tour = tours.save_tour(con, None, None, tours.clean({"title": "All"}), "All", site["who"]["Cora"]["id"])
    r = cora.get(f"/download/tour/{tour}")
    got = sorted(n for n in zipfile.ZipFile(io.BytesIO(r.content)).namelist() if not n.endswith(".xmp"))
    assert got == sorted(n for n, i in ph.items() if i in access.compute(con, site["who"]["Cora"]).images)


def test_admins_hide_photos_and_folders(site, cfg, con):
    app = webapp.create_app(cfg)
    admin, cora = client(cfg, con, site["who"]["Sam"], app), client(cfg, con, site["who"]["Cora"], app)
    ph = site["photos"]
    photo = ph["cora_bart.jpg"]
    assert "Hide from family members" in admin.get(f"/image/{photo}").text
    assert admin.post(f"/api/images/{photo}/hidden", json={"hidden": True}, headers=APP).status_code == 200
    assert cora.get(f"/image/{photo}").status_code == 404
    admin.post(f"/api/images/{photo}/hidden", json={"hidden": False}, headers=APP)
    assert cora.get(f"/image/{photo}").status_code == 200
    folder = con.execute("SELECT folder_id FROM file WHERE image_id = ?", (ph["rex.jpg"],)).fetchone()[0]
    parent = con.execute("SELECT parent_id FROM folder WHERE id = ?", (folder,)).fetchone()[0]  # lib/Family
    hid = admin.post(f"/api/folders/{parent}/hidden", json={"hidden": True}, headers=APP).json()
    assert "Hidden from family members" in admin.get(f"/folder/{parent}").text
    assert cora.get(f"/image/{ph['rex.jpg']}").status_code == 404  # in a folder below it
    recent = admin.get("/cleanup/changes").text  # each is there, to look back at and undo
    assert "hid a photo from family members" in recent and "showed a photo to family members again" in recent
    assert admin.post(f"/api/changes/{hid['undo']}/undo", headers=APP).status_code == 200
    assert cora.get(f"/image/{ph['rex.jpg']}").status_code == 200
    assert cora.post(f"/api/images/{photo}/hidden", json={"hidden": False}, headers=APP).status_code == 404
