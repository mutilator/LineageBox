"""The backs of prints scanned front and back (photo_backs.py, Cleanup → Backs of prints): pairing backs with their
fronts by name, finding the writing on a back, reading its date as people write them, the AI's two ways up, giving the
date to the fronts (never over a date set by hand) and into their files, and the Cleanup page where each back's date
is checked and applied, and the back removed."""
import json
import math
from datetime import date, datetime

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from lineagebox import (access, accounts, changes, cleanup, llm, paper_reading, photo_backs, retry, scan_dates, settings,
                        tagging, tools, writeback)
from lineagebox.ingest import ingest
from lineagebox.scan import scan
from lineagebox.web import app as webapp
from tests import family_fixture as fx
from tests.conftest import LAN, write_jpeg
from tests.test_face_checks import photo

APP = {"X-Requested-With": "lineagebox"}
SCANNED = "2026-11-20T10:00:00"  # the day the prints were scanned, as the scanner dated them
LATEST = date(2026, 11, 20)


def back_picture(text="2-19-77", size=(1200, 800), upside_down=False) -> Image.Image:
    """A back as a FastFoto scans it: bare paper with the paper maker's tan print across it, the print's dark edge
    along two sides, a speck or two of dust, and the date written in the middle."""
    im = Image.new("RGB", size, (250, 250, 248))
    d = ImageDraw.Draw(im)
    for y in range(0, size[1], 120):
        d.text((50, y), "PHOTO PAPER  PHOTO PAPER  PHOTO PAPER", fill=(205, 175, 125),
               font=ImageFont.load_default(size=40))
    d.rectangle([0, 0, size[0] - 1, 7], fill=(80, 80, 80))
    d.rectangle([0, 0, 7, size[1] - 1], fill=(80, 80, 80))
    d.point([(100, 700), (101, 700), (900, 150)], fill=(0, 0, 0))
    if text:
        d.text((420, 360), text, fill=(30, 30, 45), font=ImageFont.load_default(size=70))
    return im.rotate(180) if upside_down else im


def a_photo(size=(1200, 800)) -> Image.Image:
    rng = np.random.default_rng(1)
    return Image.fromarray(rng.integers(0, 255, (size[1], size[0], 3), dtype=np.uint8))


def preview(cfg, con, image_id, im):
    sha = con.execute("SELECT sha256 FROM image WHERE id = ?", (image_id,)).fetchone()[0]
    path = cfg.preview_path(sha)
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "JPEG", quality=92)


def prints(con):
    """A folder of FastFoto scans: three prints with backs (one also kept as scanned), a print without one, and in
    another folder a photo named like a front whose back isn't beside it."""
    lib = "lib/FastFoto/"
    ids = {"front1": photo(con, 1, SCANNED, "exif", folder=5, path=lib + "Photo_0001_a.jpg"),
           "plain1": photo(con, 2, SCANNED, "exif", folder=5, path=lib + "Photo_0001.jpg"),
           "back1": photo(con, 3, SCANNED, "exif", folder=5, path=lib + "Photo_0001_b.jpg"),
           "front2": photo(con, 4, SCANNED, "exif", folder=5, path=lib + "Photo_0002_a.tif"),
           "back2": photo(con, 5, SCANNED, "exif", folder=5, path=lib + "Photo_0002_b.TIF"),
           "front3": photo(con, 6, SCANNED, "exif", folder=5, path=lib + "Photo_0003_a.jpg"),
           "back3": photo(con, 7, SCANNED, "exif", folder=5, path=lib + "Photo_0003_b.jpg"),
           "alone": photo(con, 8, SCANNED, "exif", folder=5, path=lib + "Photo_0004_a.jpg"),
           "elsewhere": photo(con, 9, SCANNED, "exif", folder=6, path="lib/Other/Photo_0002_a.jpg")}
    con.commit()
    return ids


def tokens(answer: dict, up: float) -> list:
    """The answer's tokens as Ollama gives them: how sure the AI was it reads the right way up, on its "upright"."""
    rest = json.dumps(answer)[len('{"upright": ') + len(json.dumps(answer["upright"])):]
    return [{"token": '{"upright": ', "logprob": 0.0},
            {"token": "true" if answer["upright"] else "false", "logprob": math.log(up)},
            {"token": rest, "logprob": -0.05}]


class FakeAI:
    """Answers each question in turn: (answer, how sure it was of "upright"); the last answer again after."""
    model = "vision-model"

    def __init__(self, *answers, fail=None):
        self.answers, self.fail, self.asked = list(answers), fail, []

    def model_problem(self):
        return None

    def chat_json(self, system, user, schema, images=(), temperature=0.1, max_tokens=1024, logprobs=0):
        self.asked.append(images[0])
        if self.fail:
            raise self.fail
        answer, up = self.answers[min(len(self.asked), len(self.answers)) - 1]
        return answer, llm.Usage(1, 1, 1.0, tokens(answer, up) if logprobs else [])


def said(upright=True, hand="", printed="", when=""):
    return {"upright": upright, "handwritten": hand, "printed": printed, "date": when}


def front(con, image_id):
    return con.execute("""SELECT taken_at, taken_at_source, date_text, auto_taken_at FROM image WHERE id = ?""",
                       (image_id,)).fetchone()


# ---- pairing and looking ------------------------------------------------------------------------------------------

def test_backs_are_paired_with_the_fronts_beside_them(con):
    ids = prints(con)
    assert photo_backs.find(con) == 4
    pairs = dict(con.execute("SELECT front_id, back_id FROM photo_back").fetchall())
    # both fronts of the first print (touched up and as scanned); TIFF, in any case; not a front with no back, nor
    # one of the same name in another folder
    assert pairs == {ids["front1"]: ids["back1"], ids["plain1"]: ids["back1"], ids["front2"]: ids["back2"],
                     ids["front3"]: ids["back3"]}
    assert photo_backs.find(con) == 0  # found once
    # moved by Reorganize folders: still paired by the folder it came from
    con.execute("UPDATE file SET folder_id = 6, from_folder_id = 5 WHERE image_id = ?", (ids["front3"],))
    con.execute("DELETE FROM photo_back")
    photo_backs.find(con)
    assert con.execute("SELECT back_id FROM photo_back WHERE front_id = ?", (ids["front3"],)).fetchone()[0] == ids["back3"]


def test_where_the_writing_is():
    paper, box = photo_backs.writing(back_picture())
    assert paper > photo_backs.PAPER
    # around the date (drawn at 420-663 x 379-429 of 1200 x 800), not the tan print, the edges or the dust
    assert box[0] < 420 / 1200 < 663 / 1200 < box[2] and box[1] < 379 / 800 < 429 / 800 < box[3]
    assert box[2] - box[0] < 0.4 and box[3] - box[1] < 0.2
    assert photo_backs.writing(back_picture(text=""))[1] is None  # nothing written
    assert photo_backs.writing(a_photo())[0] < photo_backs.PAPER  # a photo of its own
    assert photo_backs.turns(box) == (0, 180)  # a line along its length: the right way up, or upside down
    assert photo_backs.turns((0.4, 0.1, 0.5, 0.9)) == (90, 270)  # along its width
    upright = photo_backs.cut_out(back_picture(upside_down=True), photo_backs.writing(
        back_picture(upside_down=True))[1], 180)
    assert upright.width > upright.height


