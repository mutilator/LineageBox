"""Apps let in to the catalog: an AI assistant, or a script, that works through the API and the MCP endpoint
(web/routes/api.py) as the account that let it in, and never more than that account may do (docs/api.md).

An app signs in the way OAuth 2.1 has apps sign in (RFC 6749, with PKCE, RFC 7636): it registers itself (dynamic
client registration, RFC 7591), sends the person to the approval page in their browser, where they sign in as they
always do and pick whether it may only look or also make changes, and gets a code back at the address it registered,
which it trades for its tokens. Its access token lasts ACCESS_HOURS; its refresh token gets it a new one, for
REFRESH_DAYS after it was last used. Someone can also make a token by hand on the Connected apps page, for a script of
their own: it lasts until they revoke it.

Only SHA-256 hashes of codes and tokens are kept (as for sessions, accounts.token_hash). Without family accounts there
is nobody to sign in: whoever is on the home network lets an app in for the house (account_id NULL), and such a
token stops working once accounts are turned on."""
import base64
import hashlib
import json
import re
import secrets
import sqlite3
import time
from datetime import timedelta
from urllib.parse import urlsplit

from lineagebox import accounts, activity, clock, errors

SCOPES = ("read", "write")  # look only; look and make changes
ACCESS_HOURS = 8
REFRESH_DAYS = 60
CODE_MINUTES = 10
RESENT_SECONDS = 30  # a refresh token sent again this soon after it was used is an answer that got lost, not a copy
TOUCH_EVERY = 60  # seconds between notes of when a token was last used
CLIENTS_MOST = 500  # apps registered and never let in that are kept: anyone may register one, before signing in
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
# schemes an app may not be sent back to: they would run or read something in the browser instead
NEVER = {"javascript", "data", "file", "vbscript", "about", "blob", "ftp", "ws", "wss", "mailto", "view-source"}
PREFIX = {"access": "lba_", "refresh": "lbr_", "token": "lbt_"}  # so a token is recognizable where it is pasted

_touched: dict[str, float] = {}


class Problem(errors.Problem):
    """Something an app asked for that can't be: its words are for the app's developer and the person."""

    def __init__(self, message: str, error: str = "invalid_request"):
        super().__init__(message)
        self.error = error  # the OAuth error code (RFC 6749 5.2)


def _new(kind: str) -> str:
    return PREFIX[kind] + secrets.token_urlsafe(32)


def _new_refresh(after: str = "") -> str:
    """A refresh token: a part every refresh token of one grant has, so that one used up is still known as that
    grant's (refresh), a dot, and a part of its own. after: the token it takes the place of."""
    start, dot, _ = after.partition(".")
    return f"{start if dot else PREFIX['refresh'] + secrets.token_urlsafe(18)}.{secrets.token_urlsafe(32)}"


def _refresh_hash(token: str) -> str:
    """What is kept of a refresh token (api_grant.refresh_hash): the hash of the part its grant's all have, then its
    own. One made before they had such a part has its own alone, until it is next used."""
    start, dot, _ = token.partition(".")
    return (accounts.token_hash(start) if dot else "") + accounts.token_hash(token)


def _later(**delta) -> str:
    return (clock.now_datetime() + timedelta(**delta)).isoformat(timespec="seconds")


def _now() -> str:
    return clock.now_datetime().isoformat(timespec="seconds")


# ---- apps that register themselves ---------------------------------------------------------------------------------

def redirect_allowed(uri: str) -> bool:
    """Where an app may have the person sent back with its code: an https address, this computer (http on localhost,
    127.0.0.1 or ::1, for an app on the same machine), or an app's own scheme (RFC 8252) but none that would run in
    the browser."""
    try:
        u = urlsplit(uri)
    except ValueError:
        return False
    scheme = u.scheme.lower()
    if u.fragment or not scheme or len(uri) > 500 or any(ch <= " " for ch in uri):
        return False
    if scheme == "https":
        return bool(u.hostname)
    if scheme == "http":
        return u.hostname in LOOPBACK
    return scheme not in NEVER and re.fullmatch(r"[a-z][a-z0-9+.-]*", scheme) is not None


