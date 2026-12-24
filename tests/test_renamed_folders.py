"""Folders renamed or moved on the share, which keep what people set for them (renamed_folders.py)."""
import shutil

import pytest

from lineagebox import access, folders, renamed_folders, settings
from lineagebox.ingest import ingest
from lineagebox.scan import scan
from tests.conftest import rel, write_jpeg

COLORS = ("green", "pink", "navy", "orange", "purple", "brown")


def a_pass(con, cfg):
    scan(con, cfg)
    return ingest(con, cfg, show_progress=False)


def photos(folder, *names):
    for name, color in names:
        write_jpeg(folder / name, color=color)


def folder(con, *parts):
    return con.execute("SELECT * FROM folder WHERE path = ?", (rel(*parts),)).fetchone()


def image(con, *parts) -> int:
    return con.execute("SELECT image_id FROM file WHERE path = ? AND NOT missing", (rel(*parts),)).fetchone()[0]


def hidden(con) -> set[int]:
    sql, args = access.hidden(con)
    return {r[0] for r in con.execute(sql, args)}


@pytest.fixture
def papers(con, cfg, library):
    """A folder of papers, hidden from members, its meaning put right by hand, placed on the map and shared."""
    photos(library / "Medical", *((f"{c}.jpg", c) for c in COLORS[:3]))
    photos(library / "Medical" / "1988", ("bill.jpg", COLORS[3]))
    a_pass(con, cfg)
    at = folder(con, "Medical")["id"]
    folders.set_meaning(con, at, "Lake Tahoe", "Hospital stay", "", "1988")
    con.execute("UPDATE folder SET hidden = 1 WHERE id = ?", (at,))
    con.execute("INSERT INTO account(id, email, created_at) VALUES (7, 'rose@example.com', '2026-01-01')")
    con.execute("INSERT INTO share(account_id, folder_id, created_at) VALUES (7, ?, '2026-01-01')", (at,))
    con.execute("INSERT INTO folder_place(folder_id, lat, lon, at) VALUES (?, 39.1, -120.0, '2026-01-01')", (at,))
    con.commit()
    return library / "Medical"


def was_set(con, *parts) -> bool:
    d = folder(con, *parts)
    shared = con.execute("SELECT count(*) FROM share WHERE folder_id = ?", (d["id"],)).fetchone()[0]
    placed = con.execute("SELECT count(*) FROM folder_place WHERE folder_id = ?", (d["id"],)).fetchone()[0]
    is_set = (d["place"], d["event"], d["year"], d["source"], d["hidden"], shared, placed)
    assert is_set in (("Lake Tahoe", "Hospital stay", 1988, "user", 1, 1, 1), (None, None, None, "auto", 0, 0, 0))
    return d["source"] == "user"


def test_a_renamed_folder_keeps_what_people_set_for_it(con, cfg, papers, library):
    had = {image(con, "Medical", f"{c}.jpg") for c in COLORS[:3]}
    papers.rename(library / "Medical papers")
    assert a_pass(con, cfg).renamed == 1
    assert was_set(con, "Medical papers") and not was_set(con, "Medical")
    assert {image(con, "Medical papers", f"{c}.jpg") for c in COLORS[:3]} == had
    photos(library / "Medical papers", ("new.jpg", COLORS[4]))  # added from then on: as hidden as the others
    a_pass(con, cfg)
    assert hidden(con) == had | {image(con, "Medical papers", "new.jpg"), image(con, "Medical papers", "1988", "bill.jpg")}
    con.execute("UPDATE folder SET hidden = 0 WHERE id = ?", (folder(con, "Medical papers")["id"],))
    con.commit()
    a_pass(con, cfg)
    assert hidden(con) == set()  # shown again under its new name: no old one still hides them
    assert settings.get(con, renamed_folders.KEY) is None


def test_a_folder_below_a_renamed_one_keeps_its_own(con, cfg, papers, library):
    (library / "Grandma").mkdir()
    papers.rename(library / "Grandma" / "Medical")
    a_pass(con, cfg)
    assert was_set(con, "Grandma", "Medical")
    con.execute("UPDATE folder SET hidden = 1 WHERE path = ?", (rel("Grandma"),))
    con.commit()
    (library / "Grandma").rename(library / "Grandma Baker")
    assert a_pass(con, cfg).renamed == 2
    assert was_set(con, "Grandma Baker", "Medical") and folder(con, "Grandma Baker")["hidden"]