def test_a_long_line_is_stacked_for_the_ai():
    line = Image.new("RGB", (1000, 60), "white")
    d = ImageDraw.Draw(line)
    d.rectangle([20, 10, 400, 50], fill="black")
    d.rectangle([600, 10, 980, 50], fill="black")
    jpeg = photo_backs.for_the_ai(line)
    with Image.open(__import__("io").BytesIO(jpeg)) as im:
        assert im.height > im.width / photo_backs.WIDE and max(im.size) >= photo_backs.LEAST


# ---- reading dates as written -------------------------------------------------------------------------------------

@pytest.mark.parametrize("written, want, in_order", [
    ("2-19-77", "Feb 19, 1977", True), ("11-89", "November 1989", True), ("1987", "1987", True),
    ("1989-90", "between 1989 and 1990", True), ("4th of July wk 1989", "about Fourth of July 1989", True),
    ("01/APR/1 03:21", "Apr 1, 2001", True), ("MAY/01", "May 2001", True), ("summer 87", "summer 1987", True),
    ("Christmas '85", "Christmas 1985", True), ("June 3rd, 1952", "Jun 3, 1952", True), ("3 June 1952", "Jun 3, 1952", True),
    ("28-12-75", "Dec 28, 1975", False),  # only reads day first
    ("12-25-30", "Dec 25, 1930", True),  # two digits: the latest such year not after the scan
    ("Dec '26", "December 1926", True), ("12-24-26", "Dec 24, 1926", True),
    ("10-1410", None, False), ("ID724-357 <7> NUK", None, False), ("", None, False), ("Owen", None, False),
    ("1987-08-14", "Aug 14, 1987", True), ("2004/07/12", "Jul 12, 2004", True), ("1989-10", "October 1989", True),
    ("2009-10", "between 2009 and 2010", True), ("1999-00", "between 1999 and 2000", True), ("'87", "1987", True),
    ("2 19 77", "Feb 19, 1977", True), ("about 1950", "about 1950", True), ("1950?", "about 1950", True),
    ("1950s", "1950s", True), ("the '50s", "1950s", True), ("Summer of 1987", "summer 1987", True),
    ("1962-1965", "between 1962 and 1965", True), ("1920-1999", None, False),  # a life's span
    ("Mary 1962", None, False), ("Janet 62", None, False), ("Marc 62", None, False), ("Augusta 1962", None, False),
    ("Wed 1962", None, False), ("Feb. 1962", "February 1962", True),  # names, a wedding; a month
    ("Feburary 3, 62", "Feb 3, 1962", True), ("Septmber 1962", "September 1962", True),  # a slip of the pen
    ("3 Juni 1962", "Jun 3, 1962", True), ("novembre '62", "November 1962", True),
])
def test_dates_as_people_write_them_on_prints(written, want, in_order):
    span, order = photo_backs.read_date(written, LATEST)
    assert (span.text if span else None) == want
    assert order == in_order


@pytest.mark.parametrize("written, want", [
    ("June 12", None), ("Dec 25", None), ("Aug. 19", None), ("5-24", None), ("12/31", None), ("5 7 10", None),
    ("June '12", "June 2012"), ("MAY/01", "May 2001"), ("5-06", "May 2006"), ("5-32", "May 1932"), ("Jun 63", "June 1963")])
def test_a_day_and_month_without_a_year_is_no_date(written, want):
    """June 12 may be a day of any year as well as 2012, so it dates nothing; an apostrophe, a leading zero or a number
    no month has as a day says it is a year."""
    span, _ = photo_backs.read_date(written, LATEST)
    assert (span.text if span else None) == want
    assert photo_backs.find_date(f"Betty's party {written}", LATEST)[2] == (written if want else "")


@pytest.mark.parametrize("printed, want", [
    ("2004/07/12", "Jul 12, 2004"), ("01/APR/1 03:21", "Apr 1, 2001"), ("12 34 56", None), ("1989-10", None),
    ("MAY/10", "May 2010"), ("309 MAY/10 12", "May 2010"), ("MAY 10", None)])
def test_a_labs_numbers_are_dates_only_in_the_forms_labs_print(printed, want):
    for when in ("", printed.replace("309 ", "").removesuffix(" 12")):  # the AI often copies the date as well
        span = photo_backs.said_on(said(printed=printed, when=when if want else ""), LATEST)["span"]
        assert (span.text if span else None) == want


def test_dates_written_day_first():
    span, order = photo_backs.read_date("5-6-90", LATEST, day_first=True)
    assert span.text == "Jun 5, 1990" and order
    assert photo_backs.read_date("2-19-77", LATEST, day_first=True) == (photo_backs.read_date("2-19-77", LATEST)[0],
                                                                         False)


def test_a_date_among_other_words():
    span, order, words = photo_backs.find_date("1st 1989-90", LATEST)
    assert span.text == "between 1989 and 1990" and words == "1989-90"
    # the AI wrote only the year as the date, and the whole date among the words written by hand: the more exact
    s = photo_backs.said_on(said(hand="5-24-86", when="1986"), LATEST)
    assert s["span"].text == "May 24, 1986" and s["written"] == "5-24-86" and not s["asked"]
    s = photo_backs.said_on(said(hand="5-24-86", when="1987"), LATEST)  # not within it: the date asked for
    assert s["span"].text == "1987"


@pytest.mark.parametrize("hand, want, more", [
    ("1st 11-89", "November 1989", 1), ("Ruth age 2 5-62", "May 1962", 1), ("half 1/2 1962", "1962", 1),
    ("June 1950 12 kids", "June 1950", 1), ("1962 June and Bob", "1962", 1), ("San Diego, Ca. 1950", "1950", 1),
    ("San Diego CA 1950", "1950", 1), ("ca. 1950", "about 1950", 0), ("2-19 77", "Feb 19, 1977", 0)])
def test_words_beside_a_date_arent_read_into_it(hand, want, more):
    """A grade, an age, how many or who beside a date isn't a part of it, and is more than a date."""
    s = photo_backs.said_on(said(hand=hand), LATEST)
    assert (s["span"].text, s["more"]) == (want, more)


@pytest.mark.parametrize("hand, written, more", [
    ("2-19-77", "2-19-77", False), ("4th of July wk 1989", "4th of July wk 1989", False),
    ("1st 1989-90", "1989-90", True), ("Owen and Ruth 1987", "1987", True), ("Dec 25 '85", "Dec 25 '85", False),
    ("", "", False),
    ("Бабушка 1962", "1962", True), ("Γιαγιά 1962", "1962", True), ("奶奶 1962", "1962", True),  # in any script
    ("June 1962", "June 1962", False), ("April, Easter 1962", "Easter 1962", True),
    ("wk of June 3 62", "June 3 62", False),
    ("June", "", True), ("309", "", True), ("- .", "", False),  # no date read: whatever is written is more
])
def test_more_than_a_date(hand, written, more):
    assert photo_backs.more_than_a_date(hand, written) is more


