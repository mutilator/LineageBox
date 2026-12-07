"""Suggesting photos for removal (removal.py): family members suggest, admins decide.

- POST /api/images/suggest-removal {image_ids, reason}: a family member suggests removing photos they see, from a
  Cleanup list (reason: which), a photo's page or the tick-photos bar. One change, to undo.
- GET /cleanup/suggested?page=: admins: the photos suggested, the latest first, each with who suggested it and from
  where. The tick-photos bar moves the ticked ones to Removed or keeps them; either takes them off the list.
"""
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from lineagebox import accounts, changes, removal
from lineagebox.web.common import ADMIN, MEMBER, ImageIds, from_app, images_or_404, photos_text
from lineagebox.web.deps import con, page, paging, viewer, writer
from lineagebox.web.routes.face_checks import in_catalog

router = APIRouter()
ACCESS = {
    "/cleanup/suggested": ADMIN,
    "/api/images/suggest-removal": MEMBER,  # a family member's: an admin moves photos to Removed instead
}


@router.post("/api/images/suggest-removal", dependencies=[Depends(from_app)])
def suggest_removal(body: ImageIds, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """The ticked photos, for an admin to remove or keep (Cleanup → Suggested for removal)."""
    if not v.limited:
        raise HTTPException(400, "An admin moves photos to the Removed folder: there is no one to suggest it to.")
    images_or_404(c, v, body.image_ids)
    ids = in_catalog(c, body.image_ids)
    if not ids:
        raise HTTPException(404, "No such photo")
    picked = ("removal_suggestion", "account_id = ? AND image_id IN (SELECT value FROM json_each(?))",
              (v.account_id, json.dumps(ids)))
    with changes.tracking(w, v, "photos", f"Suggested removing {photos_text(len(ids))}", lambda _: [picked]) as kept:
        removal.suggest(w, v.account_id, ids, body.reason)
    return {"undo": kept.id, "message": f"Suggested for removal: {photos_text(len(ids))}. An admin will look at "
                                        f"{'it' if len(ids) == 1 else 'them'}."}


@router.get("/cleanup/suggested", response_class=HTMLResponse)
def suggested_page(request: Request, pg: int = Query(1, alias="page", ge=1), per: str | None = None,
                   c=Depends(con)):
    """The photos family members suggested for removal, a page at a time."""
    found = removal.waiting(c)
    p = paging(request, "suggested", pg, per, "100")
    p.total = len(found)
    p.pg = min(p.pg, p.pages)  # past the end (the last ones were just removed): its last page
    names = {a["id"]: a["person_name"] or a["email"] for a in accounts.everyone(c)}
    return page(request, "cleanup_suggested.html", nav="cleanup", photos=found[p.offset:p.offset + p.size],
                paging=p, names=names, people=len({b["account_id"] for f in found for b in f["by"]}))
