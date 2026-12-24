"""Two repairs of what is stored.

Photos dated a day there never was, from a folder name with a slip in it ("Church picnic 6.31.15") or from the dates
of a folder and the one below it put together, keep the part of the date that can be so: June 2015, as a folder that
says only the month dates them. Such a date couldn't be shown, searched or described. Photos a folder dated a year no
photo is from ("Summer 85", read as the year 85) go back to their file's time, as in a folder that says no year. The
folders' own dates are put right the same way, and the photos searched by their dates again.

"gemma3:latest" becomes "gemma3" wherever a model's name is kept: they are one model to Ollama, and names are kept
without it (config.ollama_name), so what was made under the longer name would otherwise all be made again.
"""
import json
from datetime import date, datetime

COLUMNS = ("taken_at", "auto_taken_at")  # the second: the automatic date kept behind one set by hand
FIRST_YEAR = 1800  # as dates.MIN_YEAR
LATEST = ":latest"
# what an Ollama model made, or is to make, with its name beside it (transcript and story: Whisper's, not Ollama's)
MADE_BY = (("analysis", "model"), ("embedding", "model"), ("describe_request", "model"), ("scan_reading", "model"),
           ("back_reading", "model"), ("headcount", "model"), ("paper_page", "model"), ("paper_check", "model"),
           ("document", "card_model"))


def upgrade(con, cfg):
    _dates(con)
    _model_names(con)


def _model_names(con):
    # a photo described under both names keeps the newer description
    con.execute("""DELETE FROM analysis WHERE rowid IN (
                       SELECT CASE WHEN l.created_at > s.created_at THEN s.rowid ELSE l.rowid END
                       FROM analysis l JOIN analysis s ON s.image_id = l.image_id AND s.model || ? = l.model
                                                          AND s.prompt_version = l.prompt_version)""", (LATEST,))
    for table, column in MADE_BY:
        con.execute(f"UPDATE {table} SET {column} = substr({column}, 1, length({column}) - ?) WHERE {column} LIKE ?",
                    (len(LATEST), f"%{LATEST}"))
    for key in ("ollama_model", "ollama_embed_model", "ollama_read_model"):
        row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row and str(json.loads(row[0])).endswith(LATEST):
            con.execute("UPDATE settings SET value = ? WHERE key = ?",
                        (json.dumps(json.loads(row[0]).removesuffix(LATEST)), key))


def _dates(con):
    years = range(FIRST_YEAR, date.today().year + 1)
    for row in con.execute("SELECT id, year, month, day FROM folder WHERE coalesce(year, month) IS NOT NULL").fetchall():
        year = row[1] if row[1] in years else None
        month = row[2] if row[2] in range(1, 13) else None
        try:
            date(year or 2000, month, row[3])
            day = row[3]
        except (TypeError, ValueError):
            day = None
        if (year, month, day) != tuple(row)[1:]:
            con.execute("UPDATE folder SET year = ?, month = ?, day = ? WHERE id = ?", (year, month, day, row[0]))
    for column in COLUMNS:
        for image_id, taken, source in con.execute(f"""SELECT id, {column}, {column}_source FROM image
                                                       WHERE {column} IS NOT NULL""").fetchall():
            now = _real(taken)
            if source == "folder" and now and int(now[:4]) not in years:
                now = None
            if now == taken:
                continue
            if now is None:
                now, source = _files_time(con, image_id), "mtime"
            con.execute(f"UPDATE image SET {column} = ?, {column}_source = ? WHERE id = ?",
                        (now, source if now else None, image_id))
            con.execute("INSERT OR IGNORE INTO search_stale(image_id) VALUES (?)", (image_id,))


def _files_time(con, image_id: int) -> str | None:
    """When the photo's file was saved, which dates one nothing else does."""
    mtime = con.execute("SELECT min(mtime) FROM file WHERE image_id = ? AND NOT missing", (image_id,)).fetchone()[0]
    try:
        return None if mtime is None else datetime.fromtimestamp(mtime).isoformat(timespec="seconds")
    except (OSError, OverflowError, ValueError):  # a time no clock has
        return None


def _real(taken: str) -> str | None:
    """The date as it is when there is such a day; else the first of its month, or of its year; None for neither."""
    year, _, rest = taken.partition("-")
    if len(year) != 4:  # no year, but a number the AI made up
        return None
    for candidate in (taken, f"{year}-{rest[:2]}-01T00:00:00", f"{year}-01-01T00:00:00"):
        try:
            datetime.fromisoformat(candidate)
            return candidate
        except ValueError:
            pass
    return None