# ---- the AI reads them ----------------------------------------------------------------------------------------------

def test_the_ai_reads_an_upside_down_back_and_dates_its_fronts(con, cfg):
    ids = prints(con)
    photo_backs.find(con)
    preview(cfg, con, ids["back1"], back_picture(upside_down=True))
    ai = FakeAI((said(upright=True, hand="LL-6I-Z", when=""), 0.4),  # the way it was scanned: upside down
                (said(upright=True, hand="2-19-77", when="2-19-77"), 0.98))  # turned
    r = photo_backs.read(con, cfg, ids["back1"], ai)
    assert len(ai.asked) == 2 and (r["turn"], r["written"], r["date_text"], r["more"]) == (180, "2-19-77",
                                                                                           "Feb 19, 1977", 0)
    assert r["model"] == "vision-model" and r["sure"] == pytest.approx(0.951, abs=0.01)
    for f in (ids["front1"], ids["plain1"]):  # as a date set by hand: the scanner's date kept to go back to
        assert tuple(front(con, f)) == ("1977-02-19T10:00:00", "user", "Feb 19, 1977", SCANNED)
    assert con.execute("SELECT count(*) FROM photo_back WHERE dated = 'Feb 19, 1977' AND to_write = dated"
                       ).fetchone()[0] == 2
    # the back isn't a scan for Suggested dates to read again
    assert ids["back1"] not in {i["id"] for i in scan_dates.scans(con)["photos"]}


def test_sure_the_right_way_up_asks_once(con, cfg):
    ids = prints(con)
    photo_backs.find(con)
    preview(cfg, con, ids["back1"], back_picture())
    ai = FakeAI((said(hand="11-89", when="11-89"), 0.97))
    assert photo_backs.read(con, cfg, ids["back1"], ai)["date_text"] == "November 1989"
    assert len(ai.asked) == 1


def test_a_date_set_by_hand_wins(con, cfg):
    ids = prints(con)
    photo_backs.find(con)
    con.execute("""UPDATE image SET taken_at = '1979-06-01T00:00:00', taken_at_source = 'user', date_text = 'June 1979',
                   auto_taken_at = ?, auto_taken_at_source = 'exif' WHERE id = ?""", (SCANNED, ids["front1"]))
    con.commit()
    preview(cfg, con, ids["back1"], back_picture())
    photo_backs.read(con, cfg, ids["back1"], FakeAI((said(hand="2-19-77", when="2-19-77"), 0.99)))
    assert front(con, ids["front1"])["date_text"] == "June 1979"
    assert front(con, ids["plain1"])["date_text"] == "Feb 19, 1977"
    # read again with another reading: the front it dated follows; the one dated by hand still doesn't
    photo_backs.read(con, cfg, ids["back1"], FakeAI((said(hand="2-18-77", when="2-18-77"), 0.99)))
    assert front(con, ids["plain1"])["date_text"] == "Feb 18, 1977"
    assert front(con, ids["front1"])["date_text"] == "June 1979"
    # someone dates it by hand afterwards: that is theirs from then on
    con.execute("UPDATE image SET date_text = 'Feb 1977' WHERE id = ?", (ids["plain1"],))
    con.commit()
    photo_backs.read(con, cfg, ids["back1"], FakeAI((said(hand="", when=""), 0.99)))
    assert front(con, ids["plain1"])["date_text"] == "Feb 1977"


@pytest.mark.parametrize("dated, source", [("1985-01-01T00:00:00", "folder"), ("1985-06-01T00:00:00", "filename"),
                                           ("1985-06-01T00:00:00", "import"), ("1985-06-03T00:00:00", "exif")])
def test_the_date_of_a_folder_isnt_the_day_a_back_was_scanned(con, cfg, dated, source):
    ids = prints(con)
    photo_backs.find(con)
    con.execute("UPDATE image SET taken_at = ?, taken_at_source = ?", (dated, source))
    con.commit()
    for back, hand, want in (("back1", "6-3-85", "Jun 3, 1985"), ("back3", "June 30, 1985", "Jun 30, 1985")):
        preview(cfg, con, ids[back], back_picture())
        photo_backs.read(con, cfg, ids[back], FakeAI((said(hand=hand, when=hand), 0.99)))
        assert front(con, ids["front" + back[-1]])["date_text"] == want


def test_the_day_a_back_was_scanned(con):
    ids = prints(con)
    assert photo_backs.scanned_on(con, ids["back1"]) == min(LATEST, date.today())
    con.execute("""UPDATE image SET auto_taken_at = '2015-03-02T10:00:00', auto_taken_at_source = 'exif',
                   taken_at_source = 'user' WHERE id = ?""", (ids["back1"],))  # dated by hand since
    assert photo_backs.scanned_on(con, ids["back1"]) == date(2015, 3, 2)
    # no scanner's date: by when its file was last saved, unless that is as old as the print (some programs do that)
    con.execute("UPDATE image SET auto_taken_at_source = 'folder' WHERE id = ?", (ids["back1"],))
    for saved, want in ((datetime(2019, 5, 4, 12), date(2019, 5, 4)), (datetime(1985, 6, 3, 12), date.today())):
        con.execute("UPDATE file SET mtime = ? WHERE image_id = ?", (saved.timestamp(), ids["back1"]))
        assert photo_backs.scanned_on(con, ids["back1"]) == want
    # copied since without the files' times: by when it was saved as it came in
    con.execute("UPDATE image SET auto_taken_at = '2019-05-04T12:00:00', auto_taken_at_source = 'mtime' WHERE id = ?",
                (ids["back1"],))
    con.execute("UPDATE file SET mtime = ? WHERE image_id = ?", (datetime(2025, 1, 2, 12).timestamp(), ids["back1"]))
    assert photo_backs.scanned_on(con, ids["back1"]) == date(2019, 5, 4)


def test_no_date_read_gives_back_the_fronts_own(con, cfg):
    ids = prints(con)
    photo_backs.find(con)
    preview(cfg, con, ids["back3"], back_picture())
    photo_backs.read(con, cfg, ids["back3"], FakeAI((said(hand="3-88", when="3-88"), 0.99)))
    assert front(con, ids["front3"])["taken_at_source"] == "user"
    photo_backs.read(con, cfg, ids["back3"], FakeAI((said(printed="309-613 <No. 18>", when=""), 0.99)))
    assert tuple(front(con, ids["front3"]))[:3] == (SCANNED, "exif", None)
    assert con.execute("SELECT dated FROM photo_back WHERE front_id = ?", (ids["front3"],)).fetchone()[0] is None


def test_a_back_with_a_day_but_no_year_dates_nothing_and_is_kept(con, cfg):
    ids = read_three(con, cfg)
    photo_backs.read(con, cfg, ids["back1"], FakeAI((said(hand="June 12", when="June 12"), 0.99)))
    assert tuple(front(con, ids["front1"]))[:3] == (SCANNED, "exif", None)
    # handwriting is never on the list of backs with nothing written, whose backs are ticked to go
    assert [b["image_id"] for b in photo_backs.listed(con, "blank", 9)] == [ids["back3"]]
    page = TestClient(webapp.create_app(cfg), client=LAN).get("/cleanup/backs", params={"show": "more"}).text
    assert "June 12" in page and "No date with its year could be read on it" in page and 'value="Nov 20, 2026"' in page


