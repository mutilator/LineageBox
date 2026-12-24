"""What the web app's parts share (routes/, site.py, deps.py, app.py): the rules' names, formatting, the checks
of addresses and hosts, ids checked against what the viewer sees, the specs of what a member's change
touches (changes.py), and the bodies routes take."""
import ipaddress
import json
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from lineagebox import (access, albums, catalog, changes, cleanup, events, family, https, paper_cards, passkeys, people,
                        sharing, tours)
from lineagebox import face_years
from lineagebox.config import Config

HERE = Path(__file__).resolve().parent
SHA256 = re.compile(r"^[0-9a-f]{64}$")
# derivatives are named by content hash; private: no proxy keeps one for someone who may not see it
IMMUTABLE = {"Cache-Control": "private, max-age=31536000, immutable"}
PRIVATE = {"Cache-Control": "private"}  # originals, videos and downloads: kept by browsers, never by a shared cache
PAGE_SIZES = ("25", "50", "100", "200", "all")
ZIP_MOST, ZIP_BYTES = 2000, 10 * 2**30  # the most one download holds: files, and their size
IN_DOCKER = Path("/.dockerenv").exists()  # for the Status page's update steps
EVERYTHING = 1_000_000_000  # "all" as a page size: more than any list holds
LAN_ONLY = (".lan", ".local", ".home", ".home.arpa", ".internal", ".localdomain", ".localhost")  # never public names
DATE_SOURCE_LABEL = {"exif": None, "camera": None, "filename": "date from file name", "folder": "date from folder",
                     "mtime": "date from file time", "user": None, "copy": "camera date of a copy",
                     "import": "date from another app"}  # imports.py


def fmt_date(iso: str | None, with_time: bool = True) -> str:
    if not iso:
        return "unknown"
    dt = datetime.fromisoformat(iso)
    out = f"{dt:%b} {dt.day}, {dt.year}"
    return f"{out} {dt:%H:%M}" if with_time and (dt.hour or dt.minute) else out


def fmt_duration(seconds: float | None) -> str:
    if not seconds:
        return ""
    s = round(seconds)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


