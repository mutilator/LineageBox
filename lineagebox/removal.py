"""Photos family members suggested for removal (Cleanup → Suggested for removal, admins; migration 048).

A family member moves to the Removed folder only what they uploaded themselves (routes/photos.py). What else they see
that should go (on Cleanup's lists: blank and blurry, similar shots, screenshots, private papers; on a photo's page; on
any page with the tick-photos bar) they suggest for removal: one row per photo and member, with the list it came from.
An admin moves each to the Removed folder or keeps it (image.kept_at), and either takes it off the list, as does its
going any other way. A member's own Cleanup lists leave out what they have suggested already (suggested_by).
"""
import sqlite3

from lineagebox import clock
from lineagebox.catalog import VISIBLE

_WAITING = f"FROM main.removal_suggestion s JOIN image i ON i.id = s.image_id WHERE i.kept_at IS NULL AND {VISIBLE}"


def suggest(con: sqlite3.Connection, account_id: int, image_ids: list[int], reason: str | None) -> int:
    """This account suggests removing these photos (once more: the newest reason and time are kept). Returns how many.
    Not committed: changes.tracking commits it."""
    at = clock.now()
    con.executemany("""INSERT INTO main.removal_suggestion(image_id, account_id, reason, at) VALUES (?, ?, ?, ?)
                       ON CONFLICT(image_id, account_id) DO UPDATE SET reason = excluded.reason, at = excluded.at""",
                    [(i, account_id, (reason or "")[:200] or None, at) for i in image_ids])
    return len(image_ids)


def suggested_by(con: sqlite3.Connection, account_id: int | None) -> set[int]:
    """The photos this account has suggested for removal, still there or not."""
    return {r[0] for r in con.execute("SELECT image_id FROM main.removal_suggestion WHERE account_id = ?",
                                      (account_id,))}


def count(con: sqlite3.Connection) -> dict:
    """How many photos wait for an admin, and how many people suggested them."""
    photos, people = con.execute(f"SELECT count(DISTINCT s.image_id), count(DISTINCT s.account_id) {_WAITING}"
                                 ).fetchone()
    return {"photos": photos, "people": people}


def waiting(con: sqlite3.Connection) -> list[dict]:
    """The photos suggested for removal that are still there and not kept, the most recently suggested first. Each:
    id, sha256, taken_at, taken_at_source, at (the latest suggestion), by: [{account_id, reason, at}], latest first."""
    out: dict[int, dict] = {}
    for r in con.execute(f"""SELECT s.image_id, s.account_id, s.reason, s.at, i.sha256, i.taken_at, i.taken_at_source
                             {_WAITING} ORDER BY s.at DESC, s.image_id"""):
        photo = out.setdefault(r["image_id"], {"id": r["image_id"], "sha256": r["sha256"], "taken_at": r["taken_at"],
                                               "taken_at_source": r["taken_at_source"], "at": r["at"], "by": []})
        photo["by"].append({"account_id": r["account_id"], "reason": r["reason"], "at": r["at"]})
    return list(out.values())