def test_a_folder_copied_to_another_disk_and_then_deleted_is_a_moved_one(con, cfg, papers, library):
    shutil.copytree(papers, library / "Papers" / "Medical")
    a_pass(con, cfg)
    assert was_set(con, "Medical") and not was_set(con, "Papers", "Medical")
    shutil.rmtree(papers)
    assert a_pass(con, cfg).renamed == 1
    assert was_set(con, "Papers", "Medical") and not was_set(con, "Medical")


def test_a_folder_renamed_back_is_what_it_was_made_since(con, cfg, papers, library):
    papers.rename(library / "Medical papers")
    a_pass(con, cfg)
    con.execute("DELETE FROM share")  # no longer shared: its old name doesn't share it again
    con.execute("UPDATE folder SET event = 'Checkup' WHERE path = ?", (rel("Medical papers"),))
    con.commit()
    (library / "Medical papers").rename(papers)
    a_pass(con, cfg)
    assert (folder(con, "Medical")["event"], folder(con, "Medical")["hidden"]) == ("Checkup", 1)
    assert con.execute("SELECT count(*) FROM share").fetchone()[0] == 0


def test_photos_put_into_a_folder_that_was_there_leave_it_as_it_is(con, cfg, papers, library):
    photos(library / "2012", ("picnic.jpg", COLORS[5]))
    a_pass(con, cfg)
    con.execute("UPDATE file SET last_seen = '2026-01-01T00:00:00'")
    con.commit()
    had = hidden(con)
    for f in list(papers.glob("*.jpg")):
        f.rename(library / "2012" / f.name)
    shutil.rmtree(papers / "1988")
    assert a_pass(con, cfg).renamed == 0
    assert not was_set(con, "2012") and was_set(con, "Medical")
    assert hidden(con) == had and image(con, "2012", "picnic.jpg") not in had  # hidden photos stay hidden, only they


def test_a_photo_taken_out_before_stays_hidden_when_the_folder_is_renamed(con, cfg, papers, library):
    out = image(con, "Medical", "green.jpg")
    (papers / "green.jpg").rename(library / "Owen" / "green.jpg")
    a_pass(con, cfg)
    papers.rename(library / "Medical papers")
    a_pass(con, cfg)
    assert was_set(con, "Medical papers") and out in hidden(con)


def test_a_folder_moved_out_of_a_hidden_one_doesnt_show_its_photos(con, cfg, papers, library):
    photos(library / "Private" / "Zoo", ("lion.jpg", COLORS[4]), ("bear.jpg", COLORS[5]))
    photos(library / "Private", ("letter.jpg", "teal"))
    a_pass(con, cfg)
    folders.set_meaning(con, folder(con, "Private", "Zoo")["id"], "", "Zoo visit", "", "")
    con.execute("UPDATE folder SET hidden = 1 WHERE path = ?", (rel("Private"),))
    con.commit()
    had = hidden(con)
    (library / "Private" / "Zoo").rename(library / "Zoo")
    a_pass(con, cfg)
    assert folder(con, "Zoo")["event"] == "Zoo visit" and hidden(con) == had


def test_a_reorganized_folder_renamed_keeps_what_its_photos_first_folder_says(con, cfg, papers, library):
    # as reorganize.py leaves them: in a year's folder, with the one they were in before still known
    (library / "1988").mkdir()
    for f in papers.glob("*.jpg"):
        f.rename(library / "1988" / f.name)
    year = con.execute("INSERT INTO folder(path, parent_id, name) SELECT ?, parent_id, '1988' FROM folder WHERE path = ?",
                       (rel("1988"), rel("Medical"))).lastrowid
    con.execute("""UPDATE file SET path = replace(path, 'Medical', '1988'), folder_id = ?, from_folder_id = folder_id
                   WHERE folder_id = ?""", (year, folder(con, "Medical")["id"]))
    con.commit()
    (library / "1988").rename(library / "The year 1988")
    a_pass(con, cfg)
    first = {r[0] for r in con.execute("SELECT from_folder_id FROM file WHERE folder_id = ? AND NOT missing",
                                       (folder(con, "The year 1988")["id"],))}
    assert first == {folder(con, "Medical")["id"]} and was_set(con, "Medical")