def test_words_read_earlier_are_dated_as_dates_are_read_now(con, cfg):
    """A new way of reading dates goes over the backs nobody has checked yet by the words kept of them: the AI isn't
    asked again, and the fronts they dated follow."""
    ids = read_three(con, cfg)
    was = photo_backs.reading(con, ids["back2"])
    con.execute("""UPDATE back_reading SET handwritten = 'June 12', written = 'June 12', date_text = 'June 2012', version = 1
                   WHERE image_id = ?""", (ids["back1"],))
    con.execute("UPDATE image SET date_text = 'June 2012' WHERE date_text = 'Feb 19, 1977'")
    con.execute("UPDATE photo_back SET dated = 'June 2012' WHERE back_id = ?", (ids["back1"],))
    con.execute("UPDATE back_reading SET version = 1")
    con.commit()
    assert photo_backs.look_waiting(con, cfg) == 0 and photo_backs.waiting(con, None) == []
    r = photo_backs.reading(con, ids["back1"])
    assert (r["handwritten"], r["model"], r["date_text"], r["more"]) == ("June 12", "vision-model", None, 1)
    assert tuple(front(con, ids["front1"]))[:3] == (SCANNED, "exif", None)
    assert tuple(photo_backs.reading(con, ids["back2"])) == tuple(was)  # read the same
    assert photo_backs.waiting(con, "vision-model") == [] and photo_backs.counts(con)["blank"] == 1


def test_a_date_read_right_earlier_stays(con, cfg):
    """Going over the words of backs read earlier changes only the dates that were read wrong: a date that still reads
    as it was written stays, whatever else the back's other words may now be read as."""
    stay = [("1962 June and Bob", "1962", "1962"), ("Reunion 1962 and 1965", "1962", "1962"),
            ("Ca 1950", "1950", "1950"), ("1st 11-89", "11-89", "November 1989"),
            ("Feburary 3, 62", "Feburary 3, 62", "Feb 3, 1962"), ("Dec 5-06", "5-06", "May 2006"),
            ("5-24-1986 to 5-28-1986", "5-24-1986", "May 24, 1986")]
    change = [("June 12", "June 12", "June 2012", None), ("Marc 1962", "Marc 1962", "March 1962", "1962"),
              ("June 3, 1985", "1985", "1985", "Jun 3, 1985"), ("6-3-85", "6-3-85", "Jun 3, 1885", "Jun 3, 1985"),
              ("2-19 77", "2-19", "February 2019", "Feb 19, 1977"),
              ("1987-08-14", "1987-08-14", None, "Aug 14, 1987")]
    rows = [(*row, row[2]) for row in stay] + change
    for n, (hand, written, was, _) in enumerate(rows):
        a, b = [photo(con, 2 * n + k, SCANNED, path=f"lib/P_{n}_{'xab'[k]}.jpg") for k in (1, 2)]
        con.execute("INSERT INTO photo_back(front_id, back_id, found_at, dated) VALUES (?, ?, 'x', ?)", (a, b, was))
        con.execute("""INSERT INTO back_reading(image_id, model, version, read_at, paper, box, handwritten, written,
                                                date_text, sure) VALUES (?, 'm', 1, 'x', 0.99, '[0,0,1,1]', ?, ?, ?, 0.9)""",
                    (b, hand, written, was))
        if was:
            tagging.set_date(con, [a], was)
    con.commit()
    dated = lambda: [tuple(front(con, 2 * n + 1)) for n in range(len(rows))]  # noqa: E731
    before = dated()
    assert photo_backs.look_waiting(con, cfg) == 0 and photo_backs.waiting(con, None) == []
    assert dated()[:len(stay)] == before[:len(stay)]
    assert [d[2] for d in dated()] == [want for *_, want in rows]
    assert [r[0] for r in con.execute("SELECT date_text FROM back_reading ORDER BY image_id")] == [r[3] for r in rows]
    # only those changed are to be written into their files
    assert [r[0] for r in con.execute("SELECT to_write FROM photo_back ORDER BY front_id")] == [
        None if want == was else want for _, _, was, want in rows]


def test_a_front_found_later_gets_its_backs_date(con, cfg):
    """The print kept as scanned too, or saved again by another program, once its back was read: dated like the other
    front, unless someone dated it by hand."""
    ids = prints(con)
    con.execute("UPDATE file SET missing = 1 WHERE image_id IN (?, ?)", (ids["plain1"], ids["front2"]))
    con.execute("UPDATE image SET taken_at_source = 'user', date_text = '1980' WHERE id = ?", (ids["front2"],))
    for back in ("back1", "back2"):
        preview(cfg, con, ids[back], back_picture())
    photo_backs.look_waiting(con, cfg)
    ai = FakeAI((said(hand="2-19-77", when="2-19-77"), 0.99))
    photo_backs.read_waiting(con, cfg, ai)
    con.execute("UPDATE file SET missing = 0")
    con.commit()
    assert photo_backs.look_waiting(con, cfg) == 1  # the second print's back, whose front was away
    photo_backs.read_waiting(con, cfg, ai)
    assert [front(con, ids[f])["date_text"] for f in ("front1", "plain1", "front2")] == [
        "Feb 19, 1977", "Feb 19, 1977", "1980"]


def test_blank_backs_and_photos_named_like_backs(con, cfg):
    ids = prints(con)
    photo_backs.find(con)
    preview(cfg, con, ids["back2"], back_picture(text=""))
    preview(cfg, con, ids["back3"], a_photo())
    preview(cfg, con, ids["back1"], back_picture())
    assert photo_backs.look_waiting(con, cfg) == 3
    blank = photo_backs.reading(con, ids["back2"])
    assert blank["box"] is None and blank["model"] is None
    # a photo of its own named like a back: never taken for one, its fronts are not its
    assert photo_backs.reading(con, ids["back3"])["paper"] < photo_backs.PAPER
    assert not con.execute("SELECT 1 FROM photo_back WHERE back_id = ?", (ids["back3"],)).fetchone()
    photo_backs.find(con)
    assert not con.execute("SELECT 1 FROM photo_back WHERE back_id = ?", (ids["back3"],)).fetchone()
    # only the back with writing is left for the AI, which reads it once
    assert photo_backs.waiting(con, "vision-model") == [ids["back1"]]
    assert photo_backs.counts(con) == {"dated": 0, "more": 0, "blank": 1, "to_read": 1}
    ai = FakeAI((said(hand="Owen's 1st birthday 2-19-77", when="2-19-77"), 0.99))
    assert photo_backs.read_waiting(con, cfg, ai) == 1
    assert photo_backs.read_waiting(con, cfg, ai) == 0 and len(ai.asked) == 1
    assert photo_backs.reading(con, ids["back1"])["more"] == 1
    assert photo_backs.counts(con) == {"dated": 0, "more": 1, "blank": 1, "to_read": 0}
    assert ids["back2"] not in {i["id"] for i in scan_dates.scans(con)["photos"]}