def register(con: sqlite3.Connection, name: str, redirect_uris, ip: str = "") -> dict:
    """A new app (RFC 7591): its client_id, and what it registered. It has no secret: an app on someone's computer
    can't keep one, so PKCE proves it is the app that asked for the code."""
    if not isinstance(redirect_uris, list) or not 1 <= len(redirect_uris) <= 10 or not all(
            isinstance(u, str) and redirect_allowed(u) for u in redirect_uris):
        raise Problem("redirect_uris must list one to ten addresses: https, http on this computer (localhost), or an "
                      "app's own scheme.", "invalid_redirect_uri")
    name = " ".join(str(name or "").split())[:100] or "An app"
    _prune(con)
    client_id = "lbc_" + secrets.token_urlsafe(18)
    con.execute("INSERT INTO api_client(id, name, redirect_uris, created_at, ip) VALUES (?, ?, ?, ?, ?)",
                (client_id, name, json.dumps(redirect_uris), _now(), ip[:60]))
    con.commit()
    return {"client_id": client_id, "client_name": name, "redirect_uris": redirect_uris,
            "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "client_id_issued_at": int(time.time())}


def _prune(con: sqlite3.Connection) -> None:
    """Codes that ran out, and apps registered over a day ago that nobody let in (and, past CLIENTS_MOST of those,
    the oldest)."""
    unused = "id NOT IN (SELECT client_id FROM api_grant WHERE client_id IS NOT NULL) " \
             "AND id NOT IN (SELECT client_id FROM api_code)"
    con.execute("DELETE FROM api_code WHERE expires_at < ?", (_now(),))
    con.execute(f"DELETE FROM api_client WHERE {unused} AND created_at < ?",
                ((clock.now_datetime() - timedelta(days=1)).isoformat(timespec="seconds"),))
    con.execute(f"""DELETE FROM api_client WHERE id IN (SELECT id FROM api_client WHERE {unused}
                                                       ORDER BY created_at DESC LIMIT -1 OFFSET ?)""",
                (CLIENTS_MOST,))


def client(con: sqlite3.Connection, client_id: str) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM api_client WHERE id = ?", (client_id[:100],)).fetchone()


def redirect_matches(row: sqlite3.Row, uri: str) -> bool:
    """The address is one the app registered: exactly, or (RFC 8252 7.3) one on this computer on another port, as an
    app on the same machine listens on whichever port is free."""
    for registered in json.loads(row["redirect_uris"]):
        if uri == registered:
            return True
        a, b = urlsplit(registered), urlsplit(uri)
        if a.scheme == b.scheme == "http" and a.hostname in LOOPBACK and a.hostname == b.hostname \
                and a.path == b.path and a.query == b.query:
            return True
    return False


# ---- letting an app in ---------------------------------------------------------------------------------------------

def new_code(con: sqlite3.Connection, client_id: str, account_id: int | None, redirect_uri: str, challenge: str,
             scope: str) -> str:
    """The code the app gets back, once, to trade for its tokens within CODE_MINUTES."""
    if scope not in SCOPES:
        raise Problem("Unknown scope.", "invalid_scope")
    code = secrets.token_urlsafe(32)
    con.execute("""INSERT INTO api_code(hash, client_id, account_id, redirect_uri, challenge, scope, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (accounts.token_hash(code), client_id, account_id, redirect_uri, challenge, scope,
                 _later(minutes=CODE_MINUTES)))
    con.commit()
    return code


def challenge_of(verifier: str) -> str:
    """PKCE's S256: base64url(sha256(verifier)), no padding."""
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")


def take_code(con: sqlite3.Connection, code: str, client_id: str, redirect_uri: str, verifier: str) -> dict:
    """The tokens for a code: used once, by the app it was for, sent back to the same address, with the verifier its
    challenge was made from."""
    row = con.execute("SELECT * FROM api_code WHERE hash = ?", (accounts.token_hash(code[:200]),)).fetchone()
    if row is None:
        raise Problem("That code was used already, or never given.", "invalid_grant")
    used = con.execute("DELETE FROM api_code WHERE hash = ?", (row["hash"],)).rowcount
    con.commit()
    if not used:  # the same code came twice at the same moment, and the other was first
        raise Problem("That code was used already, or never given.", "invalid_grant")
    if row["expires_at"] < _now():
        raise Problem("That code ran out: start again.", "invalid_grant")
    if row["client_id"] != client_id or row["redirect_uri"] != redirect_uri:
        raise Problem("That code is for another app, or another address.", "invalid_grant")
    if not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier or "") or challenge_of(verifier) != row["challenge"]:
        raise Problem("The code_verifier doesn't match the code_challenge.", "invalid_grant")
    app = client(con, client_id)
    return _grant(con, row["account_id"], client_id, app["name"] if app else "An app", row["scope"])


def _grant(con: sqlite3.Connection, account_id: int | None, client_id: str | None, name: str, scope: str) -> dict:
    access, refresh = _new("access"), _new_refresh()
    con.execute("""INSERT INTO api_grant(account_id, client_id, name, scope, access_hash, access_expires,
                                         refresh_hash, refresh_expires, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (account_id, client_id, name, scope, accounts.token_hash(access), _later(hours=ACCESS_HOURS),
                 _refresh_hash(refresh), _later(days=REFRESH_DAYS), _now()))
    con.commit()
    return _answer(access, refresh, scope)


def _answer(access: str, refresh: str, scope: str) -> dict:
    return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_HOURS * 3600,
            "refresh_token": refresh, "scope": scope}


def refresh(con: sqlite3.Connection, token: str, client_id: str) -> dict:
    """New tokens for a refresh token, which is then used up. One sent again after that has two holders, the app and
    whoever copied it, and which of them has the newer tokens can't be told: so the grant ends (OAuth 2.1 4.3.1), and
    the person lets their app in again."""
    token = token[:200]
    no_good = Problem("That refresh token is no good: sign the app in again.", "invalid_grant")
    row = con.execute("SELECT * FROM api_grant WHERE refresh_hash = ?", (_refresh_hash(token),)).fetchone()
    if row is None:
        _used_again(con, token, client_id)
        raise no_good
    if row["client_id"] != client_id or (row["refresh_expires"] or "") < _now():
        raise no_good
    access, again = _new("access"), _new_refresh(token)
    first = con.execute("""UPDATE api_grant SET access_hash = ?, access_expires = ?, refresh_hash = ?, refresh_expires = ?
                           WHERE id = ? AND refresh_hash = ?""",
                        (accounts.token_hash(access), _later(hours=ACCESS_HOURS), _refresh_hash(again),
                         _later(days=REFRESH_DAYS), row["id"], row["refresh_hash"])).rowcount
    con.commit()
    if not first:  # sent twice at the same moment: only one of the two answers may hold tokens that work
        raise no_good
    return _answer(access, again, row["scope"])


def _used_again(con: sqlite3.Connection, token: str, client_id: str) -> None:
    """End the grant whose refresh token this was, if it was one's, used up a while ago (RESENT_SECONDS)."""
    start, dot, _ = token.partition(".")
    if not dot:
        return
    g = con.execute("SELECT * FROM api_grant WHERE substr(refresh_hash, 1, 64) = ? AND length(refresh_hash) = 128",
                    (accounts.token_hash(start),)).fetchone()
    # an access token runs out ACCESS_HOURS after the grant's last refresh
    if g is None or g["client_id"] != client_id or \
            (g["access_expires"] or "") > _later(hours=ACCESS_HOURS, seconds=-RESENT_SECONDS):
        return
    revoke(con, g["id"])
    activity.log(con, f"{g['name']} (a connected app) was disconnected: it sent a refresh token it had used before, so "
                      "someone may have copied it. If the app is yours, connect it again.")


def make_token(con: sqlite3.Connection, account_id: int | None, name: str, scope: str) -> str:
    """A token made by hand, for a script: shown once, and good until it is taken back."""
    if scope not in SCOPES:
        raise Problem("Pick look only, or look and make changes.")
    name = " ".join((name or "").split())[:100]
    if not name:
        raise Problem("Give it a name, to know it by.")
    token = _new("token")
    con.execute("""INSERT INTO api_grant(account_id, client_id, name, scope, access_hash, created_at)
                   VALUES (?, NULL, ?, ?, ?, ?)""", (account_id, name, scope, accounts.token_hash(token), _now()))
    con.commit()
    return token


# ---- the tokens apps come with ------------------------------------------------------------------------------------

def token_account(con: sqlite3.Connection, token: str, accounts_on: bool, ip: str = "") -> dict | None:
    """{'grant': the grant, 'account': the account it acts as (as accounts.session_account has it) or None for the
    house} for a token that is good: not run out, nor taken back, its account not switched off, and a house token
    only while there are no accounts. None otherwise."""
    if not token or len(token) > 200:
        return None
    h = accounts.token_hash(token)
    g = con.execute("""SELECT * FROM api_grant WHERE access_hash = ? AND (access_expires IS NULL
                                                                       OR access_expires > ?)""",
                    (h, _now())).fetchone()
    if g is None or (g["account_id"] is None and accounts_on):
        return None
    account = None
    if g["account_id"] is not None:
        account = con.execute("""SELECT a.*, p.name AS person_name FROM account a LEFT JOIN person p
                                 ON p.id = a.person_id WHERE a.id = ? AND a.disabled_at IS NULL""",
                              (g["account_id"],)).fetchone()
        if account is None:
            return None
        account = dict(account)
    if time.monotonic() - _touched.get(h, -1e9) > TOUCH_EVERY:
        _touched[h] = time.monotonic()
        try:
            con.execute("UPDATE api_grant SET last_used_at = ?, last_ip = ? WHERE id = ?", (_now(), ip[:60], g["id"]))
            con.commit()
        except sqlite3.OperationalError:  # busy: the next call notes it
            con.rollback()
            _touched.pop(h, None)
    return {"grant": dict(g), "account": account}


def listing(con: sqlite3.Connection, account_id: int | None, everyone: bool = False) -> list[dict]:
    """The apps and tokens let in, newest first: one account's (None: the house's), or everyone's."""
    where = "" if everyone else "WHERE g.account_id IS ?"
    rows = con.execute(f"""SELECT g.id, g.account_id, g.client_id, g.name, g.scope, g.created_at, g.last_used_at,
                                  g.last_ip, g.access_expires, g.refresh_expires, a.email
                           FROM api_grant g LEFT JOIN account a ON a.id = g.account_id {where}
                           ORDER BY g.created_at DESC, g.id DESC""", () if everyone else (account_id,))
    out = []
    for r in rows:
        x = dict(r)
        x["by_hand"] = x["client_id"] is None
        x["lapsed"] = not x["by_hand"] and (x["refresh_expires"] or "") < _now()
        out.append(x)
    return out


def get(con: sqlite3.Connection, grant_id: int) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM api_grant WHERE id = ?", (grant_id,)).fetchone()


def revoke(con: sqlite3.Connection, grant_id: int) -> None:
    """Taken back: its tokens stop working at once (a token is looked up on every call)."""
    con.execute("DELETE FROM api_grant WHERE id = ?", (grant_id,))
    con.commit()