@dataclass
class Paging:
    """A page of a long list. per is one of PAGE_SIZES; chosen means it was picked just now (remember it). Once it is
    known how long the list is (total), a page past its end is its last one: the photos of the last page were just
    moved or kept, and the same address loads again."""
    key: str
    pg: int
    per: str
    chosen: bool = False
    _total: int = 0

    @property
    def total(self) -> int:
        return self._total

    @total.setter
    def total(self, n: int) -> None:
        self._total = n
        self.pg = min(self.pg, self.pages)

    def fill(self, find) -> list:
        """This page's items, from what finds a part of the list: find(offset, size) -> (items, how many in all)."""
        asked = self.offset
        items, self.total = find(asked, self.size)
        if self.offset != asked:  # the list ends before the page asked for
            items, self.total = find(self.offset, self.size)
        return items

    @property
    def size(self) -> int:
        return EVERYTHING if self.per == "all" else int(self.per)

    @property
    def offset(self) -> int:
        return (self.pg - 1) * self.size

    @property
    def pages(self) -> int:
        return max(1, -(-self.total // self.size))

    @property
    def shown(self) -> tuple[int, int]:
        """The first and last item on this page, counting from 1."""
        return min(self.offset + 1, self.total), min(self.offset + self.size, self.total)

    def page_for(self, per: str) -> int:
        """The page, at another size, that starts with this page's first item."""
        return 1 if per == "all" else self.offset // int(per) + 1


SEE_AS = "lineagebox_see_as"      # cookie: the member an admin is seeing the site as
SIGNING_IN = "lineagebox_signin"  # cookie: the Google sign-in this browser started
PASSKEY_STARTED = "lineagebox_passkey"  # cookie: the passkey this browser was asked to make or use
HOST_ONLY = "__Host-"             # those cookies' names start with it over HTTPS (cookie_name)
PUBLIC, MEMBER, ADMIN = "public", "member", "admin"


def cookie_name(request: Request, name: str) -> str:
    """A sign-in cookie's name as this request carries it. Over HTTPS it starts __Host-, which a browser takes only
    from this very host (Secure, path /, no Domain): another name under the same domain, such as another family's
    free address under ourplace.here (which browsers count as the same site), can neither set it nor hide it behind
    one of its own."""
    return HOST_ONLY + name if request.url.scheme == "https" else name


def set_cookie(request: Request, response, name: str, value: str, **options) -> None:
    """Set a sign-in cookie by its cookie_name: httponly, and Secure over HTTPS."""
    response.set_cookie(cookie_name(request, name), value, httponly=True, secure=request.url.scheme == "https",
                        **options)


def delete_cookie(request: Request, response, name: str) -> None:
    """Forget a sign-in cookie, and the copy without __Host- that LineageBox 1.11 and before set over HTTPS."""
    https = request.url.scheme == "https"
    response.delete_cookie(cookie_name(request, name), secure=https, httponly=True)
    if https:
        response.delete_cookie(name, secure=True, httponly=True)

_NOT_PAGES = ("/api/", "/t/", "/t2/", "/p/", "/frame/", "/face/", "/play/", "/original/", "/download/",
              "/status/live", "/tours/suggested")


def public_path(path: str) -> bool:
    """What anyone may reach before signing in: the sign-in page and Google's way back, the stylesheet and script,
    and the health check; and what a phone installing the site asks for on its own, without its cookie (the web
    manifest and the service worker, routes/phone.py); and a demo's photo for link previews (demo.py); and what an
    app asks before anyone has let it in (routes/connect.py: how to sign it in, registering, its code for tokens)."""
    return (path in ("/signin", "/healthz", "/manifest.webmanifest", "/sw.js", "/demo-preview.jpg", "/oauth/register",
                     "/oauth/token")
            or path.startswith(("/auth/", "/static/", "/.well-known/oauth-")))


def api_path(path: str) -> bool:
    """The API's and the MCP endpoint's addresses (routes/api.py): answered for an app's token only, never for a
    browser's session, so no other site's page can make a signed-in browser use them."""
    return path.startswith("/api/v1/") or path == "/mcp"


def is_page(path: str) -> bool:
    """A page to send someone who isn't signed in to the sign-in page from (the rest just answer 401)."""
    return not path.startswith(_NOT_PAGES)


def local_path(where: str) -> str:
    """Where to go after signing in: a page of this site, never another site. Browsers drop tabs and line breaks from
    an address, so "/\\t/evil.example" would become "//evil.example": no spaces or control characters either."""
    local = where.startswith("/") and not where.startswith("//") and "\\" not in where
    return where if local and not any(ch <= " " or ch == "\x7f" for ch in where) else "/"


# The longest page to go back to after signing in, whichever way: an app asking to be let in sends its own state and
# address along (routes/connect.py authorize takes them up to 1,500 characters together). Google's way and a passkey's
# keep it in a cookie meanwhile, and browsers allow a cookie 4 KB.
NEXT_MOST = 2600
SMALL_BODY = 64 * 1024  # the most a request may send before signing in


def small_body(request: Request) -> bool:
    """A body small enough to read before anyone has signed in: its length is given, and is under SMALL_BODY."""
    length = request.headers.get("content-length", "")
    return length.isdecimal() and int(length) <= SMALL_BODY and "transfer-encoding" not in request.headers


# The most a request may send once signed in (or at home without accounts): FastAPI reads a body whole before any
# check runs, so one very large one could use up the memory, and a demo's visitors sign in with one click. A list of
# every photo in a big library, ticked, is well under it. Routes that take more say so in their module's BODIES.
BODY_MOST = 4 * 2**20


def body_fits(request: Request, larger: dict[str, int | None]) -> bool:
    """A body this route may take, by the length it says it has. larger: path -> its own most, or None for one the
    route reads in pieces and holds to a limit of its own (uploads); only those may come in pieces of unsaid length."""
    most = larger.get(request.url.path, BODY_MOST)
    if most is None:
        return True
    if "transfer-encoding" in request.headers:
        return False
    length = request.headers.get("content-length", "0")
    return length.isdecimal() and int(length) <= most


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def tries_from(request: Request) -> str:
    """Where a request comes from, for counting its tries (sign-ins, codes): its address, or an IPv6 address's /64,
    the network one home or one server is given whole (each of its billions of addresses would count afresh)."""
    ip = client_ip(request)
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if address.version == 6 and address.ipv4_mapped is None:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(getattr(address, "ipv4_mapped", None) or address)


def recently_signed_in(request: Request, what: str) -> None:
    """For what gives a lasting way in (a passkey's link or an authenticator code for oneself or an admin, a new
    admin): only within passkeys.RECENT_MINUTES of signing in, as for adding a passkey, so that nobody who finds a
    phone or computer left signed in can keep a way in of their own. Without family accounts nobody signs in."""
    you = getattr(request.state, "account", None)
    if you is not None and (wait := passkeys.may_add(you, what)):
        raise passkeys.Problem(wait)


def redirect_uri(request: Request, now: Config) -> str:
    """Where Google sends people back to: the address people use from outside (public_url), else this one."""
    base = now.public_url or f"{request.url.scheme}://{request.headers.get('host', '')}"
    return base.rstrip("/") + "/auth/google/callback"


def content_policy(tiles: str, framed: bool = False) -> str:
    """Scripts only from this site's own files (pages have no inline scripts), pictures from it and the map's tile
    server, no plugins, frames or forms elsewhere: a name or caption that ever slipped through escaping could not run
    as script with an admin's session. Sound and video from it, and from blob: (a story just recorded, played back in
    the page before it is kept; app.js). The service worker (routes/phone.py) and the web manifest are this site's own
    files too. framed: a photo frame's device link (web/frames.py), which another page (a Home Assistant dashboard) may
    show inside it: it changes nothing, and has no buttons that could be clicked through a page laid over it."""
    ancestors = "*" if framed else "'none'"
    return ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            f"img-src 'self' data: {_tile_source(tiles)}; media-src 'self' blob:; connect-src 'self'; "
            f"object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors {ancestors}")


def _tile_source(tiles: str) -> str:
    """The [map] tiles address as a CSP source: its scheme and host, a {s} subdomain as *."""
    m = re.match(r"(https?)://([^/]+)", tiles)
    if not m:
        return ""
    host = re.sub(r"^\{s\}\.", "*.", m[2])
    return f"{m[1]}:" if "{" in host else f"{m[1]}://{host}"


def uploads_root(now: Config) -> str:
    """The folder members' uploads folders are in: <watched folder>/<uploads folder>."""
    into = now.uploads_into or (now.folders[0] if now.folders else "")
    return f"{into}/{now.uploads_folder}".strip("/")


def within(path: str, folder: str | None) -> bool:
    return bool(folder) and (path == folder or path.startswith(folder + "/"))


def seen_people(v: access.Viewer) -> set[int] | None:
    """The people a name typed by the viewer may mean (None: anyone)."""
    return set(v.people) if v.limited else None


def added_by(v: access.Viewer) -> int | None:
    """The member's account recorded on what they add (people, groups, tours, faces they name)."""
    return v.account_id if v.limited else None


def people_or_404(c, *person_ids) -> None:
    """The people a change is about are there (not merged or removed since the page was made) and, for a member, theirs
    to see: c, the viewer's own connection, holds only those. Otherwise it is refused, as for anyone not there."""
    ids = sorted({p for p in person_ids if p is not None})
    if ids and c.execute("SELECT count(*) FROM person WHERE id IN (SELECT value FROM json_each(?))",
                         (json.dumps(ids),)).fetchone()[0] != len(ids):
        raise HTTPException(404, "No such person")


def images_or_404(c, v: access.Viewer, image_ids) -> None:
    """A member's change to photos is refused as a whole when any of them is not theirs to see."""
    if v.limited and any(not v.sees_image(i) for i in image_ids):
        raise HTTPException(404, "No such photo")


def face_to_change(c, v: access.Viewer, face_id: int) -> None:
    """A member names faces in photos they see, but not one named as someone outside their part of the family."""
    if not v.limited:
        return
    f = catalog.face(c, face_id)
    if f is None:
        raise HTTPException(404, "No such face")
    if f["person_id"] is not None and not v.sees_person(f["person_id"]):
        raise HTTPException(403, "Someone from outside your part of the family is named here: only an admin can "
                                 "change that.")


def own_files(c, v: access.Viewer, image_ids) -> list[int]:
    """The files a member uploaded of these photos; refused when any photo has none (it isn't theirs to remove)."""
    out = []
    for image_id in image_ids:
        mine = [f["id"] for f in catalog.image_files(c, image_id)
                if not f["missing"] and within(f["path"], v.account["upload_folder"])]
        if not mine:
            raise HTTPException(404, "Only photos you uploaded yourself can be removed.")
        out += mine
    return out


def own_tour(c, v: access.Viewer, tour_id: int) -> None:
    """A member changes only their own tours (those others shared with them are to watch)."""
    if v.limited and ((t := tours.tour(c, tour_id)) is None or t["account_id"] != v.account_id):
        raise HTTPException(404, "No such tour")


def own_folder(c, v: access.Viewer, folder_id: int):
    """A folder the viewer may change (move to Removed, share): any, for an admin; for a member, their uploads folder
    or one in it. Others are refused as not there."""
    row = c.execute("SELECT id, path, name, parent_id FROM folder WHERE id = ?", (folder_id,)).fetchone()
    if row is None or v.limited and not within(row["path"], v.account["upload_folder"]):
        raise HTTPException(404, "No such folder among your uploads" if v.limited else "No such folder")
    return row


def upload_labels(w, v: access.Viewer) -> dict[str, str]:
    """The folder of each account's uploads (named by their person's number on disk) -> how it is shown: "Your
    uploads", "Cora's uploads". On a connection that sees everyone; a member is shown only folders they may see, and
    a name only of someone they see."""
    out = {}
    for folder, name, person_id, account_id in w.execute("""
            SELECT a.upload_folder, p.name, p.id, a.id FROM main.account a LEFT JOIN main.person p ON p.id = a.person_id
            WHERE a.upload_folder IS NOT NULL"""):
        who = name if name and v.sees_person(person_id) else "A family member"
        out[folder] = "Your uploads" if account_id == v.account_id else f"{who}'s uploads"
    return out


def share_panel(w, v: access.Viewer, kind: str, item_id: int) -> dict:
    """What the sharing panel (_macros.share_panel) shows of one folder, photo or tour: whom it is shared with (a
    member sees only what they shared themselves), whom else it may be shared with, and the partner who sees it
    already without being asked (sharing.goes_to_partners). On a connection that sees everyone."""
    shares = []
    for s in sharing.of(w, kind, item_id):
        if v.admin or s["by_id"] == v.account_id:
            shares.append({**s, "with": sharing.EVERYONE if s["with_id"] is None else
                           sharing.who(v, s["with_person"], s["with_name"], s["with_email"]),
                           "by": None if s["by_id"] == v.account_id else
                           sharing.who(v, s["by_person"], s["by_name"], s["by_email"])})
    return {"kind": kind, "item_id": item_id, "shares": shares, "recipients": sharing.recipients(w, v),
            "admin": v.admin, "partners": sharing.goes_to_partners(w, v, kind, item_id)}


def shared_with_me(w, c, v: access.Viewer) -> dict:
    """What others share with a member, newest first, as they may see it: folders, tours and albums (each with its
    count and cover, a tour's from the photos it shares) and single photos, each with who shared it. Nothing for an
    admin, who sees everything anyway."""
    out = {"folders": [], "tours": [], "photos": [], "albums": []}
    if not v.limited:
        return out
    tree, seen, labels = None, set(), upload_labels(w, v)
    for s in sharing.with_me(w, v):
        if (s["kind"], s["item_id"]) in seen:
            continue
        seen.add((s["kind"], s["item_id"]))
        if s["kind"] == "folder":
            tree = catalog.folder_tree(c) if tree is None else tree
            f = tree.get(s["item_id"])
            if f is not None and f.total:
                label = labels.get(f.path) or f.name
                out["folders"].append({"folder": f, "label": label, "by": s["by_name"]})
        elif s["kind"] == "tour":
            if t := tours.tour(c, s["item_id"]):
                shown = [(i, sha) for i, sha in w.execute("""SELECT i.id, i.sha256 FROM main.tour_photo p
                                                             JOIN main.image i ON i.id = p.image_id
                                                             WHERE p.tour_id = ? ORDER BY i.taken_at""", (t["id"],))
                         if v.sees_image(i)]
                out["tours"].append({"tour": t, "by": s["by_name"], "photos": len(shown),
                                     "cover": shown[0][1] if shown else None})
        elif s["kind"] == "album":  # albums.py: of its photos, those they see, in its order
            if a := albums.get(c, s["item_id"]):
                out["albums"].append({"album": a, "by": s["by_name"], "photos": len(albums.photo_ids(c, a["id"])),
                                      "cover": albums.cover(c, a)})
        elif row := c.execute(f"""SELECT i.id, i.sha256, i.taken_at, i.taken_at_source, i.media, i.duration FROM image i
                                   WHERE i.id = ? AND {catalog.VISIBLE}""", (s["item_id"],)).fetchone():
            out["photos"].append(row)
    return out


def person_named(c, name: str, pid: int | None) -> int:
    """Someone already in the family tree, by the name typed (or picked) in a box: for accounts and exceptions,
    which never add anyone (people.existing_person_id; several of that name: people.Problem)."""
    found = people.existing_person_id(c, name, pid)
    if found is None:
        raise HTTPException(400, f"Nobody in the family tree is called {' '.join(name.split())}. Add them on the "
                                 f"Family page first.")
    return found


def _ids(ids) -> str:
    return json.dumps(sorted({i for i in ids if i is not None}))


def faces_spec(v: access.Viewer, face_ids):
    """Faces named or unnamed, with every face of a video among them (naming one names their others in it too,
    people.name_in_videos), and anyone the member added by naming them."""
    ids = _ids(face_ids)
    in_video = """image_id IN (SELECT image_id FROM main.face
                               WHERE id IN (SELECT value FROM json_each(?)) AND frame IS NOT NULL)"""
    return lambda new: [("face", f"id IN (SELECT value FROM json_each(?)) OR {in_video}", (ids, ids)),
                        ("face_not_person", "face_id IN (SELECT value FROM json_each(?))", (ids,)),
                        ("person", "id > ? AND added_by IS ?", (new["person"], added_by(v)))]


def tags_spec(image_ids, tag: str):
    ids, name = _ids(image_ids), catalog.tag_name(tag)
    return lambda new: [("image_tag", "image_id IN (SELECT value FROM json_each(?)) AND tag_id IN "
                                      "(SELECT id FROM main.tag WHERE name = ?)", (ids, name)),
                        ("tag", "id > ? AND name = ?", (new["tag"], name))]


def dates_spec(image_ids):
    ids = _ids(image_ids)
    return lambda new: [("image", "id IN (SELECT value FROM json_each(?))", (ids,))]


def photo_people_spec(v: access.Viewer, image_ids):
    ids = _ids(image_ids)
    return lambda new: [("image_person", "image_id IN (SELECT value FROM json_each(?))", (ids,)),
                        ("person", "id > ? AND added_by IS ?", (new["person"], added_by(v)))]


def family_spec(v: access.Viewer, *person_ids):
    """Everything about these people a family change can touch, and anyone the member added with it: with what
    their life events' removal takes along (documents' and written sources' citations of them, and the recorded
    stories told about one, which stay without it), and the written sources cited for them, with the files another
    tree linked to those (a source nothing cites any more goes, and they go with it)."""
    ids = _ids(person_ids)
    among = "IN (SELECT value FROM json_each(?))"
    events = f"SELECT id FROM main.event WHERE person_id {among} OR couple_a {among} OR couple_b {among}"
    cites = f"person_id {among} OR event_id IN ({events})"
    return lambda new: [
        ("person", f"id {among} OR (id > ? AND added_by IS ?)", (ids, new["person"], added_by(v))),
        ("parent", f"child_id {among} OR parent_id {among}", (ids, ids)),
        ("sibling", f"a {among} OR b {among}", (ids, ids)), ("partner", f"a {among} OR b {among}", (ids, ids)),
        ("relation", f"person_id {among} OR of_id {among}", (ids, ids)),
        ("event", f"person_id {among} OR couple_a {among} OR couple_b {among}", (ids, ids, ids)),
        ("person_name", f"person_id {among}", (ids,)), ("person_group", f"person_id {among}", (ids,)),
        ("citation", cites, (ids,) * 4), ("source_citation", cites, (ids,) * 4),
        ("source", f"id > ? OR id IN (SELECT source_id FROM main.source_citation WHERE {cites})",
         (new["source"], *(ids,) * 4)),
        ("tree_media", f"""person_id {among} OR source_id IN (SELECT source_id FROM main.source_citation
                                                             WHERE {cites})""", (ids,) * 5),
        ("story", f"event_id IN ({events})", (ids,) * 3)]


@contextmanager
def hiding(w, v: access.Viewer, summary: str, table: str, ids: list[int]):
    """changes.tracking of hiding photos or folders (table) from family members, or showing them again; what the AI
    says of a paper follows its pages (paper_cards.hiding)."""
    spec = lambda new: [(table, "id IN (SELECT value FROM json_each(?))", (_ids(ids),)),  # noqa: E731
                        ("document", "image_id IN (SELECT paper_id FROM main.paper_page WHERE n > 1)", ())]
    with changes.tracking(w, v, "photos" if table == "image" else "folders", summary, spec) as kept:
        with paper_cards.hiding(w):
            yield kept


def merge_spec(w, v: access.Viewer, *person_ids):
    """Everything merging or removing these people can touch, for its undo: their family (as family_spec), every
    face and photo named as them, their "not them" marks and citations, other trees' ids for them, accounts and access
    exceptions that point at them, the tours that pick them and "This is me". The faces and tours are picked now,
    before the change: a removal takes the name off the faces, which then could no longer be found by it."""
    ids = _ids(person_ids)
    among = "IN (SELECT value FROM json_each(?))"
    face_ids = _ids(r[0] for r in w.execute(f"SELECT id FROM main.face WHERE person_id {among}", (ids,)))
    tours = {t: _ids(r[0] for r in w.execute(f"""SELECT id FROM main.{t} WHERE EXISTS
                                                 (SELECT 1 FROM json_each(spec, '$.who.person_ids') WHERE value {among})""",
                                             (ids,))) for t in ("tour", "tour_type")}
    family = family_spec(v, *person_ids)
    events = f"SELECT id FROM main.event WHERE person_id {among} OR couple_a {among} OR couple_b {among}"
    return lambda new: [*family(new), ("face", f"id {among}", (face_ids,)),
                        ("image_person", f"person_id {among}", (ids,)),
                        ("face_not_person", f"person_id {among}", (ids,)),
                        ("citation", f"person_id {among} OR event_id IN ({events})", (ids, ids, ids, ids)),
                        ("external_id", f"person_id {among}", (ids,)), ("access_rule", f"person_id {among}", (ids,)),
                        ("account", f"person_id {among}", (ids,)), ("settings", "key = 'me'", ()),
                        ("tour", f"id {among}", (tours["tour"],)), ("tour_type", f"id {among}", (tours["tour_type"],)),
                        # recorded stories about them, or a husband's or wife's about their wedding (stories.py)
                        ("story", f"person_id {among} OR event_id IN ({events})", (ids,) * 4),
                        ("paper_person", f"person_id {among}", (ids,))]  # the papers they are linked to


def document_spec(image_id: int):
    """What marking a photo as a document, or saying it isn't one, may touch: the paper, its pages (historical.py),
    the photos that are its later pages, what it is a record of, and who is in it."""
    return lambda new: [("document", "image_id = ?", (image_id,)), ("citation", "image_id = ?", (image_id,)),
                        ("paper_page", "paper_id = ?", (image_id,)), ("paper_check", "image_id = ?", (image_id,)),
                        ("paper_person", "paper_id = ?", (image_id,)),
                        ("image", "id = ? OR page_of = ?", (image_id, image_id))]


def paper_spec(paper_id: int, image_ids=()):
    """What a change to a paper may touch, for Undo: the papers and their pages, the photos' page marks and the
    citations that pass from a paper put into another."""
    ids = json.dumps(sorted({paper_id, *image_ids}))
    every = "SELECT value FROM json_each(?)"
    return lambda new: [("document", f"image_id IN ({every})", (ids,)),
                        ("paper_page", f"paper_id IN ({every}) OR image_id IN ({every})", (ids, ids)),
                        ("image", f"id IN ({every}) OR page_of = ?", (ids, paper_id)),
                        ("paper_check", f"image_id IN ({every})", (ids,)),
                        ("citation", f"image_id IN ({every})", (ids,)),
                        ("paper_person", f"paper_id IN ({every})", (ids,))]  # who is on its pages, which move


def paper_people_spec(paper_id: int):
    """What saying who a paper names may touch, for Undo: its links to people (paper_cards.py)."""
    return lambda new: [("paper_person", "paper_id = ?", (paper_id,))]


def cert_name(cert, allowed_hosts, host: str) -> str:
    """A name to open the site by that its certificate is for (with this request's port), to suggest instead of an
    address the browser warns on: a listed host name it covers, else its own name, unless it is for every name under a
    domain (that domain itself is most likely the family's website, elsewhere)."""
    if cert is None:
        return ""
    names = [h for h in allowed_hosts if "*" not in h and https.covers(cert.names, h)]
    if not any(n.startswith("*.") for n in cert.names):
        names += [n for n in cert.names if not _is_address(n)]
    if not names:
        return ""
    port = host.rpartition(":")[2] if host.count(":") == 1 or "]:" in host else ""
    return f"{names[0]}:{port}" if port else names[0]


def _is_address(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def _both_forms(network: str) -> list[str]:
    """An IPv4 address or network as it is, and as it arrives where IPv6 is listened on too (::ffff:172.18.0.2): a
    proxy that wasn't known by that form would be taken for the visitor, at home for everyone behind it."""
    try:
        net = ipaddress.ip_network(network, strict=False)
    except ValueError:  # "*"
        return [network]
    return [network] if net.version == 6 else [network, f"::ffff:{net.network_address}/{96 + net.prefixlen}"]


class LiveProxyHeaders:
    """uvicorn's ProxyHeadersMiddleware, for the reverse proxies set now: the Settings page can change them."""

    def __init__(self, app, proxies):
        self.app, self.proxies, self.made = app, proxies, {}

    async def __call__(self, scope, receive, send):
        trusted = self.proxies() if scope["type"] in ("http", "websocket") else ()
        if not trusted:
            return await self.app(scope, receive, send)
        if trusted not in self.made:
            self.made = {trusted: ProxyHeadersMiddleware(self.app, trusted_hosts=[
                form for proxy in trusted for form in _both_forms(proxy)])}
        return await self.made[trusted](scope, receive, send)


def address_allowed(host: str, networks: list) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in n for n in networks)


def host_allowed(host_header: str, allowed: tuple[str, ...]) -> bool:
    """Whether a request's Host is an address, a name only a home network can have (one word, or ending in .lan,
    .local, .home.arpa...), or one of allowed_hosts ("*.example.com" for every name under it, "*" for any)."""
    host = host_header.strip().lower()
    if host.startswith("["):  # [IPv6]:port
        host = host[1:host.find("]")]
    elif host.count(":") == 1:
        host = host.rsplit(":", 1)[0]
    host = host.rstrip(".")
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if "." not in host or host.endswith(LAN_ONLY):
        return True
    return any(a == "*" or host == a or (a.startswith("*.") and host.endswith(a[1:])) for a in allowed)


def locate(cfg: Config, rel: str) -> str:
    """Where people's PCs find a folder or file of the share ('' for the share itself): under the network path of
    the source it is in (network_paths), else under share_path."""
    for folder, share in cfg.network_roots():
        if not folder or rel == folder or rel.startswith(folder + "/"):
            return network_path(share, rel[len(folder):].lstrip("/"))
    raise AssertionError("network_roots always ends with the share itself")


def net_folders(now: Config, sources) -> list[str]:
    """The folders a network path can be set for on the Settings page: the share itself, each source (in Docker),
    and the top folders of what is watched."""
    folders = {name for name, _ in sources} | {w.split("/")[0] for w in now.folders} | {f for f, _ in now.network_paths}
    return ["", *sorted(folders - {""}, key=str.lower)]


def media_path(cfg: Config, rel: str = "") -> str:
    """Where a folder of the share is as LineageBox reads it: in Docker, the mounted folder (/photos/local/Photos)."""
    return (cfg.share_root / rel).as_posix() if rel else cfg.share_root.as_posix()


def on_network(cfg: Config, rel: str) -> str:
    """Where people's PCs find a folder of the share, when that is somewhere else than where LineageBox reads it (a
    network path set in network_paths or share_path); else ''."""
    found = locate(cfg, rel)
    return "" if found.replace("\\", "/").rstrip("/") == media_path(cfg, rel).rstrip("/") else found


def network_path(share: str, rel: str) -> str:
    """Where a file is for people browsing the share: '\\\\nas\\photos\\2012\\x.jpg' for a Windows share."""
    if not rel:
        return share
    sep = "\\" if share.startswith("\\\\") or re.match(r"^[A-Za-z]:", share) else "/"
    return share.rstrip("\\/") + sep + rel.replace("/", sep)


def photos_per_watched(c, folders) -> dict[str, int]:
    out = {}
    for w in folders:
        out[w] = c.execute("""SELECT count(DISTINCT f.image_id) FROM file f WHERE NOT f.missing
                              AND f.image_id IS NOT NULL AND f.path LIKE ? ESCAPE '!'""",
                           (catalog.under(w),)).fetchone()[0]
    return out


def photos_text(n: int) -> str:
    return f"{n:,} photo" + ("" if n == 1 else "s")


def name_choices(c) -> list[dict]:
    """Everyone with a name, for the boxes names are typed in (app.js suggests from it): with their face, photos,
    years, relationship and other names, so that two people of the same name can be told apart."""
    shown = {p["id"]: p for p in catalog.people(c)}
    years: dict[int, dict[str, str]] = {}
    for pid, tag, when, sort in c.execute("""SELECT person_id, tag, date, sort_date FROM event WHERE sort_date NOT NULL
                                             AND person_id IS NOT NULL AND tag IN ('BIRT', 'DEAT')"""):
        years.setdefault(pid, {})[tag] = events.year_words(when, sort)
    kin, also = kin_labels(c), dict(c.execute(
        "SELECT person_id, group_concat(name, ' · ') FROM person_name GROUP BY person_id"))
    out = []
    for pid, name in c.execute("SELECT id, name FROM person ORDER BY name COLLATE NOCASE"):
        y = years.get(pid, {})
        life = f"{y.get('BIRT', '')}–{y['DEAT']}" if "DEAT" in y else f"born {y['BIRT']}" if "BIRT" in y else ""
        p = shown.get(pid)
        out.append({"id": pid, "name": name, "face": p["cover_face"] if p else None, "photos": p["photos"] if p else 0,
                    "about": " · ".join(filter(None, (kin.get(pid), life))), "also": also.get(pid) or ""})
    return out


def image_or_404(c, image_id: int) -> None:
    if catalog.image(c, image_id) is None:
        raise HTTPException(404, "No such image")


def kin_labels(c) -> dict[int, str]:
    """person id -> what they are to the person marked as "me" (nothing for "me" themselves)."""
    ego = family.me(c)
    if ego is None:
        return {}
    return {pid: k.label for pid, k in family.relations_to(family.load(c), ego).items() if pid != ego}


def others_by_whose(g) -> list[tuple[str, list[int]]]:
    """The Family page's friends and others, one heading each: "Emma's pets" over Rex, Daisy and Biscuit."""
    groups: dict[tuple[str, int], list[int]] = {}
    for p, of, kind in g.relations:
        groups.setdefault((kind, of), []).append(p)
    return [(f"{g.name(of)}'s {family.plural(kind)}", sorted(ids, key=g.name))
            for (kind, of), ids in sorted(groups.items(), key=lambda kv: (kv[0][0], g.name(kv[0][1])))]


def cover_faces(named) -> dict[int, int]:
    """person id -> the face shown for them (people with no faces have none)."""
    return {p["id"]: p["cover_face"] for p in named}


def together_faces(c, v: access.Viewer, face_id: int, ids: list[int]) -> list[int]:
    """The other faces of a video that an answer on Name faces covers along with its face (the ticked ones under the
    card, people.video_group_of): each must be a face of the same video that the viewer sees and may change. Only
    those still unnamed and not set aside are kept, as it is now: a card opened earlier never undoes a name or a
    decision someone made since."""
    f = catalog.face(c, face_id)
    if f is None:
        raise HTTPException(404, "No such face")
    out = []
    for other in dict.fromkeys(ids):
        g = catalog.face(c, other)
        if g is None:
            raise HTTPException(404, "No such face")
        if g["image_id"] != f["image_id"] or g["frame"] is None:
            raise HTTPException(400, "Those faces aren't all from the same video.")
        face_to_change(c, v, other)
        if other != face_id and g["person_id"] is None and g["assigned_by"] is None:
            out.append(other)
    return out


class TogetherBody(BaseModel):
    """What an answer on a card with more faces of its video under it also covers: the ticked ones."""
    together: list[int] = Field(default_factory=list, max_length=300)


class NameBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    name_id: int | None = None  # the person picked from the name box's suggestions (two may have the same name)


class CardNameBody(NameBody, TogetherBody):
    """A name typed on Name faces' card."""


def same_group(c, cluster_id: int, faces: list[int]) -> None:
    """Groups are renumbered whenever faces are regrouped (new photos, "Find more photos"). The People page sends
    the clearest faces it showed for the group, so a page opened before a regroup cannot name whichever group now has
    the old number. One of them still in the group is enough: faces that don't belong can be taken out one by one."""
    row = c.execute(f"SELECT 1 FROM face WHERE cluster_id = ? AND id IN ({','.join('?' * len(faces))}) LIMIT 1",
                    (cluster_id, *faces)).fetchone()
    if row is None:
        raise HTTPException(409, "The face groups were updated since this page was opened. Reload it and try again.")


class RenameBody(NameBody):
    merge: bool = False  # yes, make the two one person (asked first: rename_person)


class MergeBody(BaseModel):
    into: int


class FacesBody(BaseModel):
    """Faces suggested as someone: yes are them, no are not."""
    yes: list[int] = Field(default=[], max_length=1000)
    no: list[int] = Field(default=[], max_length=1000)


class LinkBody(BaseModel):
    word: str = Field(min_length=1, max_length=40)   # mother, son, ex-wife, coworker...
    name: str = Field(min_length=1, max_length=80)   # someone new is added to the catalog
    name_id: int | None = None                      # who was picked from the suggestions, if anyone
    with_parent: str = ""                           # a child's other parent
    checked: bool = False                           # the word is meant as it is, a family word misspelled or not


class SexBody(BaseModel):
    sex: str = ""


class DetailsBody(BaseModel):
    birth_date: str = ""
    deceased: list[str] = []


class EventBody(BaseModel):
    """What isn't sent (None) stays as it is. An import may have written more than events.save takes when typed, and
    the form sends it back: what is typed is measured there."""
    id: int | None = None
    tag: str = Field(min_length=3, max_length=4)
    date: str | None = Field(None, max_length=1_000)
    place: str | None = Field(None, max_length=10_000)
    type: str | None = Field(None, max_length=10_000)
    note: str | None = Field(None, max_length=1_000_000)
    partner: str | int = ""  # a couple's event: the partner's id
    together: str | int | None = None  # the same for an "other event" being added, which may be theirs alone ("")


class NamePartsBody(BaseModel):
    given: str = Field("", max_length=120)
    surname: str = Field("", max_length=120)
    type: str = "birth"


class PlaceBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    query: str = Field("", max_length=200)


class PlaceConfirmBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    right: bool = True


class DocumentBody(BaseModel):
    kind: str = Field(min_length=1, max_length=60)
    title: str = Field("", max_length=200)


class CitationBody(BaseModel):
    target: str = Field(min_length=3, max_length=20)


class GroupBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    also: list[int] | None = Field(None, max_length=500)  # their family to put in it too, as ticked (none: only them)


class OtherNameBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: str
    checked: bool = False  # a name of one word, asked about (events.whole_name) and sent back as it was answered


class StoryBody(BaseModel):
    """A person's life story, or their notes: only what is sent changes."""
    biography: str | None = Field(None, max_length=20000)
    notes: str | None = Field(None, max_length=1_000_000)  # an imported tree's notes can be long: editing must work


class PortraitBody(BaseModel):
    face_id: int | None = None  # None: picked as before, the clearest named face


class SourceBody(BaseModel):
    """A written source cited for someone or one of their events: one already here (source_id), or a new one."""
    source_id: int | None = None
    title: str = Field("", max_length=200)
    author: str = Field("", max_length=120)
    publication: str = Field("", max_length=200)
    note: str = Field("", max_length=4000)
    target: str = Field(min_length=3, max_length=20)  # p:<person id> or e:<event id>
    page: str = Field("", max_length=300)


class SourceEditBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    author: str = Field("", max_length=120)
    publication: str = Field("", max_length=200)
    note: str = Field("", max_length=4000)


class PediBody(BaseModel):
    """How a child belongs to a parent: birth, adopted or foster."""
    child: int
    parent: int
    kind: str


class UnlinkBody(BaseModel):
    kind: str = ""
    a: int
    b: int
    what: str = ""


class MeBody(BaseModel):
    person_id: int


class RelayBody(BaseModel):
    """What the free-address service handed back after a # (names/google.py), as /auth/google/relay's page sends it."""
    id_token: str = Field("", max_length=8000)
    state: str = Field("", max_length=100)
    error: str = Field("", max_length=100)


class LocalBody(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    code: str = Field(min_length=6, max_length=12)
    next: str = Field("/", max_length=NEXT_MOST)


class DemoBody(BaseModel):
    next: str = Field("/", max_length=NEXT_MOST)
    admin: bool = False  # Sign in as an admin (a locked-down one, demo.py)


class CodeBody(BaseModel):
    code: str = Field(min_length=1, max_length=12)


class PasskeyStart(BaseModel):
    next: str = Field("/", max_length=NEXT_MOST)


class PasskeyBody(BaseModel):
    """What the browser answered (navigator.credentials.create or get), as WebAuthn's JSON; passkeys.py reads it."""
    credential: dict


class InviteBody(BaseModel):
    """The token of an admin's link for making a passkey, from after the link's #."""
    token: str = Field(min_length=10, max_length=100)


class PasskeyName(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class AccountBody(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    name: str = Field("", max_length=80)       # who they are in the family tree
    name_id: int | None = None
    role: str = "member"


class AccountChange(BaseModel):
    name: str = Field("", max_length=80)
    name_id: int | None = None
    role: str = ""
    disabled: bool | None = None


class RuleBody(BaseModel):
    """An exception on an account: someone also shown (show) or not, alone or with their family (branch)."""
    name: str = Field(min_length=1, max_length=80)
    name_id: int | None = None
    show: bool = True
    branch: bool = False


class HiddenBody(BaseModel):
    hidden: bool = True


class ShareBody(BaseModel):
    """One folder, photo, tour or album (only one of the ids), and whom with: an account's id, or "everyone"."""
    folder_id: int | None = None
    image_id: int | None = None
    tour_id: int | None = None
    album_id: int | None = None
    to: str = Field(min_length=1, max_length=20)


class UndoSinceBody(BaseModel):
    account_id: int
    since: int  # the first change to undo; every later one of theirs goes too


class SameBody(BaseModel):
    added: int
    other: int
    keep_seeing: bool = True


class SeeAsBody(BaseModel):
    account_id: int


class TurnBody(BaseModel):
    degrees: int  # clockwise: 90, 180 or 270


class ImageIds(BaseModel):
    image_ids: list[int] = Field(min_length=1, max_length=5000)
    reason: str = Field("selected on a cleanup page", min_length=1, max_length=200)


class Selection(ImageIds):
    """Photos ticked on a browsing page, and what was typed in its bar."""
    add_tag: str = Field("", max_length=80)
    person: str = Field("", max_length=80)
    person_id: int | None = None  # who was picked from the suggestions for person
    date: str = Field("", max_length=80)


class DateBody(BaseModel):
    """A photo's date as typed (see dates.photo_date); empty for its automatic date again."""
    date: str = Field("", max_length=80)


class TagBody(BaseModel):
    tag: str = Field(min_length=1, max_length=80)


class CheckBody(BaseModel):
    key: str = Field(min_length=1, max_length=120)  # a problem on Cleanup → Family tree


class FolderBody(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


class AddressBody(BaseModel):
    """Settings → Address and HTTPS → Free address: for outside the house or the home network only, this machine's
    home-network address (for the latter), the port people use, and the name chosen from those offered ("" for any)."""
    mode: str = Field("outside", pattern="^(outside|home)$")
    home: str = Field("", max_length=45)
    port: int = Field(443, ge=1, le=65535)
    name: str = Field("", max_length=40, pattern="^[a-z-]*$")


def moved_answer(result: cleanup.Moved, v: access.Viewer | None = None, files: bool = False, back: bool = False) -> dict:
    """What moving files to the Removed folder did, or (back) moving them out of it, and what is said of it at the
    foot of the page: it isn't on Recent changes, so it says where they are and who can put them back. files: said of
    files, not photos (a copy of a photo that stays)."""
    out = {"moved": result.moved, "errors": result.errors[:50], "more_errors": max(0, len(result.errors) - 50)}
    if not result.moved:
        return out
    n = f"{result.moved:,} file{'' if result.moved == 1 else 's'}"
    if not files:
        n = photos_text(len(result.photos)) + (f" ({n})" if result.moved != len(result.photos) else "")
    if back:
        return out | {"message": f"Put {n} back where {'it was' if result.moved == 1 else 'they were'}."}
    them = "it" if result.moved == 1 else "them"
    who = f"An admin can put {them} back." if v and v.limited else f"Cleanup → Removed puts {them} back."
    return out | {"message": f"Moved {n} to Removed. {who}"}


def attachment(name: str) -> str:
    """Content-Disposition for a download, whatever letters its name has (a tour named after Łukasz): the name in
    UTF-8, with a plain one for programs that don't read it. Headers themselves can only hold Latin-1."""
    plain = re.sub(r"[^A-Za-z0-9 ._()-]+", "", name).strip(" .") or "download"
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}"


def plain_error(errors) -> str:
    """The first thing FastAPI found wrong with a request, as a sentence for the person who sent it."""
    if not errors:
        return "Something sent with that didn't fit. Reload the page and try again."
    e = errors[0]
    field = next((p for p in reversed(e.get("loc") or ()) if isinstance(p, str) and p not in ("body", "query",
                                                                                              "path", "header")), "")
    what = field.replace("_", " ").capitalize() or "What was sent"
    limits, kind = e.get("ctx") or {}, e.get("type", "")
    if kind == "string_too_long":
        return f"{what} is too long: at most {limits.get('max_length')} characters."
    if kind == "string_too_short":
        return f"{what} is too short: at least {limits.get('min_length')} characters."
    if kind == "too_long":
        return f"That's too many at once: at most {limits.get('max_length'):,}. Do it in parts."
    if kind == "missing":
        return f"{what} is missing."
    if kind.startswith(("int_", "float_")):
        return f"{what} should be a number."
    return f"{what}: {e.get('msg', 'not right')}."


def catalog_trouble(e: sqlite3.OperationalError) -> str | None:
    """What to say when the catalog can't be used just now: it stayed locked past the busy timeout, the disk did not
    answer, or it belongs to another user than the one LineageBox runs as. None for anything else, a real error."""
    if "locked" in str(e):
        return "The catalog is busy saving other changes. Try again in a moment."
    if "disk I/O" in str(e):
        return "The photo disk did not answer (it may be busy with a big copy). Try again in a moment."
    if "readonly" in str(e):
        return ("The catalog can't be saved: its folder belongs to another user than the one LineageBox runs "
                "as. See Users and permissions in docs/install.md.")
    return None


def from_app(x_requested_with: str = Header("")) -> None:
    """Changes only come from this app's own scripts: browsers cannot add this header to a cross-site request
    without a CORS preflight, which this app never grants."""
    if x_requested_with != "lineagebox":
        raise HTTPException(403)


def derivative(path: Path | None, media_type: str) -> FileResponse:
    if path is None or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type=media_type, headers=IMMUTABLE)


def years_of(s, v: access.Viewer, c, person_id: int, portraits: bool = False) -> list:
    """Someone's faces a year (face_years.years), kept 10 minutes for each viewer (s: the Site): half a second for
    someone in 10,000 photos on a small router, asked for by Through the years, each way of picking, and the panel on
    their Home. A change anywhere (a face named or taken off) works them out again."""
    return s.keep(v, ("face years", person_id, portraits), 600,
                  lambda: face_years.years(c, person_id, s.cfg.preview_size, portraits=portraits))