def test_a_back_read_once_is_left_alone_by_later_passes(con, cfg):
    ids = prints(con)
    for back in ("back1", "back2", "back3"):
        preview(cfg, con, ids[back], back_picture())
    ai = FakeAI((said(hand="2-19-77", when="2-19-77"), 0.99))
    assert photo_backs.look_waiting(con, cfg) == 3 and photo_backs.read_waiting(con, cfg, ai) == 3
    lists = photo_backs.counts(con)
    # someone puts one photo back to its own date on its page: theirs, whatever later passes do
    tagging.set_date(con, [ids["front1"]], "")
    con.commit()
    assert photo_backs.look_waiting(con, cfg) == 0 and photo_backs.counts(con) == lists
    assert photo_backs.read_waiting(con, cfg, ai) == 0 and len(ai.asked) == 3
    photo_backs.read(con, cfg, ids["back1"], ai)  # even when the back is read again
    assert tuple(front(con, ids["front1"]))[:3] == (SCANNED, "exif", None)
    assert front(con, ids["plain1"])["date_text"] == "Feb 19, 1977"
    # backs looked at with an older version of looking are looked at again, but not those someone checked
    con.execute("UPDATE back_reading SET version = 0")
    con.execute("UPDATE back_reading SET checked = 'right' WHERE image_id = ?", (ids["back2"],))
    con.commit()
    assert photo_backs.waiting(con, None) == [ids["back3"], ids["back1"]]


def test_passes_cut_short_reach_every_back(con, cfg):
    for n in range(6):
        photo(con, 2 * n + 1, SCANNED, "exif", folder=5, path=f"lib/FF/P_{n:04d}_a.jpg")
        photo(con, 2 * n + 2, SCANNED, "exif", folder=5, path=f"lib/FF/P_{n:04d}_b.jpg")
        preview(cfg, con, 2 * n + 2, back_picture(size=(600, 400)))
    con.commit()
    for _ in range(3):  # each with time for two backs
        left = iter((False, False, True))
        assert photo_backs.look_waiting(con, cfg, stop=lambda: next(left)) == 2
    assert photo_backs.waiting(con, None) == [] and photo_backs.counts(con)["to_read"] == 6


def test_backs_that_cant_be_read_just_now(con, cfg):
    ids = prints(con)
    photo_backs.find(con)
    preview(cfg, con, ids["back1"], back_picture())
    preview(cfg, con, ids["back2"], back_picture())
    photo_backs.look_waiting(con, cfg)
    photo_backs.read_waiting(con, cfg, FakeAI(fail=llm.OllamaError("Ollama answered 500: out of memory")))
    assert {r[0] for r in con.execute("SELECT item_id FROM retry WHERE stage = ? AND error LIKE '%out of memory'",
                                      (photo_backs.STAGE,))} == {ids["back1"], ids["back2"]}
    assert photo_backs.waiting(con, "vision-model") == []  # each waits a while
    con.execute("DELETE FROM retry")
    away = FakeAI(fail=httpx.ConnectError("refused"))
    assert photo_backs.read_waiting(con, cfg, away) == 0 and len(away.asked) == 1  # the AI away ends the pass
    assert not con.execute("SELECT 1 FROM retry").fetchone()
    # no preview yet: looked at later
    con.execute("DELETE FROM back_reading")
    cfg.preview_path(con.execute("SELECT sha256 FROM image WHERE id = ?", (ids["back1"],)).fetchone()[0]).unlink()
    photo_backs.look_waiting(con, cfg)
    assert con.execute("SELECT error FROM retry WHERE item_id = ?", (ids["back1"],)).fetchone()[0].startswith(
        "Its preview isn't made yet")


# ---- into the files ---------------------------------------------------------------------------------------------------

def test_the_dates_go_into_the_fronts_files(con, cfg, monkeypatch):
    ids = prints(con)
    photo_backs.find(con)
    preview(cfg, con, ids["back1"], back_picture())
    preview(cfg, con, ids["back2"], back_picture())
    photo_backs.read(con, cfg, ids["back1"], FakeAI((said(hand="11-89", when="11-89"), 0.99)))
    photo_backs.read(con, cfg, ids["back2"], FakeAI((said(hand="1987", when="1987"), 0.99)))
    con.execute("UPDATE image SET format = 'png' WHERE id = ?", (ids["plain1"],))  # can't be written
    con.execute("UPDATE image SET date_text = 'summer 1987' WHERE id = ?", (ids["front2"],))  # dated again by hand
    con.commit()
    monkeypatch.setattr(writeback, "exiftool", lambda: None)
    assert photo_backs.write_waiting(con, cfg) == 0  # waits for ExifTool
    assert con.execute("SELECT count(*) FROM photo_back WHERE to_write IS NOT NULL").fetchone()[0] == 3
    written, args = [], []

    def write(con_, cfg_, image_id, tags, turn=0, was=None):
        written.append(image_id)
        args.append(open(tags[1], encoding="utf-8").read())
        return "f" * 64

    monkeypatch.setattr(writeback, "exiftool", lambda: "exiftool")
    monkeypatch.setattr(writeback, "write", write)
    assert photo_backs.write_waiting(con, cfg) == 1
    assert written == [ids["front1"]]
    assert "-EXIF:DateTimeOriginal=1989:11:15 00:00:00" in args[0]
    assert "-XMP-photoshop:DateCreated<XMP-photoshop:DateCreated" in args[0] and "-XMP-dc:Subject" not in args[0]
    rows = dict(con.execute("""SELECT front_id, written_at IS NOT NULL FROM photo_back
                               WHERE to_write IS NULL AND dated IS NOT NULL"""))
    assert rows == {ids["front1"]: 1, ids["plain1"]: 0, ids["front2"]: 0}  # the others are left as they are
    # a file that can't be written just now: tried again later
    con.execute("UPDATE photo_back SET to_write = dated WHERE front_id = ?", (ids["front1"],))
    con.commit()
    monkeypatch.setattr(writeback, "write", lambda *a, **k: (_ for _ in ()).throw(writeback.Problem("busy")))
    assert photo_backs.write_waiting(con, cfg) == 0
    assert con.execute("SELECT item_id FROM retry WHERE stage = ?", (photo_backs.WRITE_STAGE,)).fetchone()[0] == \
        ids["front1"]


def test_write_date_writes_only_the_date(con, cfg, monkeypatch):
    ids = prints(con)
    con.execute("""UPDATE image SET taken_at = '1987-07-02T00:00:00', taken_at_source = 'user', date_text = '1987',
                   date_from = '1987-01-01', date_to = '1987-12-31' WHERE id = ?""", (ids["front1"],))
    con.commit()
    sent = {}

    def write(con_, cfg_, image_id, tags, turn=0, was=None):
        sent["args"] = open(tags[1], encoding="utf-8").read()
        sent["xmp"] = open(sent["args"].split("-tagsfromfile\n")[1].splitlines()[0], encoding="utf-8").read()
        return "f" * 64

    monkeypatch.setattr(writeback, "write", write)
    writeback.write_date(con, cfg, ids["front1"])
    assert 'photoshop:DateCreated="1987"' in sent["xmp"] and "-EXIF:DateTimeOriginal=1987:07:02 00:00:00" in sent["args"]
    with pytest.raises(writeback.Problem):
        writeback.write_date(con, cfg, ids["plain1"])  # no date set by hand


