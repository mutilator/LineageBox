"""The backs of prints scanned front and back (Settings → Folders → Backs of prints; Cleanup → Backs of prints,
admins).

An Epson FastFoto scans both sides of each print in one pass and saves them side by side: the front as Name_0001.jpg
(as scanned, when the originals are kept) and Name_0001_a.jpg (touched up), the back as Name_0001_b.jpg, as JPEG or
TIFF. The back often has the day the photo was taken written on it, by hand ("2-19-77", "11-89", "4th of July wk
1989") or printed by the photo lab (an APS print's "01/APR/1 03:21"), while the scans are dated the day they were
scanned. Off until an admin turns it on: elsewhere, two photos named _a and _b need not be a front and its back.

1. find(): each _b file and the front files beside it by name, in the folder they came from (catalog.ORIGIN: a
   reorganization moves a front dated by its back away from its back).
2. look_waiting(): what is on each back, from its preview, without the AI. A back is almost all bare paper (PAPER; on the
   71 real backs this was made with, 0.984 to 0.996): anything less is a photo of its own, never taken for a back.
   The writing is found by its ink: darker than the paper, and not the paper maker's tan print, nor the edge of the
   print or its shadow (long straight lines), nor specks of dust (pieces with little ink, away from the rest).
3. read(): the writing, cut out, is asked about turned each way it may be up (a print is turned over either way, so
   the writing is as often upside down as not; sideways along an edge, the two quarter turns). The AI copies what is
   written by hand, what a machine printed, and the date, and says whether it reads the right way up. The turn whose
   date can be read is kept, written as the family writes dates (events.day_first) before one that reads only the
   other way round, then the one the AI was surest is upright. A back with nothing written isn't asked about.
4. apply(): the date is given to its fronts as a date set by hand would be (the family wrote it), unless someone
   dated a front by hand already: a person's word wins. It goes into the fronts' files too (write_waiting): the
   worker only reads the photo folders in Docker, so there the copies service writes them, as it writes sidecars. A
   date taken back later (it was read wrong) is taken out of the file again.
5. Cleanup → Backs of prints (routes/photo_backs.py): each back's date box starts with the date read on it, or else its
   photo's own, for someone to keep or change; Apply date gives it to the fronts (fix()), and the back goes to the
   Removed folder unless they untick it. A back with more on it (a name, a place, "1st grade") is always kept. What
   a back says stays with its fronts either way, for their pages.

Measured 2026-12-04 on 71 real FastFoto backs read by eye (handwritten month-day-year dates the right way up, upside
down and sideways, a month and year, a year, a school year beside "1st", "4th of July wk 1989"; eight APS prints with
the lab's date; one with only the lab's numbers), as the reading model: qwen3.5:4b and 9b read 69 dates right, in 1.1
and 1.4 s a back, and told which backs have more than a date on them all but once (4b) and every time (9b); gemma3:4b
and 12b 64; ministral-3 58, in 2.3 s; qwen3.8:27b 57 of the 58 it was asked about, in 15 s (half of it on the
processor, on a 12 GB card). What they got wrong was mostly
handwriting misread (a 6 for an 8, 81 for 86) and a lab's faint print, seldom which way up it was. Shown the writing
cut out, not the whole back: it is small on a big bare card. Asked without examples of dates: with them, the AI wrote
their years for others it couldn't read (86 as 78).
"""
import difflib
import io
import json
import math
import re
import sqlite3
from datetime import date

import numpy as np
from PIL import Image

from lineagebox import access, clock, dates, errors, events, retry
from lineagebox.catalog import ORIGIN, VISIBLE

VERSION = 2          # of looking, the question and how dates are read: a new one does every back not checked again...
ASKED = 1            # ...the words of those looked at since this one are kept: only their date is read again
STAGE = "backs"      # retry.py: backs the AI couldn't read just now
WRITE_STAGE = "back dates"  # retry.py: fronts whose file couldn't take their date just now
retry.STAGES[STAGE] = "backs of prints to read"
retry.STAGES[WRITE_STAGE] = "photos to write the date from their back into"
BACK_NAME = re.compile(r"^(?P<stem>.+)_b(?P<ext>\.(?:jpe?g|tiff?))$", re.I)  # Name_0001_b.jpg
FRONT_EXTENSIONS = (".jpg", ".jpeg", ".tif", ".tiff")
SCANNERS = 1995      # the year of the first EXIF standard: no scan is older
# Looking at a back (writing(), from look_waiting() and read()), on its preview
PAPER = 0.9          # the share of a back that is bare paper, at least
INK = 200            # darker than this (of 255) is ink, or the print's edge...
WARM = -18           # ...unless much redder than blue: the paper maker's tan print (Kodak's, measured -40 to -50)
LINE = 0.04          # a straight run of ink this long (of the longest side) is the print's edge or its shadow
SPECK = 6            # pixels: smaller bits of ink are dust
JOIN = 0.012         # strokes this near (of the longest side) are one word
NEAR = 0.06          # words this near are one piece of writing...
SHARE = 0.25         # ...and other pieces count when they have this share of the most inked piece's ink
LEAST_INK = 0.00005  # a word with less ink than this share of the back is a mark, not writing
MARGIN = 0.015       # around the writing cut out (of the longest side)
# Asking the AI
LEAST = 768          # px: the writing cut out is made at least this big, longest side
WIDE = 5             # a line this many times wider than tall is cut at its widest gap and its halves stacked: the
                     # AI read a lab's small print right only that way
