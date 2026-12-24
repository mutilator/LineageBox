"""Videos and recordings that were recorded as damaged, as having no speech or as having no chapters because the disk or
share they are on was away just then (or its folder couldn't be written, or the disk was full): ffmpeg said so in its
own words, and they were never tried again. What was recorded about them is forgotten, so they are read, listened to,
looked at for chapters and copied again. Nobody's edits are in any of it: there was nothing yet to correct. So are the
transcripts of those sent to an address where something other than the Whisper service answered."""
import sqlite3

ENDINGS = ("No such file or directory", "Input/output error", "Permission denied", "Host is down", "No route to host",
           "Stale file handle", "Transport endpoint is not connected", "Connection timed out", "No such device",
           "No such device or address", "Read-only file system", "No space left on device", "Disk quota exceeded")
NOT_WHISPER = ("HTTP 401", "HTTP 403", "HTTP 404", "HTTP 405")


def upgrade(con, cfg):
    for ending in (*ENDINGS, *NOT_WHISPER):
        heard = f'{{"error": "%{ending}", "segments": []}}'  # how speech.py keeps a sound it couldn't take out
        con.execute("DELETE FROM transcript WHERE model = '' AND edits IS NULL AND raw LIKE ?", (heard,))
        con.execute("""UPDATE story SET heard = NULL, segments = NULL, raw = NULL, model = NULL
                       WHERE model = '' AND raw LIKE ?""", (heard,))
        con.execute("DELETE FROM video_chapters WHERE error LIKE ?", (f"%{ending}",))
        con.execute("UPDATE image SET playable = 'needed' WHERE playable LIKE ?", (f"failed: %{ending}",))
        # as ingest does with files it is to read once more: their image goes, which has nothing in it but the error
        unread = """SELECT i.id FROM image i WHERE i.error LIKE ?
                    AND EXISTS (SELECT 1 FROM file f WHERE f.image_id = i.id AND NOT f.missing)"""
        for (image_id,) in con.execute(unread, (f"video: %{ending}",)).fetchall():
            con.execute("SAVEPOINT one_video")
            try:
                con.execute("UPDATE file SET image_id = NULL WHERE image_id = ?", (image_id,))
                con.execute("DELETE FROM image WHERE id = ?", (image_id,))
            except sqlite3.IntegrityError:  # someone is said to be in it all the same (an imported family tree can say
                con.execute("ROLLBACK TO one_video")  # so of a file it names): it stays as it is
            con.execute("RELEASE one_video")
    # the last thing ffmpeg says on a disk with no room at all; of some damaged videos too, which fail once more
    con.execute("""UPDATE image SET playable = 'needed'
                   WHERE playable LIKE 'failed: %Nothing was written into output file%'""")