def test_a_date_taken_back_leaves_the_file_too(con, cfg, monkeypatch):
    """The date read on a back was wrong: whoever takes it back (Ignore date read, the photo's page, another reading),
    the front's file gets its own date again, once."""
    ids = prints(con)
    con.execute("UPDATE image SET camera_taken_at = '2024-11-20T10:00:00' WHERE id = ?", (ids["plain1"],))
    con.execute("UPDATE image SET taken_at_source = 'folder' WHERE id = ?", (ids["front2"],))
    con.execute("UPDATE image SET taken_at_source = 'import' WHERE id = ?", (ids["front3"],))
    con.execute("INSERT INTO imported(image_id, kind, value, source, at) VALUES (?, 'date', ?, 'xmp', 'x')",
                (ids["front3"], SCANNED))
    photo_backs.find(con)
    for back in ("back1", "back2", "back3"):
        preview(cfg, con, ids[back], back_picture())
        photo_backs.read(con, cfg, ids[back], FakeAI((said(hand="2-19-77", when="2-19-77"), 0.99)))
    args = {}

    def write(con_, cfg_, image_id, tags, turn=0, was=None):
        args[image_id] = open(tags[1], encoding="utf-8").read().splitlines()
        return "f" * 64

    monkeypatch.setattr(writeback, "exiftool", lambda: "exiftool")
    monkeypatch.setattr(writeback, "write", write)
    assert photo_backs.write_waiting(con, cfg) == 4 and photo_backs.write_waiting(con, cfg) == 0
    assert "-EXIF:DateTimeOriginal=1977:02:19 10:00:00" in args[ids["front1"]]
    args.clear()
    photo_backs.fix(con, ids["back1"], "")  # Ignore date read
    tagging.set_date(con, [ids["front2"]], "")  # use the automatic date
    photo_backs.read(con, cfg, ids["back3"], FakeAI((said(printed="309-613", when=""), 0.99)))
    con.commit()
    assert photo_backs.write_waiting(con, cfg) == 4 and photo_backs.write_waiting(con, cfg) == 0
    assert "-EXIF:DateTimeOriginal=2026:11:20 10:00:00" in args[ids["front1"]]
    assert "-EXIF:DateTimeOriginal=2024:11:20 10:00:00" in args[ids["plain1"]]  # as its camera wrote it
    # dated by its folder: no date in the file; by another app: in its XMP only
    assert args[ids["front2"]] == ["-XMP-exif:DateTimeOriginal=", "-XMP-photoshop:DateCreated=",
                                   "-EXIF:DateTimeOriginal="]
    assert "-XMP-photoshop:DateCreated<XMP-photoshop:DateCreated" in args[ids["front3"]]
    assert args[ids["front3"]].index("-EXIF:DateTimeOriginal=") > args[ids["front3"]].index(
        "-EXIF:DateTimeOriginal=2026:11:20 10:00:00")
    # a date given since is written as any other
    photo_backs.fix(con, ids["back1"], "Feb 18, 1977")
    con.commit()
    assert photo_backs.write_waiting(con, cfg) == 2
    assert "-EXIF:DateTimeOriginal=1977:02:18 10:00:00" in args[ids["front1"]]
    # a date that came from Google Takeout's file beside it was never in the photo's own: none is put there
    con.execute("UPDATE image SET auto_taken_at_source = 'import' WHERE id = ?", (ids["front1"],))
    con.execute("INSERT INTO imported(image_id, kind, value, source, at) VALUES (?, 'date', ?, 'takeout', 'x')",
                (ids["front1"], SCANNED))
    tagging.set_date(con, [ids["front1"]], "")
    con.commit()
    assert photo_backs.write_waiting(con, cfg) == 1
    assert args[ids["front1"]] == args[ids["front2"]]


def test_undoing_a_date_taken_back_puts_it_into_the_file_again(con, cfg, monkeypatch):
    """Ignore date read pressed by mistake and undone once the file had its own date again: the back's date is written
    into it anew, once."""
    ids = prints(con)
    photo_backs.find(con)
    preview(cfg, con, ids["back2"], back_picture())
    photo_backs.read(con, cfg, ids["back2"], FakeAI((said(hand="2-19-77", when="2-19-77"), 0.99)))
    wrote = []
    monkeypatch.setattr(writeback, "exiftool", lambda: "exiftool")
    monkeypatch.setattr(writeback, "write_date", lambda con_, cfg_, i: wrote.append("the back's"))
    monkeypatch.setattr(writeback, "write_own_date", lambda con_, cfg_, i: wrote.append("its own"))
    photo_backs.write_waiting(con, cfg)
    client = TestClient(webapp.create_app(cfg), client=LAN)
    ignored = client.post(f"/api/backs/{ids['back2']}/date", headers=APP, json={"ignore": True}).json()
    photo_backs.write_waiting(con, cfg)
    assert client.post(f"/api/changes/{ignored['undo']}/undo", headers=APP).status_code == 200
    assert front(con, ids["front2"])["date_text"] == "Feb 19, 1977"
    for _ in range(3):
        photo_backs.write_waiting(con, cfg)
    assert wrote == ["the back's", "its own", "the back's"]


@pytest.mark.skipif(writeback.exiftool() is None, reason="needs ExifTool")
@pytest.mark.parametrize("taken", ["2026:11:20 10:00:00", None])
def test_the_file_has_its_own_date_again(con, cfg, library, taken):
    a = write_jpeg(library / "FF" / "Photo_0001_a.jpg", size=(400, 300), taken=taken)
    back_picture().save(a.with_name("Photo_0001_b.jpg"))
    scan(con, cfg)
    ingest(con, cfg)
    front_id, back_id = (con.execute("SELECT image_id FROM file WHERE path LIKE ?", (f"%{name}.jpg",)).fetchone()[0]
                         for name in ("_0001_a", "_0001_b"))
    own = tuple(front(con, front_id))

    def in_file():
        out = json.loads(tools.run([writeback.exiftool(), "-j", "-G1", str(a)]))[0]
        return [out.get(k) for k in ("ExifIFD:DateTimeOriginal", "XMP-photoshop:DateCreated")]

    before = in_file()
    preview(cfg, con, back_id, back_picture())  # the tests' own previews are too small to read
    photo_backs.look_waiting(con, cfg)
    photo_backs.read_waiting(con, cfg, FakeAI((said(hand="1977", when="1977"), 0.99)))
    assert photo_backs.write_waiting(con, cfg) == 1 and in_file() == ["1977:07:02 00:00:00", 1977]
    photo_backs.fix(con, back_id, "")
    con.commit()
    assert photo_backs.write_waiting(con, cfg) == 1 and tuple(front(con, front_id)) == own
    assert in_file()[0] == before[0] == taken
    assert in_file()[1] in (None, taken)