SURE_UP = 0.9        # the first turn is enough when the AI is this sure it reads the right way up, with a date read
MOST_TOKENS = 400
SYSTEM = """You read what is written on the back of a printed photo, from a scan of the back cut to its writing.
- upright: true when the writing is the right way up to read; false when it is upside down or on its side.
- handwritten: every word and number written by hand, copied exactly as written; "" when nothing is.
- printed: every word and number printed by a machine (a photo lab's codes, numbers and date, the paper maker's
  name), copied exactly; "" when nothing is.
- date: the date the photo was taken, copied exactly as it is written or printed; "" when there is none."""
SCHEMA = {"type": "object", "required": ["upright", "handwritten", "printed", "date"],
          "properties": {"upright": {"type": "boolean"}, "handwritten": {"type": "string"},
                         "printed": {"type": "string"}, "date": {"type": "string"}}}


class Problem(errors.Problem):
    """A back that couldn't be looked at or read just now: the message says why, for the person who asked."""


class Away(Problem):
    """The AI isn't answering."""
    status = 503


# ---- fronts and backs ----------------------------------------------------------------------------------------------

def find(con: sqlite3.Connection) -> int:
    """Pair each back (Name_0001_b.jpg) with its fronts beside it (Name_0001_a.jpg, Name_0001.jpg), in the folder they
    came from. A back found not to be one (look_waiting()) is left out. Returns how many fronts were paired anew."""
    backs = con.execute(f"""
        SELECT f.image_id, f.path, {ORIGIN} AS folder FROM file f JOIN image i ON i.id = f.image_id
        WHERE NOT f.missing AND i.media = 'photo' AND lower(f.path) LIKE '%\\_b.%' ESCAPE '\\'
          AND NOT EXISTS (SELECT 1 FROM back_reading r WHERE r.image_id = i.id AND r.paper < :paper)""",
                        {"paper": PAPER}).fetchall()
    wanted: dict[tuple[int, str], int] = {}  # (folder, a front's name in lower case) -> its back
    for b in backs:
        if m := BACK_NAME.match(b["path"].rpartition("/")[2]):
            stem = m["stem"].lower()
            for ext in FRONT_EXTENSIONS:
                wanted[(b["folder"], f"{stem}_a{ext}")] = wanted[(b["folder"], f"{stem}{ext}")] = b["image_id"]
    if not wanted:
        return 0
    folders = sorted({k[0] for k in wanted})
    pairs = {}
    for f in con.execute(f"""SELECT f.image_id, f.path, {ORIGIN} AS folder FROM file f JOIN image i ON i.id = f.image_id
                             WHERE NOT f.missing AND i.media = 'photo'
                               AND {ORIGIN} IN (SELECT value FROM json_each(?))""", (json.dumps(folders),)):
        back = wanted.get((f["folder"], f["path"].rpartition("/")[2].lower()))
        if back is not None and back != f["image_id"]:
            pairs[f["image_id"]] = back
    now = clock.now()
    new = 0
    for front, back in pairs.items():
        new += con.execute("""INSERT INTO photo_back(front_id, back_id, found_at) VALUES (?, ?, ?)
                              ON CONFLICT(front_id) DO UPDATE SET back_id = excluded.back_id
                              WHERE back_id != excluded.back_id""", (front, back, now)).rowcount
    con.commit()
    return new


def fronts(con: sqlite3.Connection, back_id: int) -> list[sqlite3.Row]:
    """A back's fronts that are still in the photo folders, with their dates (and the automatic one kept beside a
    date set by hand or by the back)."""
    return con.execute(f"""
        SELECT i.id, i.sha256, i.taken_at, i.taken_at_source, i.date_text, i.date_from, i.date_to, i.auto_taken_at,
               i.auto_taken_at_source, p.dated, p.to_write,
               (SELECT f.path FROM file f WHERE f.image_id = i.id AND NOT f.missing ORDER BY f.id LIMIT 1) AS path
        FROM photo_back p JOIN image i ON i.id = p.front_id
        WHERE p.back_id = ? AND {VISIBLE} ORDER BY path""", (back_id,)).fetchall()


def back_of(con: sqlite3.Connection, front_id: int, limited: bool = False) -> dict | None:
    """What a front's back says, for its page: {"back_id", "handwritten", "printed", "written", "date_text", "more",
    "on_share" (the back is still in the photo folders)}, or None when it has no back read. limited, on a member's
    connection: nor when an admin hid the back from the family and it isn't one they uploaded."""
    row = con.execute(f"""
        SELECT r.*, p.back_id, EXISTS (SELECT 1 FROM image i WHERE i.id = p.back_id AND {VISIBLE}) AS on_share
        FROM photo_back p JOIN back_reading r ON r.image_id = p.back_id
        WHERE p.front_id = ? AND r.paper >= ? AND (r.model IS NOT NULL OR r.box IS NULL)""",
                      (front_id, PAPER)).fetchone()
    if row is None or not (row["handwritten"] or row["printed"] or row["written"]):
        return None
    if limited and not row["on_share"]:  # a back only not shared with them goes on saying its words with the front
        hidden, args = access.hidden(con)
        if con.execute(f"SELECT ? IN ({hidden})", (row["back_id"], *args)).fetchone()[0]:
            return None
    return {k: row[k] for k in ("back_id", "handwritten", "printed", "written", "date_text", "more", "on_share")}


def reading(con: sqlite3.Connection, back_id: int) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM back_reading WHERE image_id = ?", (back_id,)).fetchone()


# ---- where the writing is ------------------------------------------------------------------------------------------

