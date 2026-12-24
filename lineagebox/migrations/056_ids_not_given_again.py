"""The number of someone removed is never given to someone else, and papers are found by the names people have now.

SQLite gives the largest id of a table out again once its row is gone, and the person removed or merged is often the
newest one: a name typed by mistake. What still says the number then meant the next person added: undoing an earlier
change named them on faces that were never theirs, and the removal itself couldn't be undone. So are the rows that go
with a person (life events, other names, what cites them), which the undo of a removal puts back under their own ids.
AUTOINCREMENT keeps the largest id ever given, which takes building the tables again: as they are, with their indexes
and triggers, and starting above every id kept in the changes that can be undone.

Someone renamed, or merged into someone else, was found by the new name in photos only: the papers they are linked to
are indexed again too, by triggers as for their other changes (042_historical.sql), and those linked to anyone once now.
"""
import re

FOREIGN_KEYS_OFF = True  # db.migrate: dropping the old tables must not delete what points to them

TABLES = ("person", "event", "person_name", "citation", "source", "source_citation", "tree_media")
SAME_OK = "same_person_ok"  # settings: pairs of people ("12-40") said to be different (people.SAME_OK_KEY)

PAPERS = """
CREATE TRIGGER paper_person_renamed AFTER UPDATE OF name ON person WHEN new.name IS NOT old.name BEGIN
  INSERT INTO search_stale SELECT paper_id FROM (
    SELECT paper_id FROM paper_person WHERE person_id = new.id
    UNION SELECT c.image_id FROM citation c JOIN document d ON d.image_id = c.image_id WHERE c.person_id = new.id)
    WHERE paper_id NOT IN (SELECT image_id FROM search_stale);
END
""", """
CREATE TRIGGER paper_person_changed AFTER UPDATE OF state, person_id ON paper_person BEGIN
  INSERT INTO search_stale SELECT new.paper_id
    WHERE NOT EXISTS (SELECT 1 FROM search_stale WHERE image_id = new.paper_id);
END
""", """
CREATE TRIGGER paper_record_moved AFTER UPDATE OF person_id ON citation
  WHEN EXISTS (SELECT 1 FROM document WHERE image_id = new.image_id) BEGIN
  INSERT INTO search_stale SELECT new.image_id
    WHERE NOT EXISTS (SELECT 1 FROM search_stale WHERE image_id = new.image_id);
END
"""


def upgrade(con, cfg):
    # As in SQLite's recipe, the new table takes the old one's name: without this, the rename would look for the table
    # just dropped in every trigger that writes to it. A setting of this connection, put back after.
    legacy = con.execute("PRAGMA legacy_alter_table").fetchone()[0]
    con.execute("PRAGMA legacy_alter_table = ON")
    try:
        for table in TABLES:
            _never_again(con, table)
    finally:
        con.execute(f"PRAGMA legacy_alter_table = {'ON' if legacy else 'OFF'}")
    con.execute("DROP TRIGGER paper_person_changed")
    for trigger in PAPERS:
        con.execute(trigger)
    con.execute("""INSERT INTO search_stale SELECT DISTINCT paper_id FROM paper_person
                   WHERE state IN ('auto', 'user') AND paper_id NOT IN (SELECT image_id FROM search_stale)""")


def _never_again(con, table: str) -> None:
    sql = con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()[0]
    new, n = re.subn(r"(\bid\s+INTEGER\s+PRIMARY\s+KEY)\b", r"\1 AUTOINCREMENT", sql, count=1, flags=re.IGNORECASE)
    new, named = re.subn(rf"^CREATE TABLE\s+\"?{table}\"?", f"CREATE TABLE {table}_new", new, count=1,
                         flags=re.IGNORECASE)
    if not n or not named:
        raise RuntimeError(f"{table} is not declared as expected: {sql}")
    others = [r[0] for r in con.execute("""SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger')
                                           AND tbl_name = ? AND sql IS NOT NULL ORDER BY type""", (table,))]
    last = _last_kept(con, table)
    con.execute(new)
    con.execute(f"INSERT INTO {table}_new SELECT * FROM {table}")
    con.execute(f"DROP TABLE {table}")
    con.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
    for each in others:
        con.execute(each)
    if last > (con.execute(f"SELECT max(id) FROM {table}").fetchone()[0] or 0):
        con.execute("DELETE FROM sqlite_sequence WHERE name = ?", (table,))
        con.execute("INSERT INTO sqlite_sequence(name, seq) VALUES (?, ?)", (table, last))


def _last_kept(con, table: str) -> int:
    """The largest id of a table's rows that a change keeps for its undo, or, of people, that an answer names."""
    kept = con.execute("""SELECT max(CAST(json_extract(k.key, '$[0]') AS INTEGER)) FROM (
                            SELECT was.key FROM change_log c, json_each(c.undo, '$.before.' || :t) was
                              WHERE json_valid(c.undo)
                            UNION ALL SELECT now.key FROM change_log c, json_each(c.undo, '$.after.' || :t) now
                              WHERE json_valid(c.undo)) k""", {"t": table}).fetchone()[0] or 0
    if table == "person":
        pairs = con.execute("""SELECT p.value FROM settings s, json_each(s.value) p
                               WHERE s.key = ? AND json_valid(s.value)""", (SAME_OK,)).fetchall()
        kept = max([kept, *(int(n) for (pair,) in pairs for n in re.findall(r"\d+", str(pair)))])
    return kept
