"""Music behind slideshows: LineageBox's own tracks and the family's own, played in a random order behind tours,
albums, favorites and Through the years (app.js slideshowMusic), and looped under a slideshow saved as a video
(slideshow.py).

LineageBox's tracks are the files in the web app's static/audio/slideshow (served as /static/audio/slideshow/...,
as the stylesheet is: the commit checks keep sound in the pages' static folders).
The family's own are uploaded on the Slideshow music page and kept in the data folder's music/, named by their
SHA-256, a row each in `music`: whoever added one hears it in their own slideshows; an admin's may be for everyone's,
and one added without family accounts is the house's, so everyone's. Each account chooses whether LineageBox's own
tracks play too (`music_choice`); muting is the browser's own (the player's button, kept in localStorage)."""
import hashlib
import os
import random
import re
import sqlite3
import time
from pathlib import Path

from lineagebox import clock, errors, tools, video
from lineagebox.config import Config

BUILT_IN = Path(__file__).resolve().parent / "web" / "static" / "audio" / "slideshow"
FOLDER = "music"  # in the data folder
KINDS = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg", ".oga": "audio/ogg",
         ".opus": "audio/ogg", ".wav": "audio/wav", ".flac": "audio/flac"}  # what browsers play
MOST_MB = 60       # one track
MOST_TRACKS = 40   # one person's own


class Problem(errors.Problem):
    """A track that can't be added or changed."""


def folder(cfg: Config) -> Path:
    return cfg.data_dir / FOLDER