def writing(im: Image.Image) -> tuple[float, tuple[float, float, float, float] | None]:
    """How much of a picture of a back is bare paper, and where on it the writing is, as fractions of its width and
    height (x0, y0, x1, y1), or None when nothing is written on it."""
    from scipy import ndimage  # with scikit-learn

    a = np.asarray(im.convert("RGB"), dtype=np.int32)
    h, w = a.shape[:2]
    lum = (a[..., 0] * 299 + a[..., 1] * 587 + a[..., 2] * 114) // 1000
    warm = (a[..., 2] - a[..., 0]) < WARM
    paper = float(((lum > 225) | (warm & (lum > 140))).mean())
    ink = (lum < INK) & ~warm
    run = max(15, int(LINE * max(w, h)))
    lines = (ndimage.binary_opening(ink, structure=np.ones((1, run)))
             | ndimage.binary_opening(ink, structure=np.ones((run, 1))))
    ink &= ~ndimage.binary_dilation(lines, iterations=3)
    bits, n = ndimage.label(ink)
    if not n:
        return paper, None
    keep = np.zeros(n + 1, bool)
    keep[1:] = ndimage.sum(ink, bits, range(1, n + 1)) >= SPECK
    strokes = keep[bits]
    words, m = ndimage.label(ndimage.binary_dilation(strokes, structure=np.ones((3, 3)),
                                                     iterations=max(3, int(JOIN * max(w, h)))))
    inked = ndimage.sum(strokes, words, range(1, m + 1)) if m else []
    found = []  # [x0, y0, x1, y1, ink] of each word, by its strokes
    for i, (ys, xs) in enumerate(ndimage.find_objects(words) if m else [], 1):
        if inked[i - 1] < LEAST_INK * w * h:
            continue
        yy, xx = np.nonzero(strokes[ys, xs] & (words[ys, xs] == i))
        found.append((xs.start + xx.min(), ys.start + yy.min(), xs.start + xx.max() + 1, ys.start + yy.max() + 1,
                      float(inked[i - 1])))
    if not found:
        return paper, None
    pieces = _pieces(found, NEAR * max(w, h))
    most = max(sum(f[4] for f in p) for p in pieces)
    kept = [f for p in pieces if sum(f[4] for f in p) >= SHARE * most for f in p]
    x0, y0, x1, y1 = _around(kept)
    pad = MARGIN * max(w, h)
    return paper, (max(0.0, float(x0 - pad) / w), max(0.0, float(y0 - pad) / h), min(1.0, float(x1 + pad) / w),
                   min(1.0, float(y1 + pad) / h))


def _around(boxes) -> tuple:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _pieces(boxes: list, gap: float) -> list[list]:
    """Words within gap of each other, together."""
    pieces = [[b] for b in boxes]
    joined = True
    while joined:
        joined = False
        for i in range(len(pieces)):
            for j in range(i + 1, len(pieces)):
                a, b = _around(pieces[i]), _around(pieces[j])
                if max(max(a[0], b[0]) - min(a[2], b[2]), max(a[1], b[1]) - min(a[3], b[3])) <= gap:
                    pieces[i] += pieces.pop(j)
                    joined = True
                    break
            if joined:
                break
    return pieces


_TURN = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}


def cut_out(im: Image.Image, box, turn: int = 0) -> Image.Image:
    """The writing of a back's picture, turned this many degrees clockwise."""
    w, h = im.size
    crop = im.convert("RGB").crop((round(box[0] * w), round(box[1] * h), round(box[2] * w), round(box[3] * h)))
    return crop.transpose(_TURN[turn]) if turn else crop


def turns(box) -> tuple[int, int]:
    """The two ways the writing may be up: a line along the back's length the right way up or upside down; along its
    width (taller than wide), either quarter turn."""
    return (0, 180) if box[2] - box[0] >= box[3] - box[1] else (90, 270)


def for_the_ai(im: Image.Image) -> bytes:
    """The writing as the AI is shown it: a long line cut in two and stacked, small writing made bigger."""
    im = _stacked(im)
    if max(im.size) < LEAST:
        f = LEAST / max(im.size)
        im = im.resize((round(im.width * f), round(im.height * f)), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=90)
    return out.getvalue()