# ---- Cleanup → Backs of prints --------------------------------------------------------------------------------------

def read_three(con, cfg):
    """Three backs read: only a date, more than a date, nothing written."""
    ids = prints(con)
    photo_backs.find(con)
    preview(cfg, con, ids["back1"], back_picture())
    preview(cfg, con, ids["back2"], back_picture())
    preview(cfg, con, ids["back3"], back_picture(text=""))
    photo_backs.read(con, cfg, ids["back1"], FakeAI((said(hand="2-19-77", when="2-19-77"), 0.99)))
    photo_backs.read(con, cfg, ids["back2"], FakeAI((said(hand="Ruth at the lake 1987", when="1987"), 0.99)))
    photo_backs.read(con, cfg, ids["back3"])
    settings.put(con, "photo_backs", True)
    return ids


def test_the_backs_page(con, cfg, monkeypatch):
    ids = read_three(con, cfg)
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/cleanup/backs").text
    assert f'id="bk{ids["back1"]}"' in page and f'id="bk{ids["back2"]}"' not in page
    assert "Only a date <small>1</small>" in page and "More written <small>1</small>" in page
    assert "The date on the back, “2-19-77”, reads as <b>Feb 19, 1977</b>." in page
    assert f'src="/back/{ids["back1"]}/writing"' in page
    assert f'src="/t/{1:064x}"' in page and "The photo is dated Feb 19, 1977 from this back" in page  # its front
    # one form a back: the date read in its box, Remove the back ticked to begin with
    assert 'value="Feb 19, 1977"' in page and 'name="remove" checked' in page and 'autocomplete="off"' in page
    assert 'data-when-off="Apply date">Apply date and remove back</button>' in page
    assert 'name="image"' not in page and "Read it again" not in page
    more = client.get("/cleanup/backs", params={"show": "more"}).text
    assert "Ruth at the lake 1987" in more and 'value="1987"' in more
    assert 'name="remove"' not in more and ">Apply date</button>" in more  # kept: nothing to remove
    blank = client.get("/cleanup/backs", params={"show": "blank"}).text
    assert f'id="bk{ids["back3"]}"' in blank and "Nothing is written on it." in blank
    assert 'value="Nov 20, 2026"' in blank  # no date read: the photo's own, to keep or put right
    r = client.get(f"/back/{ids['back1']}/writing")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert client.get(f"/back/{ids['back3']}/writing").status_code == 404
    assert client.get(f"/back/{ids['front1']}/writing").status_code == 404
    card = client.get("/cleanup/counts/backs").text
    assert "Backs of prints" in card and '<span class="num">2</span>' in card and "1 with more written on it, kept." in card
    # on the photo's own page: what its back says
    assert "On its back" in client.get(f"/image/{ids['front2']}").text
    settings.put(con, "photo_backs", False)
    assert client.get("/cleanup/counts/backs").status_code == 404  # no card when they are off


def removals(monkeypatch) -> list:
    removed = []
    monkeypatch.setattr(cleanup, "remove_images", lambda con_, cfg_, image_ids, reason: removed.append(
        list(image_ids)) or cleanup.Moved(len(image_ids), []))
    return removed


def checked(con, back_id):
    return tuple(con.execute("SELECT date_text, checked FROM back_reading WHERE image_id = ?", (back_id,)).fetchone())


def test_a_date_applied_and_the_back_removed(con, cfg, monkeypatch):
    ids = read_three(con, cfg)
    removed = removals(monkeypatch)
    client = TestClient(webapp.create_app(cfg), client=LAN)
    # put right, as the form sends it (the tick as "on")
    r = client.post(f"/api/backs/{ids['back1']}/date", json={"date": "Feb 18, 1977", "remove": "on"}, headers=APP)
    assert r.status_code == 200 and r.json()["undo"] and removed == [[ids["back1"]]]
    assert r.json()["message"] == "Dated its photo Feb 18, 1977. The back is in the Removed folder."
    for f in (ids["front1"], ids["plain1"]):
        assert front(con, f)["date_text"] == "Feb 18, 1977"
    assert con.execute("SELECT count(*) FROM photo_back WHERE to_write = 'Feb 18, 1977'").fetchone()[0] == 2
    assert checked(con, ids["back1"]) == ("Feb 18, 1977", "fixed")
    # undone: the date read, its fronts dated by it, still to be written
    changes.undo(con, r.json()["undo"])
    assert front(con, ids["front1"])["date_text"] == "Feb 19, 1977"
    assert checked(con, ids["back1"]) == ("Feb 19, 1977", None)
    # the date read kept as it is: the photos have it already, so nothing changes on them
    con.execute("UPDATE photo_back SET to_write = NULL")
    con.commit()
    r = client.post(f"/api/backs/{ids['back1']}/date", json={"date": "Feb 19, 1977", "remove": True}, headers=APP)
    assert r.json()["message"] == "Its photo stays dated Feb 19, 1977. The back is in the Removed folder."
    assert removed == [[ids["back1"]], [ids["back1"]]] and checked(con, ids["back1"]) == ("Feb 19, 1977", "right")
    assert con.execute("SELECT count(*) FROM photo_back WHERE to_write IS NOT NULL").fetchone()[0] == 0
    # one with more written on it gets its date and is kept, even asked to remove it
    r = client.post(f"/api/backs/{ids['back2']}/date", json={"date": "summer 1987", "remove": True}, headers=APP)
    assert r.status_code == 200 and len(removed) == 2
    assert front(con, ids["front2"])["date_text"] == "summer 1987"
    bad = client.post(f"/api/backs/{ids['back2']}/date", json={"date": "the year of the flood"}, headers=APP)
    assert bad.status_code == 400
    # unticked: a blank back with its photo's own date kept stays, off the list, and its photo is as it was
    r = client.post(f"/api/backs/{ids['back3']}/date", json={"date": "Nov 20, 2026"}, headers=APP)
    assert r.json()["message"] == "Its photo stays dated Nov 20, 2026." and len(removed) == 2
    assert tuple(front(con, ids["front3"]))[:3] == (SCANNED, "exif", None)
    assert checked(con, ids["back3"]) == (None, "right") and photo_backs.counts(con)["blank"] == 0
    assert client.post(f"/api/backs/{ids['front1']}/date", json={"date": "1977"}, headers=APP).status_code == 404