def built_in() -> list[dict]:
    """LineageBox's own tracks, by file name: "slideshow2.mp3" is "Slideshow 2"."""
    if not BUILT_IN.is_dir():
        return []
    out = []
    for p in sorted(BUILT_IN.iterdir(), key=lambda p: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", p.name)]):
        if p.suffix.lower() in KINDS and p.is_file():
            words = re.sub(r"(?<=[a-z])(?=\d)", " ", p.stem).replace("_", " ").replace("-", " ")
            out.append({"key": f"b:{p.name}", "name": words[:1].upper() + words[1:], "url": f"/static/audio/slideshow/{p.name}",
                        "path": p, "own": False, "built_in": True})
    return out


def built_in_on(con: sqlite3.Connection, account_id: int | None) -> bool:
    row = con.execute("SELECT built_in FROM music_choice WHERE coalesce(account_id, 0) = ?",
                      (account_id or 0,)).fetchone()
    return row is None or bool(row[0])


def set_built_in(con: sqlite3.Connection, account_id: int | None, on: bool) -> None:
    con.execute("DELETE FROM music_choice WHERE coalesce(account_id, 0) = ?", (account_id or 0,))
    con.execute("INSERT INTO music_choice(account_id, built_in) VALUES (?, ?)", (account_id, int(on)))
    con.commit()


def _row(r: sqlite3.Row, account_id: int | None) -> dict:
    return {"key": f"u:{r['id']}", "id": r["id"], "name": r["name"], "url": f"/music/{r['id']}",
            "own": r["account_id"] == account_id, "everyone": bool(r["everyone"]) or r["account_id"] is None,
            "seconds": r["seconds"], "account_id": r["account_id"], "built_in": False}


def heard(con: sqlite3.Connection, account_id: int | None) -> list[dict]:
    """The tracks that play behind this account's slideshows (None: the house's, without accounts): LineageBox's
    own unless they turned them off, their own, and those for everyone."""
    out = built_in() if built_in_on(con, account_id) else []
    rows = con.execute("""SELECT * FROM music WHERE account_id IS ? OR everyone OR account_id IS NULL
                          ORDER BY id""", (account_id,))
    return out + [_row(r, account_id) for r in rows]


def others(con: sqlite3.Connection, account_id: int | None) -> list[dict]:
    """Everyone else's own tracks, not for everyone: an admin's page lists them, to take away."""
    rows = con.execute("""SELECT m.*, a.email FROM music m LEFT JOIN account a ON a.id = m.account_id
                          WHERE m.account_id IS NOT ? AND m.account_id IS NOT NULL AND NOT m.everyone
                          ORDER BY m.id""", (account_id,))
    return [_row(r, account_id) | {"email": r["email"]} for r in rows]


def track(con: sqlite3.Connection, track_id: int) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM music WHERE id = ?", (track_id,)).fetchone()


def may_hear(row: sqlite3.Row | None, account_id: int | None, admin: bool) -> bool:
    return row is not None and (admin or row["account_id"] == account_id or row["everyone"]
                                or row["account_id"] is None)


def path_of(cfg: Config, row) -> Path:
    return folder(cfg) / row["file"]


def add(con: sqlite3.Connection, cfg: Config, account_id: int | None, name: str, part: Path) -> dict:
    """A track uploaded (the file received at part, which is moved or deleted): kept once per person, by its
    SHA-256; checked to be sound ffmpeg can read, when there is ffmpeg. Raises Problem."""
    suffix = Path(name).suffix.lower()
    try:
        if suffix not in KINDS:
            raise Problem(f"{name}: only {', '.join(sorted(KINDS))} files play in browsers.")
        if con.execute("SELECT count(*) FROM music WHERE account_id IS ?", (account_id,)).fetchone()[0] >= MOST_TRACKS:
            raise Problem(f"That's {MOST_TRACKS} tracks of your own already: take some away first.")
        seconds = None
        if video.available():
            try:
                p = video.probe(part)
            except tools.Error:
                p = None
            if p is None or p.audio_codec is None or not p.duration:
                raise Problem(f"{name} isn't sound that can be played.")
            seconds = round(p.duration, 1)
        h = hashlib.sha256()
        with open(part, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        sha = h.hexdigest()
        same = con.execute("SELECT * FROM music WHERE sha256 = ? AND account_id IS ?", (sha, account_id)).fetchone()
        if same is not None:
            return _row(same, account_id) | {"already": True}
        file = sha + suffix
        target = folder(cfg) / file
        if target.exists():
            part.unlink()
            os.utime(target)  # in use again: not one sweep may take for left over
        else:
            os.replace(part, target)
        title = " ".join(Path(name).stem.replace("_", " ").split())[:100] or "Music"
        track_id = con.execute("""INSERT INTO music(account_id, everyone, name, file, sha256, bytes, seconds, added_at)
                                  VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                               (account_id, int(account_id is None), title, file, sha, target.stat().st_size, seconds,
                                clock.now())).lastrowid
        con.commit()
        return _row(track(con, track_id), account_id) | {"already": False}
    finally:
        part.unlink(missing_ok=True)


def change(con: sqlite3.Connection, track_id: int, name: str | None = None, everyone: bool | None = None) -> None:
    if name is not None:
        name = " ".join(name.split())[:100]
        if not name:
            raise Problem("Give it a name.")
        con.execute("UPDATE music SET name = ? WHERE id = ?", (name, track_id))
    if everyone is not None:
        con.execute("UPDATE music SET everyone = ? WHERE id = ?", (int(everyone), track_id))
    con.commit()


def remove(con: sqlite3.Connection, cfg: Config, track_id: int) -> None:
    """Take a track away, and its file once no one else's track is the same file."""
    row = track(con, track_id)
    if row is None:
        return
    con.execute("DELETE FROM music WHERE id = ?", (track_id,))
    con.commit()
    if not con.execute("SELECT 1 FROM music WHERE file = ?", (row["file"],)).fetchone():
        path_of(cfg, row).unlink(missing_ok=True)


def files_of_account(con: sqlite3.Connection, account_id: int) -> set[str]:
    return {r[0] for r in con.execute("SELECT file FROM music WHERE account_id = ?", (account_id,))}


def sweep(con: sqlite3.Connection, cfg: Config, files: set[str] = frozenset()) -> int:
    """Delete the files no track names any more: these (an account's that was removed), and any left from before or by
    an upload cut off. One less than a day old may be a track being added right now, so it is left unless it is one
    of these. Returns how many went."""
    if not folder(cfg).is_dir():
        return 0
    named = {r[0] for r in con.execute("SELECT file FROM music")}
    gone = 0
    for path in folder(cfg).iterdir():
        if path.name not in named and path.is_file() \
                and (path.name in files or path.stat().st_mtime < time.time() - 24 * 3600):
            path.unlink(missing_ok=True)
            gone += 1
    return gone


def shuffled(tracks: list[dict], rng: random.Random | None = None) -> list[dict]:
    """The tracks in a random order (each once)."""
    out = list(tracks)
    (rng or random).shuffle(out)
    return out


def files_of(con: sqlite3.Connection, cfg: Config, keys: list[str]) -> list[Path]:
    """The files of tracks by their keys ("b:slideshow1.mp3", "u:12"), those still there, in the order given."""
    built = {t["key"]: t["path"] for t in built_in()}
    out = []
    for key in keys:
        if key in built:
            out.append(built[key])
        elif key.startswith("u:") and key[2:].isdecimal() and (row := track(con, int(key[2:]))) is not None:
            if path_of(cfg, row).is_file():
                out.append(path_of(cfg, row))
    return out