def _stacked(im: Image.Image) -> Image.Image:
    if im.width < WIDE * im.height:
        return im
    cols = (np.asarray(im.convert("L")) < INK).sum(0)
    at, best, run = im.width // 2, 0, 0
    for x in range(int(im.width * 0.2), int(im.width * 0.8)):  # the widest gap near the middle
        run = run + 1 if cols[x] == 0 else 0
        if run > best:
            best, at = run, x - run // 2
    a, b = im.crop((0, 0, at, im.height)), im.crop((at, 0, im.width, im.height))
    out = Image.new("RGB", (max(a.width, b.width), a.height + b.height + im.height // 2), "white")
    out.paste(a, (0, 0))
    out.paste(b, (0, a.height + im.height // 2))
    return _stacked(out)


# ---- the date written ----------------------------------------------------------------------------------------------

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_MON = r"((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*)\.?"  # a word that may be a month's: _month()
# the short months in other languages, which a slip of the pen isn't told from a name by
_ABROAD = {"marz", "marzo", "mars", "aprile", "mayo", "juni", "junio", "juli", "julio", "janvier", "janeiro", "febrero",
           "febbraio", "octubre"}
_LIKE_MONTH = 0.8  # how alike (difflib) a long month's name is to one misspelled: Feburary, Septmber, Novembre
# a holiday or season before a year, as dates.photo_date reads them
_NAMED = (r"((?:early |mid |late )?(?:spring|summer|fall|autumn|winter)|christmas(?: eve| day)?|xmas|easter(?: sunday)?|"
          r"thanksgiving|halloween|new years?(?: eve| day)?|(?:4th|fourth) (?:of )?july|valentines?(?: day)?|"
          r"independence day)")
# words that are part of a date as people write one on a print, beside the date itself: the week of it, about it. A
# month, season or holiday isn't one of them: away from the date read, June and April are as likely someone's name
_DATE_WORDS = {"of", "the", "wk", "week", "about", "abt", "circa", "ca", "approx", "around", "early", "mid", "late",
               "day"}
MOST_YEARS = 10  # a date in words ("between 1962 and 1965", "1950s") longer than this is a life's span, not a photo's


def _year(y: str, latest: date, month: int = 1, day: int = 1) -> int:
    """A year as written: two digits are the latest such year whose month and day aren't after latest (the day it was
    scanned)."""
    n = int(y)
    if len(y) > 2:
        return n
    y4 = latest.year // 100 * 100 + n
    return y4 if (y4, month, day) <= (latest.year, latest.month, latest.day) else y4 - 100


def _month(word: str) -> int | None:
    """The month a word starting like one is: its name, whole or cut short, misspelled or in a language that writes it
    nearly the same; None for another word. Mary 1962 isn't March 1962, nor Augusta 1962 August."""
    n = next(n for n, month in enumerate(_MONTHS, 1) if month.startswith(word[:3]))
    whole = _MONTHS[n - 1]
    if len(word) == 3 or word in (whole, "sept") or word in _ABROAD:
        return n
    if whole in ("march", "may", "june", "july") or len(word) > len(whole) + (whole != "august"):
        return None
    return n if difflib.SequenceMatcher(None, word, whole).ratio() >= _LIKE_MONTH else None


def _a_year(y: str, marked: bool) -> bool:
    """Whether the number after a month is a year: 1987, 63, 05, or marked as one ('12). June 12, Dec 25 and 5-24 are
    as likely a day with no year written, which can't date a photo."""
    return len(y) > 2 or marked or y[0] == "0" or int(y) > 31


def read_date(written: str, latest: date, day_first: bool = False, south: bool = False,
              printed: bool = False) -> tuple[dates.Span | None, bool]:
    """The date a back says, as written there ("2-19-77", "11-89", "1987", "1989-90", "4th of July wk 1989",
    "01/APR/1 03:21", "MAY/01", "2004/07/12", or as the date box takes one, "about 1950"): (its span, or None; whether
    it reads as the family writes dates, day_first, rather than only the other way round). Never after latest, the day
    the back was scanned; south: seasons are the southern hemisphere's; printed: a machine printed it, whose other
    numbers are read as a date only in the forms labs print one."""
    t = " ".join(str(written or "").lower().replace("’", "'").split())
    t = re.sub(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b,?|\bdate[d:]?\s*", " ", t)
    t = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?", " ", t)  # a lab's time
    t = re.sub(r"'([3-9]0s)\b", r"19\1", t)  # the '50s
    t = re.sub(r"\b(\d{3}0)'s\b", r"\1s", t)  # the 1950's
    t, marked = re.subn(r"'(\d\d)\b", r"\1", t)  # '87
    t = re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b(?! (?:of )?july)", r"\1", t)  # June 3rd; but the 4th of July
    t = " ".join(t.split()).strip(" ,.;()")
    about = bool(re.search(r"\b(?:wk|week)\b", t)) or t.endswith("?")  # 1950?
    t = t.rstrip(" ?")
    t = " ".join(re.sub(r"\b(?:wk|week)(?: of)?\b", " ", t).split())
    said, in_order = _said(t, latest, day_first, bool(marked), printed)
    if said is None:
        if printed:
            return None, False
        said, in_order = t, True  # as the date box reads one: about 1950, the 1950s, summer of 1987
    try:
        span = dates.photo_date(f"about {said}" if about else said, south, day_first)
    except dates.Problem:
        return None, False
    if span is None or span.first > latest or span.last.year - span.first.year > MOST_YEARS:
        return None, False
    return span, in_order


def find_date(text: str, latest: date, day_first: bool = False, south: bool = False,
              printed: bool = False) -> tuple[dates.Span | None, bool, str]:
    """A date among other words ("1st 1989-90"): read_date() of the longest run of them that is one. Returns (its
    span, whether in the family's order, the words), or (None, False, "")."""
    words = text.split()
    for n in range(min(len(words), 6), 0, -1):
        for i in range(len(words) - n + 1):
            part = " ".join(words[i:i + n])
            if n > 1 and _not_its_date(words, i, part):
                continue
            span, in_order = read_date(part, latest, day_first, south, printed)
            if span is not None:
                return span, in_order, part
    return None, False, ""


def _not_its_date(words: list[str], i: int, part: str) -> bool:
    """Whether words that would read as one date are more likely a year beside something else: San Diego, CA 1950 (the
    state, not about 1950), 1962 June and Bob, June 1950 12 kids."""
    if words[i].rstrip(".") in ("C", "CA") or i > 0 and words[i].rstrip(".") == "Ca":
        return True
    m = re.search(rf"\b(?:1[89]|20)\d\d,?\s+(?:\d{{1,2}}\b|{_MON})", part.lower())
    return bool(m and (m[1] is None or _month(m[1])))


def _said(t: str, latest: date, day_first: bool, marked: bool, printed: bool) -> tuple[str | None, bool]:
    """What the date box should read for a date as written, and whether it reads in the family's order. marked: its
    two-digit year had an apostrophe ('87)."""
    def day_of(y: str, month: int, day: int, in_order: bool = True) -> tuple[str | None, bool]:
        try:
            return date(_year(y, latest, month, day), month, day).isoformat(), in_order
        except ValueError:
            return None, False

    def month_of(y: str, month: int, lab: bool = False) -> tuple[str | None, bool]:
        if not 1 <= month <= 12 or not (lab or _a_year(y, marked)):
            return None, False
        return f"{_MONTHS[month - 1]} {_year(y, latest, month)}", True

    if m := re.fullmatch(r"(\d{4})\s*[-/.]\s*(\d{1,2})\s*[-/.]\s*(\d{1,2})", t):  # 1987-08-14, 2004/07/12
        return day_of(m[1], int(m[2]), int(m[3]))
    if m := re.fullmatch(r"(\d{4})\s*[-/]\s*(\d{2}|\d{4})", t):  # a school year: 1989-90, 1999-00
        a, b = int(m[1]), int(m[2]) if len(m[2]) == 4 else int(m[1][:2] + m[2])
        b += 100 * (b < a and len(m[2]) == 2)
        if b == a + 1:
            return f"between {a} and {b}", True
        return month_of(m[1], int(m[2])) if len(m[2]) == 2 and not printed else (None, False)  # 1989-10
    if m := re.fullmatch(r"(\d{1,2})(\s*[-/.]\s*|\s)(\d{1,2})(\s*[-/.]\s*|\s)(\d{2}|\d{4})", t):  # 2-19-77
        if not m[2].strip() and (m[4].strip() or printed or not _a_year(m[5], marked)):
            return None, False  # 2 19 77 is a date by hand, but 5 7 10 may be any numbers, and "1st 11-89" a grade's
        if m[2].strip() and not m[4].strip() and (printed or len(m[1]) + len(m[3]) < 3):
            return None, False  # 2-19 77 is a date too, but 1/2 1962 may be half of something
        a, b = int(m[1]), int(m[3])
        month, day = (b, a) if day_first else (a, b)
        in_order = True
        if month > 12 >= day:  # only the other way round
            month, day, in_order = day, month, False
        return day_of(m[5], month, day, in_order)
    if m := re.fullmatch(r"(\d{1,2})\s*[-/.]\s*(\d{2}|\d{4})", t):  # 11-89
        return month_of(m[2], int(m[1]))
    if re.fullmatch(r"1[89]\d\d|20\d\d", t):
        return t, True
    if marked and re.fullmatch(r"\d\d", t):  # '87
        return str(_year(t, latest)), True
    if (m := re.fullmatch(rf"(\d{{1,2}})\s*[-/. ]\s*{_MON}\s*[-/. ,]\s*(\d{{1,4}})", t)) and (month := _month(m[2])):
        return day_of(m[3].zfill(2), month, int(m[1]))  # 01/APR/1, 3 June 1952
    if (m := re.fullmatch(rf"{_MON}\s*[-/. ]\s*(\d{{1,2}})\s*[-/. ,]\s*(\d{{2}}|\d{{4}})", t)) and (
            month := _month(m[1])):  # June 3, 1952
        if printed and "/" in t and not re.search(r"\d\s*/\s*\d", t):  # MAY/10 12: a lab's date beside a number
            return None, False
        return day_of(m[3], month, int(m[2]))
    if (m := re.fullmatch(rf"{_MON}\s*[-/. ,]\s*(\d{{2}}|\d{{4}})", t)) and (month := _month(m[1])):
        return month_of(m[2], month, printed and "/" in t)  # MAY/01, June 1987; a lab's MAY/10 is the month and year
    if m := re.fullmatch(rf"{_NAMED}\s*,?\s*(\d{{2}}|\d{{4}})", t):  # 4th of July 1989, summer 87
        return f"{m[1]} {_year(m[2], latest)}", True
    return None, False


def more_than_a_date(handwritten: str, written: str) -> bool:
    """Whether words are written by hand, in any script, besides the date read there (written; "" when none was): a
    name, a place, "1st" (grade). Beside a date, numbers alone and the words of a date ("4th of July wk") are not; with
    no date read, whatever is written is."""
    words = re.findall(r"[^\W_]+", handwritten.lower())
    if not written:
        return bool(words)
    date_words = _DATE_WORDS.union(re.findall(r"[^\W_]+", written.lower()))
    return any(word not in date_words and re.search(r"[^\W\d_]", word) for word in words)


# ---- reading a back ------------------------------------------------------------------------------------------------

def scanned_on(con: sqlite3.Connection, back_id: int) -> date:
    """The day a back was scanned, which its date can't be after: the scanner's own date in the file, else the day the
    file was last saved (as it came in, before any copy that lost it), else today. A folder's date or a file name's is
    about when the print was taken (1985/Photo_0001_b.jpg), as is a date from before SCANNERS, which someone gave the
    file."""
    row = con.execute("""SELECT CASE WHEN taken_at_source IN ('exif', 'camera', 'mtime') THEN taken_at
                                     WHEN taken_at_source = 'user'
                                          AND auto_taken_at_source IN ('exif', 'camera', 'mtime')
                                     THEN auto_taken_at END,
                                (SELECT max(f.mtime) FROM file f WHERE f.image_id = i.id AND NOT f.missing)
                         FROM image i WHERE i.id = ?""", (back_id,)).fetchone()
    for day in (row[0], dates.from_mtime(row[1]) if row[1] else None) if row else ():
        if day and int(day[:4]) >= SCANNERS:
            return min(date.fromisoformat(day[:10]), date.today())
    return date.today()


def read(con: sqlite3.Connection, cfg, back_id: int, client=None) -> sqlite3.Row:
    """Look at a back and, with client, have the AI read what is written on it; keep what was found, and give its
    date to its fronts (apply()). Without client only where the writing is is kept, for the AI to read later (a back
    with nothing written, or not a back at all, is settled without it). Returns its reading. Raises Problem when it
    can't be looked at or read just now, Away when the AI isn't answering."""
    import httpx

    from lineagebox.llm import CutOff, OllamaError

    row = con.execute("SELECT sha256 FROM image WHERE id = ?", (back_id,)).fetchone()
    if row is None:
        raise Problem("No such photo.")
    try:
        with Image.open(cfg.preview_path(row["sha256"])) as im:
            im.load()
    except OSError:
        raise Problem("Its preview isn't made yet: the worker makes it on its next pass.") from None
    paper, box = writing(im)
    found = {"model": None, "turn": 0, "handwritten": "", "printed": "", "written": "", "date_text": None,
             "more": 0, "sure": None}
    if paper >= PAPER and box is not None and client is not None:
        latest, day_first, south = scanned_on(con, back_id), events.day_first(con), dates.south(con)
        tries = []
        for turn in turns(box):
            try:
                answer, usage = client.chat_json(SYSTEM, "What is written on it?", SCHEMA,
                                                 images=[for_the_ai(cut_out(im, box, turn))], temperature=0.0,
                                                 max_tokens=MOST_TOKENS, logprobs=1)
            except (CutOff, ValueError):
                raise Problem("The AI's answer didn't make sense.") from None
            except OllamaError as e:
                raise Problem(f"The AI couldn't read it: {e}") from None
            except httpx.HTTPError as e:
                raise Away(f"The AI isn't answering ({type(e).__name__}). Is the computer it runs on switched "
                           "on?") from None
            tries.append(_answer(turn, answer, usage.tokens, latest, day_first, south))
            if tries[0]["rank"][:2] == (True, True) and tries[0]["up"] >= SURE_UP:
                break  # the right way up, and its date reads: the other way up won't read better
        best = max(tries, key=lambda t: t["rank"])
        found = {k: best[k] for k in found if k != "model"} | {"model": client.model}
    con.execute("""INSERT INTO back_reading(image_id, model, version, read_at, paper, box, turn, handwritten,
                                            printed, written, date_text, more, sure)
                   VALUES (:id, :model, :version, :now, :paper, :box, :turn, :handwritten, :printed, :written,
                           :date_text, :more, :sure)
                   ON CONFLICT(image_id) DO UPDATE SET
                     model = excluded.model, version = excluded.version, read_at = excluded.read_at,
                     paper = excluded.paper, box = excluded.box, turn = excluded.turn,
                     handwritten = excluded.handwritten, printed = excluded.printed, written = excluded.written,
                     date_text = excluded.date_text, more = excluded.more, sure = excluded.sure""",
                found | {"id": back_id, "version": VERSION, "now": clock.now(), "paper": round(paper, 4),
                         "box": json.dumps([round(v, 4) for v in box]) if box else None})
    if paper < PAPER:  # a photo of its own, named like a back
        con.execute("DELETE FROM photo_back WHERE back_id = ?", (back_id,))
    retry.done(con, STAGE, [back_id])
    con.commit()
    if found["model"] is not None or box is None:
        apply(con, back_id)
    return reading(con, back_id)


def _words_again(con: sqlite3.Connection, back_id: int) -> bool:
    """The date of a back read under an earlier VERSION, read again from the words kept of it, without the AI, and
    given to its fronts (apply()). A date that still reads the same as it was written stays as it is, unless more of
    it can be read now (June 3, 1985, not just 1985): only one read wrong, or not at all, is read anew. Returns False
    when the back has to be looked at (again)."""
    r = reading(con, back_id)
    if r is None or r["version"] < ASKED:
        return False
    if r["model"] is None:  # nothing written on it, or the AI is still to read it
        con.execute("UPDATE back_reading SET version = ? WHERE image_id = ?", (VERSION, back_id))
        con.commit()
        return True
    latest, day_first, south = scanned_on(con, back_id), events.day_first(con), dates.south(con)
    s = said_on({"handwritten": r["handwritten"], "printed": r["printed"], "date": r["written"]},
                latest, day_first, south)
    was = r["date_text"] and _read_asked(r["written"], r["handwritten"], r["printed"], latest, day_first, south)[0]
    if was and was.text == r["date_text"] and not (s["span"] and _within(s["span"], was)):
        con.execute("UPDATE back_reading SET more = ?, version = ? WHERE image_id = ?",
                    (int(more_than_a_date(r["handwritten"], r["written"])), VERSION, back_id))
        con.commit()
        return True
    con.execute("""UPDATE back_reading SET written = ?, date_text = ?, more = ?, sure = ?, version = ?
                   WHERE image_id = ?""", (s["written"], s["span"].text if s["span"] else None, s["more"],
                                           r["sure"] if s["span"] and s["asked"] else None, VERSION, back_id))
    con.commit()
    apply(con, back_id)
    return True


def _read_asked(written: str, hand: str, printed: str, latest: date, day_first: bool,
                south: bool) -> tuple[dates.Span | None, bool]:
    """read_date() of what was copied as the date, by hand or (when only the printed words have it) by a machine."""
    span, in_order = read_date(written, latest, day_first, south)
    if span is None and written in printed and written not in hand:
        span, in_order = read_date(written, latest, day_first, south, printed=True)
    return span, in_order


def _within(a: dates.Span, b: dates.Span) -> bool:
    """Whether a date is one of another's, more exactly."""
    return b.first <= a.first and a.last <= b.last and a.last - a.first < b.last - b.first


def said_on(answer: dict, latest: date, day_first: bool = False, south: bool = False) -> dict:
    """What one answer says: the words written by hand and printed, the date as written ("written") and its span
    ("span", or None), whether it reads as the family writes dates ("in_order") and whether more than a date is written
    by hand ("more"). The AI often copies the whole date among the words written by hand and only its year as the date
    ("5-24-86", "1986"): the more exact one is taken."""
    hand = " ".join(str(answer.get("handwritten") or "").split())[:300]
    printed = " ".join(str(answer.get("printed") or "").split())[:300]
    written = asked = " ".join(str(answer.get("date") or "").split())[:80]
    span, in_order = _read_asked(written, hand, printed, latest, day_first, south) if written else (None, False)
    for text, lab in ((hand, False), (printed, True)):  # a date the AI left among the words alone, or more exactly
        found, order, words = find_date(text, latest, day_first, south, lab) if text else (None, False, "")
        if found is not None and (span is None or _within(found, span)):
            span, in_order, written = found, order, words
            break
        if span is not None:
            break
    return {"handwritten": hand, "printed": printed, "written": written, "span": span, "in_order": in_order,
            "asked": written == asked, "more": int(more_than_a_date(hand, written if span else ""))}


def _answer(turn: int, answer: dict, tokens: list, latest: date, day_first: bool, south: bool) -> dict:
    """One way up's answer, with what it says and how it ranks: a date that reads first, as the family writes dates
    first, then how sure the AI was that the writing read the right way up, and of its answer."""
    s = said_on(answer, latest, day_first, south)
    span = s["span"]
    up, mean = _upright(tokens), (sum(t.get("logprob", 0) for t in tokens) / len(tokens) if tokens else 0.0)
    return {"turn": turn, "handwritten": s["handwritten"], "printed": s["printed"], "written": s["written"],
            "date_text": span.text if span else None, "more": s["more"],
            "sure": _sureness(tokens, "date") if span and s["asked"] else None, "up": up,
            "rank": (span is not None, s["in_order"], up + math.exp(mean))}


def _upright(tokens: list) -> float:
    """How sure the AI was that the writing reads the right way up: 0.5 without its tokens."""
    for t in tokens:
        word = t.get("token", "").strip()
        if word in ("true", "false"):
            p = math.exp(t.get("logprob", 0))
            return p if word == "true" else 1 - p
    return 0.5


def _sureness(tokens: list, key: str) -> float | None:
    """How likely the least likely letter or digit of the answer's value of key was to the AI."""
    content, starts = "", []
    for t in tokens:
        starts.append(len(content))
        content += t.get("token", "")
    m = re.search(rf'"{key}"\s*:\s*"((?:[^"\\]|\\.)*)"', content)
    if not m or not tokens:
        return None
    least = [math.exp(t.get("logprob", 0)) for t, at in zip(tokens, starts)
             if at < m.end(1) and at + len(t.get("token", "")) > m.start(1) and re.search(r"\w", t.get("token", ""))]
    return round(min(least), 3) if least else None


def apply(con: sqlite3.Connection, back_id: int) -> int:
    """Give a back's date to its fronts, as a date set by hand (the family wrote it): never to a front dated by hand
    by someone, or put back to its own date after its back dated it: their word wins; nor again when it has it. A front
    whose date came from an earlier reading of its back that now reads no date gets its own back. Each changed
    front's date is to be written into its file too. Returns how many fronts changed."""
    from lineagebox import tagging

    r = reading(con, back_id)
    said = r["date_text"] if r else None
    changed = 0
    for f in fronts(con, back_id):
        ours = f["dated"] is not None and f["taken_at_source"] == "user" and f["date_text"] == f["dated"]
        if not ours and (f["taken_at_source"] == "user" or f["dated"] is not None):
            continue  # dated by hand, or the back's date taken off it
        if said is None:
            if ours:
                tagging.set_date(con, [f["id"]], "")
                con.execute("UPDATE photo_back SET dated = NULL, to_write = NULL WHERE front_id = ?", (f["id"],))
                changed += 1
            continue
        if ours and f["dated"] == said:
            continue
        try:
            _, span = tagging.set_date(con, [f["id"]], said)
        except tagging.Problem:
            continue
        con.execute("UPDATE photo_back SET dated = ?, to_write = ? WHERE front_id = ?", (span.text, span.text, f["id"]))
        changed += 1
    con.commit()
    return changed


def fix(con: sqlite3.Connection, back_id: int, text: str) -> tuple[dates.Span | None, int]:
    """Someone checked a back and gave its photo's date (Cleanup → Backs of prints, its box starting with the date
    read on the back, or else the photo's own): its fronts get it, in the catalog and in their files, even over a date
    set by hand before (the person giving it has the photo in front of them), but not again when they have it already:
    a date kept as it was changes nothing. With no text the back says no date, and the fronts it dated get their own
    back. Part of the caller's write (changes.tracking). Returns (the date, how many fronts changed)."""
    from lineagebox import tagging

    span = dates.photo_date(text, dates.south(con), events.day_first(con))
    was = reading(con, back_id)
    changed = 0
    for f in fronts(con, back_id):
        if span is None:
            if f["dated"] is None or f["taken_at_source"] != "user" or f["date_text"] != f["dated"]:
                continue  # not dated by its back
            tagging.set_date(con, [f["id"]], "")
        elif dates.box_text(f["taken_at"], f["taken_at_source"], f["date_text"]) == span.text:
            continue  # dated so already
        else:
            tagging.set_date(con, [f["id"]], span.text)
        con.execute("UPDATE photo_back SET dated = ?, to_write = ? WHERE front_id = ?",
                    (span.text if span else None, span.text if span else None, f["id"]))
        changed += 1
    # what the back says: the date given, unless the photo's own was only kept, on a back with no date read
    said = span.text if span and (was["date_text"] or changed) else None if span is None else was["date_text"]
    con.execute("UPDATE back_reading SET date_text = ?, checked = ?, checked_at = ? WHERE image_id = ?",
                (said, "right" if said == was["date_text"] else "fixed", clock.now(), back_id))
    return span, changed


def look_waiting(con: sqlite3.Connection, cfg, stop=None) -> int:
    """Pair new backs with their fronts and look at those not looked at yet (or under an earlier VERSION), without the
    AI. A front found since its back was read (scanned again, or kept as scanned too) gets the back's date. Returns
    how many were looked at."""
    find(con)
    for (back_id,) in con.execute("""SELECT DISTINCT p.back_id FROM photo_back p JOIN image i ON i.id = p.front_id
                                     JOIN back_reading r ON r.image_id = p.back_id
                                     WHERE p.dated IS NULL AND i.taken_at_source != 'user' AND r.checked IS NULL
                                       AND r.date_text IS NOT NULL AND r.version = ?""", (VERSION,)).fetchall():
        apply(con, back_id)
    done = 0
    for back_id in waiting(con, None):
        if stop is not None and stop():
            break
        if _words_again(con, back_id):
            continue
        try:
            read(con, cfg, back_id)
            done += 1
        except Problem as e:
            retry.later(con, STAGE, back_id, str(e))
    return done


def read_waiting(con: sqlite3.Connection, cfg, client, stop=None) -> int:
    """The worker's pass: the AI reads each back with writing on it it hasn't read yet (with this model and
    question). A back it can't read waits to be tried again (retry.py); the AI away, or the model missing or unable
    to see, ends it. Returns how many were read."""
    if client.model_problem() is not None:
        return 0
    done = 0
    for back_id in waiting(con, client.model):
        if stop is not None and stop():
            break
        try:
            read(con, cfg, back_id, client)
            done += 1
        except Away:
            break
        except Problem as e:
            retry.later(con, STAGE, back_id, str(e))
    return done


def waiting(con: sqlite3.Connection, model: str | None) -> list[int]:
    """The backs still to look at (model None: new ones, and those looked at by an older VERSION), or for the AI to
    read (with model: those with writing on them it hasn't read). Never one someone checked; a back read by another
    model isn't read again (as papers aren't: Read it again does). Newest first."""
    left = ("r.image_id IS NULL OR r.checked IS NULL AND r.version < :version" if model is None else
            "r.checked IS NULL AND r.version = :version AND r.box IS NOT NULL AND r.paper >= :paper AND r.model IS NULL")
    return [r[0] for r in con.execute(f"""
        SELECT DISTINCT p.back_id FROM photo_back p JOIN image i ON i.id = p.back_id
        LEFT JOIN back_reading r ON r.image_id = p.back_id
        WHERE {VISIBLE} AND {retry.waiting(STAGE, 'p.back_id')} AND ({left})
        ORDER BY p.back_id DESC""", {"paper": PAPER, "version": VERSION})]


def write_waiting(con: sqlite3.Connection, cfg, stop=None) -> int:
    """Write the dates fronts were given by their backs into their files (EXIF and XMP, as Write into the file
    does). A front whose back's date was taken back since it was written (it was read wrong) gets its own date back in
    its file too, and that date again when taking it back was undone. One someone has dated otherwise since is left to
    them; one whose kind of file can't be written is dated in the catalog only. Waits for ExifTool to be there.
    Returns how many were written."""
    from lineagebox import writeback

    if not writeback.exiftool():
        return 0
    done = 0
    for r in con.execute(f"""
            SELECT p.front_id, p.to_write, p.written_at, p.dated FROM photo_back p JOIN image i ON i.id = p.front_id
            WHERE (p.to_write IS NOT NULL OR p.written_at IS NOT NULL AND i.taken_at_source != 'user'
                   OR p.written_at IS NULL AND i.taken_at_source = 'user' AND i.date_text = p.dated)
              AND {VISIBLE} AND {retry.waiting(WRITE_STAGE, 'p.front_id')}
            ORDER BY p.front_id""").fetchall():
        if stop is not None and stop():
            break
        image = con.execute("SELECT * FROM image WHERE id = ?", (r["front_id"],)).fetchone()
        own = r["written_at"] is not None and image["taken_at_source"] != "user"  # the back's date is only in its file
        if not own and (image["taken_at_source"] != "user" or image["date_text"] != (r["to_write"] or r["dated"])
                        or writeback.why_not(image)):
            if r["to_write"] is not None:
                con.execute("UPDATE photo_back SET to_write = NULL WHERE front_id = ?", (r["front_id"],))
                con.commit()
            continue
        try:
            (writeback.write_own_date if own else writeback.write_date)(con, cfg, r["front_id"])
        except writeback.Problem as e:
            retry.later(con, WRITE_STAGE, r["front_id"], str(e))
            continue
        con.execute("""UPDATE photo_back SET to_write = CASE WHEN to_write IS NOT ? THEN to_write END, written_at = ?
                       WHERE front_id = ?""", (r["to_write"], None if own else clock.now(), r["front_id"]))
        retry.done(con, WRITE_STAGE, [r["front_id"]])
        con.commit()
        done += 1
    return done


# ---- Cleanup → Backs of prints ---------------------------------------------------------------------------------------

SHOWS = ("dated", "more", "blank")
_SHOW = {  # which backs each list holds: read (or with nothing to read), not yet checked, still in the photo folders
    "dated": "r.date_text IS NOT NULL AND NOT r.more",       # nothing but a date: check it, then remove the back
    "more": "r.more",                                        # more written by hand than a date: kept
    "blank": "r.date_text IS NULL AND NOT r.more",           # nothing written by hand, or only a lab's numbers
}
_READ = (f"r.paper >= {PAPER} AND r.checked IS NULL AND (r.model IS NOT NULL OR r.box IS NULL) "
         "AND EXISTS (SELECT 1 FROM photo_back p WHERE p.back_id = r.image_id)")


def counts(con: sqlite3.Connection) -> dict:
    """How many backs each list holds, and how many are still to be read."""
    out = {show: con.execute(f"""SELECT count(*) FROM back_reading r JOIN image i ON i.id = r.image_id
                                 WHERE {_READ} AND {VISIBLE} AND {where}""").fetchone()[0]
           for show, where in _SHOW.items()}
    out["to_read"] = con.execute(f"""
        SELECT count(DISTINCT p.back_id) FROM photo_back p JOIN image i ON i.id = p.back_id
        LEFT JOIN back_reading r ON r.image_id = p.back_id
        WHERE {VISIBLE} AND (r.image_id IS NULL OR r.checked IS NULL AND r.paper >= {PAPER} AND r.box IS NOT NULL
                             AND r.model IS NULL)""").fetchone()[0]
    return out


def listed(con: sqlite3.Connection, show: str, limit: int, offset: int = 0) -> list[dict]:
    """A page of a list: each back, what it says, and its fronts."""
    rows = con.execute(f"""SELECT r.*, i.sha256 FROM back_reading r JOIN image i ON i.id = r.image_id
                           WHERE {_READ} AND {VISIBLE} AND {_SHOW[show]}
                           ORDER BY r.image_id LIMIT ? OFFSET ?""", (limit, offset)).fetchall()
    return [dict(r) | {"fronts": [dict(f) for f in fronts(con, r["image_id"])]} for r in rows]


# SQL: the photo i is a print's back (Suggested dates leaves backs to this)
IS_BACK = (f"(EXISTS (SELECT 1 FROM photo_back pb WHERE pb.back_id = i.id) "
           f"OR EXISTS (SELECT 1 FROM back_reading br WHERE br.image_id = i.id AND br.paper >= {PAPER}))")
