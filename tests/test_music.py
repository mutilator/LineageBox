"""Music behind slideshows (music.py, routes/music.py): LineageBox's own tracks, the family's own added and kept to
whoever added them (an admin's for everyone, if they say), the tracks a slideshow page lists for its player, and the
music under a slideshow saved as a video (slideshow.py)."""
import dataclasses
import io
import json
import re
import wave

import pytest
from fastapi.testclient import TestClient

from lineagebox import music, settings, slideshow, tours, video
from lineagebox.catalog import VISIBLE
from lineagebox.web import app as webapp
from tests import family_fixture as fx
from tests.conftest import LAN

APP = {"X-Requested-With": "lineagebox"}


def _wav(seconds: float = 1.0) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(bytes(2 * int(8000 * seconds)))
    return out.getvalue()


def _add(c, name: str, body: bytes):
    return c.post("/api/music?" + f"name={name}", headers={**APP, "Content-Type": "application/octet-stream"},
                  content=body)


def test_lineageboxs_own_music(cfg, con):
    """The tracks in the web app's static/audio/slideshow, named after their files, served as the stylesheet is."""
    built = music.built_in()
    assert [t["name"] for t in built] == ["Slideshow 1", "Slideshow 2", "Slideshow 3", "Slideshow 4"]
    c = TestClient(webapp.create_app(cfg), client=LAN)
    assert built[0]["url"] == "/static/audio/slideshow/slideshow1.mp3"
    r = c.get(built[0]["url"])
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and len(r.content) > 100_000
    page = c.get("/music").text
    assert "Slideshow 4" in page and "Don&#39;t play them" in page


def test_the_familys_own_music(cfg, con):
    """Added without accounts, a track is the house's: it plays behind every slideshow, after LineageBox's own, which
    can be left out. It is kept once, and only sound is taken."""
    c = TestClient(webapp.create_app(cfg), client=LAN)
    r = _add(c, "Grandpa's fiddle.wav", _wav())
    assert r.status_code == 200, r.text
    assert "Added Grandpa's fiddle" in r.json()["message"]
    assert _add(c, "again.wav", _wav()).json()["message"].endswith("is there already.")
    assert _add(c, "notes.txt", b"hello").status_code == 400
    assert _add(c, "fake.mp3", b"this is no sound at all, only words" * 10).status_code == 400
    heard = music.heard(con, None)
    assert [t["name"] for t in heard][-1] == "Grandpa's fiddle" and len(heard) == 5
    mine = heard[-1]
    assert c.get(mine["url"]).status_code == 200
    assert c.post(f"/api/music/{mine['id']}", headers=APP, json={"name": "The fiddle"}).status_code == 200
    assert c.post("/api/music/built-in", headers=APP, json={"on": False}).status_code == 200
    assert [t["name"] for t in music.heard(con, None)] == ["The fiddle"]
    # a slideshow's page lists them for its player
    tour = tours.save_tour(con, None, None, tours.clean({"title": "All"}), "All")
    con.commit()
    page = c.get(f"/tour/{tour}").text
    listed = json.loads(re.search(r'<script type="application/json" id="slideshow-music">(.*?)</script>', page)[1])
    assert listed == [{"name": "The fiddle", "url": mine["url"]}]
    assert c.post(f"/api/music/{mine['id']}/remove", headers=APP).status_code == 200
    assert music.heard(con, None) == [] and not list(music.folder(cfg).glob("*.wav"))


def test_a_members_music_is_hers(cfg, con):
    """A member's track plays behind her own slideshows only; an admin sees it, to take away, and has their own play
    behind everyone's."""
    p = {n: con.execute("INSERT INTO person(name) VALUES (?)", (n,)).lastrowid for n in ("Sam Miller", "Cora Baker",
                                                                                         "Tina Baker")}
    con.commit()
    who = {"Sam": fx.account(con, p["Sam Miller"], "sam@example.com", "admin"),
           "Cora": fx.account(con, p["Cora Baker"], "cora@example.com"),
           "Tina": fx.account(con, p["Tina Baker"], "tina@example.com")}
    settings.save(con, cfg, {"accounts_enabled": True})
    app = webapp.create_app(cfg)
    clients = {}
    for name, account in who.items():
        from lineagebox import accounts
        clients[name] = TestClient(app, client=LAN)
        clients[name].cookies.set(accounts.COOKIE, accounts.new_session(con, account["id"], 30))
    assert _add(clients["Cora"], "Cora's song.wav", _wav()).status_code == 200
    cora = music.heard(con, who["Cora"]["id"])[-1]
    assert cora["own"] and not cora["everyone"]
    assert clients["Tina"].get(cora["url"]).status_code == 404
    assert "Cora&#39;s song" not in clients["Tina"].get("/music").text
    assert clients["Tina"].post(f"/api/music/{cora['id']}/remove", headers=APP).status_code == 404
    assert clients["Cora"].post(f"/api/music/{cora['id']}", headers=APP, json={"everyone": True}).status_code == 403
    assert "Cora&#39;s song" in clients["Sam"].get("/music").text  # everyone else's, to take away
    assert clients["Sam"].get(cora["url"]).status_code == 200
    assert _add(clients["Sam"], "Family waltz.wav", _wav(2)).status_code == 200
    sams = music.heard(con, who["Sam"]["id"])[-1]
    assert clients["Sam"].post(f"/api/music/{sams['id']}", headers=APP, json={"everyone": True}).status_code == 200
    assert clients["Tina"].get(sams["url"]).status_code == 200
    assert "Family waltz" in [t["name"] for t in music.heard(con, who["Tina"]["id"])]


