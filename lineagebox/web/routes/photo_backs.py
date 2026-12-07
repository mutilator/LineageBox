"""Cleanup → Backs of prints (admins; photo_backs.py): the backs of prints scanned front and back, with what the AI read
on each and its fronts, to check one at a time: the date box starts with the date read on the back, or else the
photo's own, and Apply date gives it to the photo. The back then goes to the Removed folder unless it is unticked;
one with more written on it than a date is always kept.

- GET /cleanup/backs?show=dated|more|blank&page=: a list of backs: only a date; more than a date; nothing written.
- GET /back/{image_id}/writing: the writing on a back, cut out and turned the right way up.
- POST /api/backs/{image_id}/date: the photo's date, as read or put right: its fronts get it; then, with remove, the
  back goes to the Removed folder (never one with more written on it). Either way it is off the list. With ignore,
  the date read on the back is wrong and the photo's own is right: the fronts the back dated get their own date back
  (a date set by hand stays).
"""
import io
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from lineagebox import changes, cleanup, dates, photo_backs
from lineagebox.web.common import ADMIN, dates_spec, from_app, moved_answer
from lineagebox.web.deps import con, page, paging, site, viewer, writer
from lineagebox.web.site import Site

router = APIRouter()
ACCESS = {
    "/cleanup/backs": ADMIN,
    "/back/{image_id}/writing": ADMIN,
    "/api/backs/{image_id}/date": ADMIN,
}
TABS = {"dated": "Only a date", "more": "More written", "blank": "Nothing written"}


class BackDate(BaseModel):
    date: str = Field("", max_length=80)
    remove: bool = False  # the back goes to the Removed folder (never one with more written on it)
    ignore: bool = False  # Ignore date read: the back is taken to say no date, whatever the box holds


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
                on=now.photo_backs)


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


@router.post("/api/backs/{image_id}/date", dependencies=[Depends(from_app)])
def apply_date(image_id: int, body: BackDate, v=Depends(viewer), c=Depends(con), w=Depends(writer),
               s: Site = Depends(site)):
    """The photo's date, checked: its fronts get it in the catalog and in their files (unless they have it already),
    and the back is off the list. With remove, it goes to the Removed folder too, unless more is written on it. With
    ignore, the date read on the back is set aside: its fronts keep, or get back, their own."""
    r = _back(c, image_id)
    date = "" if body.ignore else body.date
    what = ("Set aside the date read on the back of a print" if body.ignore
            else f"Dated a photo by the back of its print: {date or 'no date'}")
    with changes.tracking(w, v, "dates", what, _spec(c, image_id)) as kept:
        span, changed = photo_backs.fix(w, image_id, date)
    if body.ignore:
        front = next(iter(photo_backs.fronts(w, image_id)), None)
        own = front and dates.box_text(front["taken_at"], front["taken_at_source"], front["date_text"])
        said = (f"The date read on the back is ignored: its photo is dated {own}." if own
                else "The date read on the back is ignored.")
    elif not changed:
        said = f"Its photo stays dated {span.text}." if span else "Its photo keeps its date."
    else:
        said = f"Dated its photo {span.text}." if span else "Its photo has its own date again."
    if not body.remove or r["more"]:
        return {"message": said, "undo": kept.id, "reload": True}
    moved = cleanup.remove_images(w, s.live(c), [image_id], "the back of a print, its date given to its front")
    return {**moved_answer(moved), "message": f"{said} The back is in the Removed folder.", "undo": kept.id,
            "reload": True}
