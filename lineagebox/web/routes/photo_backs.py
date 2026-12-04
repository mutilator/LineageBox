"""Cleanup → Backs of prints (admins; photo_backs.py): the backs of prints scanned front and back, with what the AI read
on each and its fronts, to check. A back with nothing but a date on it goes to the Removed folder once its date is
said to be right or put right, as does one with nothing written by hand; one with more written on it is kept.

- GET /cleanup/backs?show=dated|more|blank&page=: a list of backs: only a date; more than a date; nothing written.
- GET /back/{image_id}/writing: the writing on a back, cut out and turned the right way up.
- POST /api/backs/remove: the ticked backs' dates are right (or they have none): to the Removed folder.
- POST /api/backs/{image_id}/date: the date it says, put right: its fronts get it; then removed, unless keep.
- POST /api/backs/{image_id}/keep: its date is right, and it stays: off the list.
- POST /api/backs/{image_id}/read: the AI reads it again, now.
"""
import io
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from lineagebox import changes, cleanup, clock, paper_reading, photo_backs
from lineagebox.web.common import ADMIN, ImageIds, dates_spec, from_app, moved_answer
from lineagebox.web.deps import con, page, paging, site, viewer, writer
from lineagebox.web.site import Site

router = APIRouter()
ACCESS = {
    "/cleanup/backs": ADMIN,
    "/back/{image_id}/writing": ADMIN,
    "/api/backs/remove": ADMIN,
    "/api/backs/{image_id}/date": ADMIN,
    "/api/backs/{image_id}/keep": ADMIN,
    "/api/backs/{image_id}/read": ADMIN,
}
TABS = {"dated": "Only a date", "more": "More written", "blank": "Nothing written"}


class BackDate(BaseModel):
    date: str = Field("", max_length=80)
    keep: bool = False  # keep the back in the photo folders


def _back(c, image_id: int):
    """A back that is still in the photo folders, with its reading."""
    r = photo_backs.reading(c, image_id)
    if r is None or not c.execute("SELECT 1 FROM photo_back WHERE back_id = ?", (image_id,)).fetchone():
        raise HTTPException(404, "No such back of a print")
    return r


def _spec(c, back_id: int):
    """The rows putting a back's date right changes: its fronts' dates, what it gave them, and its reading."""
    fronts = json.dumps([f["id"] for f in photo_backs.fronts(c, back_id)])
    return lambda new: [*dates_spec(json.loads(fronts))(new),
                        ("photo_back", "back_id = ?", (back_id,)), ("back_reading", "image_id = ?", (back_id,))]


@router.get("/cleanup/backs", response_class=HTMLResponse)
def backs_page(request: Request, show: str = "dated", pg: int = Query(1, alias="page", ge=1), per: str | None = None,
               c=Depends(con), s: Site = Depends(site)):
    if show not in TABS:
        show = "dated"
    counts = photo_backs.counts(c)
    p = paging(request, "photo_backs", pg, per, "25")
    p.total = counts[show]
    p.pg = min(p.pg, p.pages)  # past the end (the last ones were just removed): its last page
    now = s.live(c)
    return page(request, "cleanup_backs.html", nav="cleanup", show=show, tabs=TABS, counts=counts,
                backs=photo_backs.listed(c, show, p.size, p.offset), paging=p, page_query={"show": show},
                on=now.photo_backs, ai_on=now.describe_enabled)


@router.get("/back/{image_id}/writing")
def back_writing(image_id: int, c=Depends(con), s: Site = Depends(site)):
    """The writing on a back as the AI was shown it: cut out of its preview and turned the right way up."""
    from PIL import Image

    r = _back(c, image_id)
    if not r["box"]:
        raise HTTPException(404, "Nothing is written on it")
    row = c.execute("SELECT sha256 FROM image WHERE id = ?", (image_id,)).fetchone()
    try:
        with Image.open(s.live(c).preview_path(row["sha256"])) as im:
            cut = photo_backs.cut_out(im, json.loads(r["box"]), r["turn"])
    except OSError:
        raise HTTPException(404, "Its preview isn't made yet") from None
    cut.thumbnail((900, 900))
    out = io.BytesIO()
    cut.save(out, "JPEG", quality=85)
    return Response(out.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@router.post("/api/backs/remove", dependencies=[Depends(from_app)])
def remove_backs(body: ImageIds, c=Depends(con), w=Depends(writer), s: Site = Depends(site)):
    """The ticked backs have nothing but a date on them, read right, or nothing written at all: to the Removed
    folder (Cleanup → Removed puts them back). A back with more written on it is never removed here."""
    ids = [r[0] for r in c.execute("""SELECT image_id FROM back_reading WHERE NOT more AND image_id IN
                                      (SELECT value FROM json_each(?))
                                      AND EXISTS (SELECT 1 FROM photo_back p WHERE p.back_id = image_id)""",
                                   (json.dumps(body.image_ids),))]
    if not ids:
        raise HTTPException(404, "No such back of a print")
    w.executemany("UPDATE back_reading SET checked = 'right', checked_at = ? WHERE image_id = ?",
                  ((clock.now(), i) for i in ids))
    w.commit()
    return moved_answer(cleanup.remove_images(w, s.live(c), ids, "backs of prints, their dates given to their fronts"))


@router.post("/api/backs/{image_id}/date", dependencies=[Depends(from_app)])
def fix_date(image_id: int, body: BackDate, v=Depends(viewer), c=Depends(con), w=Depends(writer),
             s: Site = Depends(site)):
    """The date the back says, put right (or none, with no text): its fronts get it in the catalog and in their files,
    unless someone has dated one by hand otherwise. Then the back goes to the Removed folder, unless keep (or more is
    written on it)."""
    r = _back(c, image_id)
    with changes.tracking(w, v, "dates", f"Put right the date on the back of a print: {body.date or 'none'}",
                          _spec(c, image_id)) as kept:
        span = photo_backs.fix(w, image_id, body.date)
    said = f"Dated its photo {span.text}." if span else "Its photo has its own date again."
    if body.keep or r["more"]:
        return {"message": said, "undo": kept.id, "reload": True}
    moved = cleanup.remove_images(w, s.live(c), [image_id], "the back of a print, its date given to its front")
    return {**moved_answer(moved), "message": f"{said} The back is in the Removed folder.", "undo": kept.id,
            "reload": True}


@router.post("/api/backs/{image_id}/keep", dependencies=[Depends(from_app)])
def keep_back(image_id: int, c=Depends(con), w=Depends(writer)):
    """Its date is right as read (or it has none), and it stays in the photo folders: off the list."""
    _back(c, image_id)
    w.execute("UPDATE back_reading SET checked = 'kept', checked_at = ? WHERE image_id = ?", (clock.now(), image_id))
    w.commit()
    return {}


@router.post("/api/backs/{image_id}/read", dependencies=[Depends(from_app)])
def read_back(image_id: int, c=Depends(con), w=Depends(writer), s: Site = Depends(site)):
    """The AI reads the back again, now (it first forgets who checked it), and its fronts get what it reads."""
    _back(c, image_id)
    cfg = s.live(c)
    w.execute("UPDATE back_reading SET checked = NULL, checked_at = NULL WHERE image_id = ?", (image_id,))
    r = photo_backs.read(w, cfg, image_id, paper_reading.client_for(cfg))
    if r["paper"] < photo_backs.PAPER:
        return {"message": "It isn't the back of a print: it is a photo of its own.", "reload": True}
    if not r["box"]:
        return {"message": "Nothing is written on it.", "reload": True}
    return {"message": f"It says {r['written']}." if r["written"] else "No date is written on it.", "reload": True}
