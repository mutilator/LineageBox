"""Slideshow music (music.py): the page that lists the tracks played behind slideshows, the tracks themselves, and
someone's own tracks added, renamed, shared with everyone (admins) or taken away."""
import secrets

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from lineagebox import music, uploads
from lineagebox.web.common import MEMBER, PRIVATE, from_app
from lineagebox.web.deps import page, site, viewer
from lineagebox.web.site import Site

router = APIRouter()
ACCESS = {
    "/music": MEMBER,
    "/music/{track_id}": MEMBER,
    "/api/music": MEMBER,
    "/api/music/built-in": MEMBER,
    "/api/music/{track_id}": MEMBER,
    "/api/music/{track_id}/remove": MEMBER,
}
BODIES = {"/api/music": None}  # a track, read in pieces to music.MOST_MB


@router.get("/music", response_class=HTMLResponse)
def music_page(request: Request, v=Depends(viewer), s: Site = Depends(site)):
    with s.own_con() as c:
        heard = music.heard(c, v.account_id)
        everyone_else = music.others(c, v.account_id) if v.admin else []
        on = music.built_in_on(c, v.account_id)
    return page(request, "music.html", nav="tours", built=music.built_in(), on=on,
                mine=[t for t in heard if t["own"]], shared=[t for t in heard if not t["own"] and not t["built_in"]],
                others=everyone_else, most_mb=music.MOST_MB, kinds=", ".join(sorted(music.KINDS)))


@router.get("/music/{track_id}")
def own_track(track_id: int, v=Depends(viewer), s: Site = Depends(site)):
    with s.own_con() as c:
        row = music.track(c, track_id)
    if not music.may_hear(row, v.account_id, v.admin) or not music.path_of(s.cfg, row).is_file():
        raise HTTPException(404)
    return FileResponse(music.path_of(s.cfg, row), media_type=music.KINDS.get(
        "." + row["file"].rpartition(".")[2], "application/octet-stream"), headers=PRIVATE)


@router.post("/api/music", dependencies=[Depends(from_app)])
async def add_track(request: Request, name: str = Query(min_length=1, max_length=200), v=Depends(viewer),
                    s: Site = Depends(site)):
    """A track of their own, as the request's body: it plays behind their slideshows from now on."""
    if v.seeing_as:
        raise HTTPException(403, "Nothing can be changed while seeing the site as someone else.")
    if not s.upload_tries.allow(str(v.account_id or 0)):
        raise HTTPException(429, "That's a lot of files at once: wait an hour, then go on.")
    most = music.MOST_MB * 2**20
    size = int(request.headers.get("content-length") or 0)
    if size > most:
        raise HTTPException(413, f"A track can be up to {music.MOST_MB} MB.")
    if "." + name.rpartition(".")[2].lower() not in music.KINDS:
        raise music.Problem(f"{name}: only {', '.join(sorted(music.KINDS))} files play in browsers.")
    into = music.folder(s.cfg)
    into.mkdir(parents=True, exist_ok=True)
    part = into / f".{secrets.token_hex(8)}{'.' + name.rpartition('.')[2].lower()}"
    try:
        await uploads.receive(request.stream(), part, most, size)
    except uploads.TooBig:
        raise HTTPException(413, f"A track can be up to {music.MOST_MB} MB.") from None
    found = await run_in_threadpool(keep_track, s, v.account_id, name, part)
    return {"message": f"{found['name']} is there already." if found["already"]
            else f"Added {found['name']}: it plays behind your slideshows now.", "reload": True}


def keep_track(s: Site, account_id: int | None, name: str, part) -> dict:
    """The track received, looked at and kept: in a thread of its own, as the site answers nobody else meanwhile when
    it is done where requests are taken in."""
    with s.own_con() as c:
        return music.add(c, s.cfg, account_id, name, part)


class ChoiceBody(BaseModel):
    on: bool


@router.post("/api/music/built-in", dependencies=[Depends(from_app)])
def choose_built_in(body: ChoiceBody, v=Depends(viewer), s: Site = Depends(site)):
    """Whether LineageBox's own tracks play behind their slideshows too."""
    with s.own_con() as c:
        music.set_built_in(c, v.account_id, body.on)
    return {"reload": True}


def _theirs(c, v, track_id: int):
    """A track they may change: their own, or (an admin) anyone's."""
    row = music.track(c, track_id)
    if row is None or not (v.admin or (row["account_id"] == v.account_id and row["account_id"] is not None)
                           or (row["account_id"] is None and v.account_id is None)):
        raise HTTPException(404, "No such track")
    return row


class TrackBody(BaseModel):
    name: str | None = Field(None, max_length=100)
    everyone: bool | None = None


@router.post("/api/music/{track_id}", dependencies=[Depends(from_app)])
def change_track(track_id: int, body: TrackBody, v=Depends(viewer), s: Site = Depends(site)):
    """Rename a track, or (an admin) have it play behind everyone's slideshows."""
    with s.own_con() as c:
        _theirs(c, v, track_id)
        if body.everyone is not None and not v.admin:
            raise HTTPException(403, "Only an admin plays a track for everyone.")
        music.change(c, track_id, body.name, body.everyone)
    return {"reload": True}


@router.post("/api/music/{track_id}/remove", dependencies=[Depends(from_app)])
def remove_track(track_id: int, v=Depends(viewer), s: Site = Depends(site)):
    with s.own_con() as c:
        row = _theirs(c, v, track_id)
        music.remove(c, s.cfg, track_id)
    return {"message": f"{row['name']} was taken away.", "reload": True}