def test_a_date_applied_is_undone_after_it_was_written(con, cfg, monkeypatch):
    """The worker writes the date given into the photo's file a few minutes later: nobody has changed it, so it can
    still be undone, and the file is given the date from before too."""
    ids = read_three(con, cfg)
    written = []
    monkeypatch.setattr(writeback, "exiftool", lambda: "exiftool")
    monkeypatch.setattr(writeback, "why_not", lambda *a, **k: None)
    monkeypatch.setattr(writeback, "write_date", lambda con, cfg, image_id: written.append(
        (image_id, con.execute("SELECT date_text FROM image WHERE id = ?", (image_id,)).fetchone()[0])))
    photo_backs.write_waiting(con, cfg)
    client = TestClient(webapp.create_app(cfg), client=LAN)
    undo = client.post(f"/api/backs/{ids['back1']}/date", json={"date": "1988"}, headers=APP).json()["undo"]
    written.clear()
    photo_backs.write_waiting(con, cfg)
    assert (ids["front1"], "1988") in written
    assert client.post(f"/api/changes/{undo}/undo", headers=APP).status_code == 200
    assert front(con, ids["front1"])["date_text"] == "Feb 19, 1977"
    written.clear()
    photo_backs.write_waiting(con, cfg)
    assert (ids["front1"], "Feb 19, 1977") in written


def test_ignore_the_date_read(con, cfg, monkeypatch):
    """The date read on the back is wrong and the photo's own date is right: the fronts the back dated get their own
    date back, a front dated by hand keeps its date, and the back goes when Remove the back is ticked."""
    ids = read_three(con, cfg)
    removed = removals(monkeypatch)
    con.execute("""UPDATE image SET taken_at = '1979-06-01T00:00:00', date_text = 'June 1979' WHERE id = ?""",
                (ids["plain1"],))  # the first of its fronts, dated by hand
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/cleanup/backs").text
    assert 'name="ignore" value="true" data-when="remove"' in page and ">Ignore date read and remove back</button>" in page
    blank = client.get("/cleanup/backs", params={"show": "blank"}).text
    assert 'name="ignore"' not in blank  # no date read: nothing to ignore
    more = client.get("/cleanup/backs", params={"show": "more"}).text
    assert ">Ignore date read</button>" in more
    # as the form sends it: the box's date along, but the button pressed says to ignore it
    r = client.post(f"/api/backs/{ids['back1']}/date", json={"date": "Feb 19, 1977", "ignore": "true", "remove": "on"},
                    headers=APP)
    assert r.json()["message"] == ("The date read on the back is ignored: its photo is dated June 1979. "
                                   "The back is in the Removed folder.")
    assert removed == [[ids["back1"]]] and checked(con, ids["back1"]) == (None, "fixed")
    assert front(con, ids["plain1"])["date_text"] == "June 1979"
    assert tuple(front(con, ids["front1"]))[:3] == (SCANNED, "exif", None)
    # undone: the date read is back, on the front it dated
    changes.undo(con, r.json()["undo"])
    assert front(con, ids["front1"])["date_text"] == "Feb 19, 1977" and checked(con, ids["back1"]) == ("Feb 19, 1977", None)


def test_the_photos_own_date_beside_the_backs(con, cfg):
    ids = read_three(con, cfg)
    page = TestClient(webapp.create_app(cfg), client=LAN).get("/cleanup/backs").text
    assert "The photo is dated Feb 19, 1977 from this back; its own date is Nov 20, 2026." in page


def test_a_date_applied_over_one_set_by_hand(con, cfg, monkeypatch):
    """The AI's reading never dates over a person's date, but someone applying one on the page does: they have the
    photo in front of them. An empty box says the back has no date: only the fronts it dated get their own back."""
    ids = read_three(con, cfg)
    removals(monkeypatch)
    con.execute("""UPDATE image SET taken_at = '1979-06-01T00:00:00', date_text = 'June 1979' WHERE id = ?""",
                (ids["plain1"],))  # the first of its fronts, whose date the page shows
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/cleanup/backs").text
    assert "The photo was dated June 1979 by hand." in page and 'value="Feb 19, 1977"' in page
    r = client.post(f"/api/backs/{ids['back1']}/date", json={"date": ""}, headers=APP)
    assert r.json()["message"] == "Its photo has its own date again."
    assert front(con, ids["plain1"])["date_text"] == "June 1979"
    assert tuple(front(con, ids["front1"]))[:3] == (SCANNED, "exif", None)
    changes.undo(con, r.json()["undo"])
    con.execute("UPDATE photo_back SET to_write = NULL")  # written into their files already
    con.commit()
    r = client.post(f"/api/backs/{ids['back1']}/date", json={"date": "Feb 19, 1977"}, headers=APP)
    assert r.json()["message"] == "Dated its photo Feb 19, 1977."
    assert front(con, ids["front1"])["date_text"] == front(con, ids["plain1"])["date_text"] == "Feb 19, 1977"
    # only the one dated otherwise is written into again
    assert [r[0] for r in con.execute("SELECT front_id FROM photo_back WHERE to_write IS NOT NULL")] == [ids["plain1"]]


def test_settings_switch_them_on(con, cfg):
    client = TestClient(webapp.create_app(cfg), client=LAN)
    assert 'name="photo_backs"' in client.get("/settings").text
    assert client.post("/api/settings", json={"photo_backs": True}, headers=APP).status_code == 200
    assert settings.current(con, cfg).photo_backs is True
    assert retry.STAGES[photo_backs.STAGE] and retry.STAGES[photo_backs.WRITE_STAGE]


def test_a_back_is_hidden_with_its_front(con, cfg):
    """Hiding a print from family members (each scan of its front) hides its back too, though a member sees the back
    in its own right."""
    ids = read_three(con, cfg)
    ruth = con.execute("INSERT INTO person(name) VALUES ('Ruth Miller')").lastrowid
    con.executemany("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-01-01')",
                    [(ids[k], ruth) for k in ("front1", "plain1", "back1")])
    admin, member = (fx.account(con, person, email, role) for person, email, role in
                     ((None, "sam@example.com", "admin"), (ruth, "ruth@example.com", "member")))
    settings.save(con, cfg, {"accounts_enabled": True})
    client = TestClient(webapp.create_app(cfg), client=LAN)
    client.cookies.set(accounts.COOKIE, accounts.new_session(con, admin["id"], 30))
    hide = lambda name: client.post(f"/api/images/{ids[name]}/hidden", json={"hidden": True}, headers=APP)  # noqa: E731
    sees = lambda: {k for k in ("front1", "plain1", "back1") if ids[k] in access.compute(con, member).images}  # noqa: E731
    assert sees() == {"front1", "plain1", "back1"}
    hide("front1")
    assert sees() == {"plain1", "back1"}  # the print as scanned is still theirs to see
    hide("plain1")
    assert sees() == set()


def test_backs_arent_taken_for_papers(con, cfg):
    """The describing AI calls a back a document: it isn't asked about as a historical paper, nor a scan to date."""
    ids = prints(con)
    for i in (ids["back1"], ids["alone"]):
        con.execute("""INSERT INTO analysis(image_id, model, prompt_version, created_at, photo_type, raw_json)
                       VALUES (?, 'm', 1, '2026-11-21T10:00:00', ?, '{}')""", (i, paper_reading.DOCUMENT))
    con.commit()
    assert ids["back1"] in paper_reading.candidates(con)  # before it is known for a back
    photo_backs.find(con)
    assert paper_reading.candidates(con) == [ids["alone"]]
    assert ids["back1"] not in {d["id"] for d in scan_dates.scans(con)["documents"]}
