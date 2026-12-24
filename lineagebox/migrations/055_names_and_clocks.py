"""Three kinds of dates put right.

Photos and videos dated by a file name that goes to the thousandth of a second (IMG_20160811_182239123.jpg, a Pixel
phone's PXL_20190816_120102345.jpg) were dated the start of that day, as the time in it wasn't read: they take the time
their name says, and the worker finds them by it again. A date set by hand stays; the automatic one kept behind it is
put right.

A camera's wrong dates that go on to every later photo (camera_clock.py) stop where its clock was set right again:
camera_clock.right_at is the first date the camera wrote that the move would put in the future. Photos read before
this was kept, and so dated in the future, get the camera's own dates again.

Historical papers whose date couldn't be read as they write it ("Thursday, June 4th, 1931") were listed as undated:
they get the days it means. The words stay as they are.
"""
from datetime import datetime, timedelta

from lineagebox import dates, events

COLUMNS = ("taken_at", "auto_taken_at")
CAMERAS = "CASE taken_at_source WHEN 'user' THEN auto_taken_at_source ELSE taken_at_source END IN ('exif', 'camera')"


def upgrade(con, cfg):
    _names(con)
    _clocks(con)
    _papers(con)


def _names(con):
    for column in COLUMNS:
        for image_id, taken, path in con.execute(f"""
                SELECT i.id, i.{column}, f.path FROM image i JOIN file f ON f.image_id = i.id
                WHERE i.{column}_source = 'filename' AND i.{column} LIKE '%T00:00:00'
                ORDER BY f.missing DESC, f.id DESC""").fetchall():  # the first file still there comes last and stays
            said = dates.from_filename(path.rpartition("/")[2])
            if said and said != taken and abs(datetime.fromisoformat(said) - datetime.fromisoformat(taken)) \
                    < timedelta(days=2):  # a Pixel's name is in UTC: its local day may be the one before or after
                con.execute(f"UPDATE image SET {column} = ? WHERE id = ?", (said, image_id))
                con.execute("INSERT OR IGNORE INTO search_stale(image_id) VALUES (?)", (image_id,))


def _clocks(con):
    con.execute("ALTER TABLE camera_clock ADD COLUMN right_at TEXT")
    soon = (datetime.now() + timedelta(days=1)).isoformat(timespec="seconds")
    for stretch_id, camera, first in con.execute("""SELECT id, camera, first FROM camera_clock
                                                    WHERE last = '9999-12-31T23:59:59'""").fetchall():
        right_at = con.execute(f"""SELECT min(camera_taken_at) FROM image WHERE camera = ? AND camera_taken_at >= ?
                                   AND {CAMERAS}
                                   AND CASE taken_at_source WHEN 'user' THEN auto_taken_at ELSE taken_at END > ?""",
                               (camera, first, soon)).fetchone()[0]
        if right_at is None:
            continue
        con.execute("UPDATE camera_clock SET right_at = ? WHERE id = ?", (right_at, stretch_id))
        since = (camera, right_at)
        con.execute("""INSERT OR IGNORE INTO search_stale(image_id)
                       SELECT id FROM image WHERE camera = ? AND camera_taken_at >= ?""", since)
        con.execute(f"""UPDATE image SET
                          taken_at = CASE taken_at_source WHEN 'user' THEN taken_at ELSE camera_taken_at END,
                          auto_taken_at = CASE taken_at_source WHEN 'user' THEN camera_taken_at ELSE auto_taken_at END,
                          camera_taken_at = NULL
                        WHERE camera = ? AND camera_taken_at >= ? AND {CAMERAS}""", since)


def _papers(con):
    south, day_first = dates.south(con), events.day_first(con)
    for image_id, written in con.execute("""SELECT image_id, written FROM document
                                            WHERE written <> '' AND written_from IS NULL""").fetchall():
        try:
            span = dates.photo_date(written, south, day_first)
        except dates.Problem:
            continue
        if span:
            con.execute("UPDATE document SET written_from = ?, written_to = ? WHERE image_id = ?",
                        (span.first.isoformat(), span.last.isoformat(), image_id))