def test_the_demo_takes_no_music(cfg, con):
    c = TestClient(webapp.create_app(dataclasses.replace(cfg, demo_enabled=True)), client=LAN)
    assert _add(c, "x.wav", _wav()).status_code in (401, 403)


@pytest.fixture
def two_photos(con, cfg, library):
    if not video.available():
        pytest.skip("needs ffmpeg and ffprobe")
    from lineagebox.ingest import ingest
    from lineagebox.scan import scan
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    return con.execute(f"SELECT id, sha256 FROM image i WHERE {VISIBLE} AND i.media = 'photo' ORDER BY id LIMIT 2"
                       ).fetchall()


def test_a_saved_video_has_the_music_under_it(cfg, con, two_photos):
    """The tracks one after another under the pictures, as long as they are; none when asked for without."""
    tour = tours.save_tour(con, None, None, tours.clean({"title": "All", "seconds": 1}), "All")
    slides = [{"title": "The Millers", "span": "2012", "about": "", "count": "2 photos"}]
    slides += [{"id": r["id"], "sha": r["sha256"], "video": False, "caption": "", "when": "", "people": ""}
               for r in two_photos]
    with_music = slideshow.ask(con, None, "tour", tour, "With music", slides, 1, music=["b:slideshow2.mp3"])
    assert slideshow.make_waiting(con, cfg) == 1
    made = con.execute("SELECT * FROM slideshow_video WHERE id = ?", (with_music,)).fetchone()
    assert made["state"] == "done", made["message"]
    p = video.probe(slideshow.folder(cfg) / made["file"])
    long = slideshow.TITLE_SECONDS + 2 + 2 * slideshow.FADE
    assert p.audio_codec == "aac" and abs(p.duration - long) < 0.6
    without = slideshow.ask(con, None, "tour", tour, "Without", slides, 1)
    slideshow.make_waiting(con, cfg)
    made = con.execute("SELECT * FROM slideshow_video WHERE id = ?", (without,)).fetchone()
    assert video.probe(slideshow.folder(cfg) / made["file"]).audio_codec is None


def test_the_music_is_quieter_under_a_video():
    """Its loudness eases down to UNDER_CLIPS over each video, and back up after."""
    said = slideshow._ducked([(5.0, 8.0)])
    assert said.startswith(f"{slideshow.MUSIC_VOLUME}-") and "clip((t-4.500)/0.5,0,1)" in said
    assert slideshow._ducked([]) == f"{slideshow.MUSIC_VOLUME}"


def test_save_as_a_video_asks_with_music_or_without(cfg, con, library):
    """The page's form says with music or not; Make it again keeps what was chosen before."""
    from lineagebox.ingest import ingest
    from lineagebox.scan import scan
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    tour = tours.save_tour(con, None, None, tours.clean({"title": "All", "seconds": 1}), "All")
    con.commit()
    c = TestClient(webapp.create_app(cfg), client=LAN)
    page = c.get(f"/tour/{tour}").text
    assert 'name="music" value="true" checked' in page and 'href="/music"' in page  # beside Play: its music
    assert c.post(f"/api/tours/{tour}/video", headers=APP, json={"asked": True, "music": False}).status_code == 200
    last = lambda: con.execute("SELECT music FROM slideshow_video ORDER BY id DESC").fetchone()[0]  # noqa: E731
    assert last() is None
    assert c.post(f"/api/tours/{tour}/video", headers=APP).status_code == 200  # Make it again: still without
    assert last() is None
    assert c.post(f"/api/tours/{tour}/video", headers=APP, json={"asked": True, "music": True}).status_code == 200
    assert sorted(json.loads(last())) == [t["key"] for t in music.built_in()]
