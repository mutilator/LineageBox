"""Photo tours: the list, suggestions, the wizard, a tour and its slideshow (and saved as a video), and kinds of
tours."""
import dataclasses
import json
import re
import time
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from lineagebox import (access, accounts, albums, catalog, dates, music, search, sharing, slideshow, tour_suggestions,
                        tours)
from lineagebox.web.common import (ADMIN, MEMBER, PRIVATE, attachment, cover_faces, from_app, own_tour, people_or_404,
                                   share_panel)
from lineagebox.web.deps import con, page, site, viewer, writer
from lineagebox.web import pieces  # a tour's photos a piece at a time
from lineagebox.web.site import Site

router = APIRouter()
ACCESS = {
    "/tours": MEMBER,
    "/tours/suggested": MEMBER,
    "/tours/try": MEMBER,
    "/tours/new": MEMBER,
    "/tour/{tour_id}": MEMBER,
    "/tour/{tour_id}/edit": MEMBER,
    "/api/tours/preview": MEMBER,
    "/api/tours": MEMBER,
    "/api/tours/{tour_id}": MEMBER,
    "/api/tours/{tour_id}/delete": MEMBER,
    "/api/tours/{tour_id}/video": MEMBER,
    "/tour/{tour_id}/video": MEMBER,
    "/download/tour/{tour_id}/video": MEMBER,
    "/settings/tour-types/{type_id}": ADMIN,
    "/api/tour-types": ADMIN,
    "/api/tour-types/{type_id}": ADMIN,
    "/api/tour-types/{type_id}/delete": ADMIN,
}


def maker_photos(s: Site, t: dict) -> list[dict]:
    """A tour's photos as its maker's own part of the family and uploads have them: what sharing it shares. An admin's
    tour picks from everything; photos others shared with a member are not passed on."""
    with s.own_con() as c:
        maker = accounts.get(c, t["account_id"]) if t["account_id"] is not None else None
        if maker is not None and maker["role"] != "admin":
            access.scope(c, s.viewers.get(c, dict(maker), shared=False))
        return tours.photos(c, t["spec"], s.live(c).blurry_below, seed=t["id"])


def again(s: Site, v: access.Viewer) -> access.Viewer:
    """A member's view worked out anew, now that what is shared with them changed."""
    if v.admin:
        return v
    with s.own_con() as c:
        return dataclasses.replace(s.viewers.get(c, dict(v.account)), seeing_as=v.seeing_as)


def shown(s: Site, v: access.Viewer, c, w, t: dict) -> tuple[list[dict], access.Viewer]:
    """A tour's photos for whoever is looking, and their view as it is now: picked from what they see, or, from a tour
    someone shared with them, those its maker has (maker_photos). A shared tour's photos are kept again each time it
    is shown (sharing.remember); when that changes what they may see, their view is worked out again."""
    theirs = v.admin or t["account_id"] == v.account_id
    if theirs:
        chosen = tours.photos(c, t["spec"], s.live(c).blurry_below, seed=t["id"])
        if not sharing.seen_by_others(w, "tour", t["id"], t["account_id"]):
            return chosen, v
        # what they pick from is what its maker has: an admin's own tour (theirs, the admins' or another admin's), or
        # a member with nothing shared with them
        maker = accounts.get(w, t["account_id"]) if t["account_id"] is not None else None
        same = (v.admin and (maker is None or maker["role"] == "admin")) or (v.limited and not v.granted)
        kept = chosen if same else maker_photos(s, t)
    else:
        chosen = kept = maker_photos(s, t)
    if sharing.remember(w, t["id"], [p["id"] for p in kept]):
        s.viewers.changed()
        v = again(s, v)
    return (chosen if theirs else [p for p in chosen if v.sees_image(p["id"])]), v


@router.get("/tours", response_class=HTMLResponse)
def tours_page(request: Request, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """Their own tours (an admin's: every tour), and those others shared with them."""
    saved = tours.tours(c)
    shared = {r[0] for r in w.execute("SELECT DISTINCT tour_id FROM main.share WHERE tour_id IS NOT NULL")}
    from_whom = {x["item_id"]: x["by_name"] for x in sharing.with_me(w, v) if x["kind"] == "tour"} \
        if v.limited else {}
    for t in saved:
        t["about"] = tours.describe(c, t["spec"])
        # their partner sees what they add without a share of its own (access.partner_shares)
        t["shared"] = t["id"] in shared or (bool(v.partners) and t["account_id"] == v.account_id)
        t["from"] = from_whom.get(t["id"])
    kinds = tours.types(c)
    for t in kinds:
        t["asks"] = tours.questions(t["spec"])
    mine = [t for t in saved if v.admin or t["account_id"] == v.account_id]
    return page(request, "tours.html", nav="tours", tours=mine, others=[t for t in saved if t not in mine],
                types=kinds, albums=albums.listing(c)[:8])


def suggestions(s: Site, v: access.Viewer, c) -> list[dict]:
    """The tours worth making from what the viewer sees, for the Tours page and Home's memories: on a big catalog
    they take seconds to work out, so they are kept for 10 minutes (less any made into tours since), or until the
    viewer no longer sees someone or some photo they saw: those kept name and count what they were made from."""
    mine = s.suggested.setdefault(v.account_id if v.limited else None, {"at": -1e9, "list": []})
    if (time.monotonic() - mine["at"] > 600
            or v.limited and not (mine["people"] <= v.people and mine["images"] <= v.images)):
        found = tour_suggestions.suggest(c, s.live(c).blurry_below)  # faces in a member's photos can be anyone
        mine.update(at=time.monotonic(), people=v.people, images=v.images,
                    list=[s for s in found if all(map(v.sees_person, s["spec"]["who"]["person_ids"]))])
    return tour_suggestions.unmade(c, mine["list"])


@router.get("/tours/suggested", response_class=HTMLResponse)
def suggested_tours(request: Request, v=Depends(viewer), c=Depends(con), s: Site = Depends(site)):
    """The Tours page's suggestions, loaded after the page."""
    return page(request, "_suggested_tours.html", suggestions=suggestions(s, v, c)[:6])


@router.get("/tours/try", response_class=HTMLResponse)
def try_tour(request: Request, body: str = "", select: bool = False, v=Depends(viewer), c=Depends(con),
             s: Site = Depends(site)):
    """A tour not saved yet (one of Home's memories, or a suggestion on Tours): what POST /api/tours would make of the
    body, to play, Keep as a tour to save it, and its photos to tick and work on together (put in an album, dated,
    tagged) as a saved tour's are, without saving it first."""
    try:
        asked = json.loads(body)
        if not isinstance(asked, dict):
            raise ValueError
        spec, _ = tour_from(c, v, asked)
    except (ValueError, tours.Problem):
        raise HTTPException(404, "No such tour") from None
    chosen = tours.photos(c, spec, s.live(c).blurry_below)
    images = _tiles(chosen)
    photos = pieces.part(request, images, "", select)
    if photos["w"].piece:
        return page(request, "_piece.html", p=photos)
    name = tours.title(c, spec)
    return page(request, "tour.html", nav="tours", tour={"id": None, "name": name, "spec": spec},
                images=images, photos=photos, slides=with_title(c, name, chosen), about=tours.describe(c, spec),
                select=select, everything=[p["id"] for p in images] if select else None,
                here="/tours/try?" + urlencode({"body": body}),
                ctx="", theirs=False, from_whom=None, sharing=None, keep=asked, video=None)


def _tiles(chosen: list[dict]) -> list[dict]:
    """A tour's photos as the grids show photos."""
    return [{"id": p["id"], "sha256": p["sha"], "taken_at": p["taken"], "taken_at_source": None,
             "media": p["media"], "duration": p["duration"]} for p in chosen]


def with_title(c, name: str, chosen: list[dict], about: str = "") -> list[dict]:
    """The slides, after a title card with the name and the time the photos span (none when there are no photos)."""
    return [tours.title_card(name, chosen, about), *tours.slides(c, chosen)] if chosen else []


def wizard(request: Request, c, tour_type: dict | None, tour: dict | None):
    spec = tour["spec"] if tour else tour_type["spec"]
    named = catalog.people(c)
    found = tours.years_found(c, tour_type["spec"]) if tour_type and not tour else None
    return page(request, "tour_wizard.html", nav="tours", type=tour_type, tour=tour, spec=spec,
                asked=tours.questions(tour_type["spec"]) if tour_type else [],
                people=named, covers=cover_faces(named), relations=tours.relation_choices(c),
                years=sorted(catalog.timeline(c), reverse=True) if found is None else found, years_found=found,
                seasons=tours.SEASONS, south=dates.south(c))


@router.get("/tours/new", response_class=HTMLResponse)
def new_tour(request: Request, type: int = Query(), c=Depends(con)):
    t = tours.tour_type(c, type)
    if t is None:
        raise HTTPException(404, "No such tour type")
    return wizard(request, c, t, None)


@router.get("/tour/{tour_id}", response_class=HTMLResponse)
def tour_page(request: Request, tour_id: int, select: bool = False, v=Depends(viewer), c=Depends(con),
              w=Depends(writer), s: Site = Depends(site)):
    """A tour: its slideshow, and its photos a piece at a time (pieces.py), which can be ticked to work on."""
    t = tours.tour(c, tour_id)
    if t is None:
        raise HTTPException(404, "No such tour")
    if request.query_params.get("piece") == "1":  # the next piece of its photos (pieces.py): picked once a minute
        chosen = s.keep(v, ("tour piece", tour_id), 60, lambda: shown(s, v, c, w, t)[0])
        return page(request, "_piece.html", p=pieces.part(request, _tiles(chosen), f"tour:{tour_id}", select))
    chosen, _ = shown(s, v, c, w, t)
    images = _tiles(chosen)
    theirs = v.admin or t["account_id"] == v.account_id
    from_whom = next((x["by_name"] for x in sharing.with_me(w, v)
                      if x["kind"] == "tour" and x["item_id"] == tour_id), None) if not theirs else None
    signed_in = getattr(request.state, "account", None)
    return page(request, "tour.html", nav="tours", tour=t, images=images, slides=with_title(c, t["name"], chosen),
                photos=pieces.part(request, images, f"tour:{tour_id}", select), select=select,
                everything=[p["id"] for p in images] if select else None, here=f"/tour/{tour_id}",
                about=tours.describe(c, t["spec"]), ctx=f"tour:{tour_id}", theirs=theirs, from_whom=from_whom,
                sharing=share_panel(w, v, "tour", tour_id) if theirs and signed_in else None,
                video=video_part("tour", tour_id, slideshow.latest(w, v.account_id, "tour", tour_id)))


# ---- saved as a video (slideshow.py) -------------------------------------------------------------------------------

def video_part(kind: str, item_id: int, made: dict | None, polled: bool = False) -> dict:
    """What _slideshow_video.html shows of a tour's or an album's video: whether one was asked for and how far it
    is. polled: asked for again by the part itself (data-live), which has the page loaded again once it is done."""
    return {"kind": kind, "item_id": item_id, "made": made, "polled": polled,
            "most_minutes": slideshow.MOST_MINUTES, "keep_days": slideshow.KEEP_DAYS}


class VideoBody(BaseModel):
    """Save as a video's form (_slideshow_video.html): asked, with music or without. Make it again sends nothing,
    and keeps the choice made before."""
    asked: bool = False
    music: bool = False


def ask_for_video(w, v: access.Viewer, kind: str, item_id: int, name: str, slides: list[dict], seconds: int,
                  body: VideoBody | None = None) -> dict:
    """Ask the worker for the video of these slides, as the viewer sees them, with the tracks of their slideshows
    under it in a random order (music.py), unless they asked for none."""
    if v.seeing_as:
        raise HTTPException(403, "Nothing can be changed while seeing the site as someone else.")
    if body is not None and body.asked:
        with_music = body.music
    else:
        before = w.execute(f"""SELECT music FROM main.slideshow_video WHERE {kind}_id = ? AND account_id IS ?
                               ORDER BY id DESC LIMIT 1""", (item_id, v.account_id)).fetchone()
        with_music = before is None or before[0] is not None
    keys = [t["key"] for t in music.shuffled(music.heard(w, v.account_id))] if with_music else []
    slideshow.ask(w, v.account_id, kind, item_id, name, slides, seconds, music=keys or None)
    return {"reload": True, "message": "The video is being made: this page says when it is ready."}


def video_file(s: Site, w, v: access.Viewer, kind: str, item_id: int, name: str) -> FileResponse:
    """The viewer's own video of a tour or an album, once made."""
    found = slideshow.path(s.cfg, w.execute(f"""SELECT * FROM main.slideshow_video WHERE {kind}_id = ?
                                                AND account_id IS ? ORDER BY id DESC LIMIT 1""",
                                            (item_id, v.account_id)).fetchone())
    if found is None:
        raise HTTPException(404, "There is no video of it yet")
    plain = re.sub(r"[^\w -]+", "", name).strip() or kind
    return FileResponse(found, media_type="video/mp4",
                        headers={"Content-Disposition": attachment(f"{plain}.mp4"), **PRIVATE})


@router.post("/api/tours/{tour_id}/video", dependencies=[Depends(from_app)])
def tour_video(tour_id: int, body: VideoBody | None = None, v=Depends(viewer), c=Depends(con), w=Depends(writer),
               s: Site = Depends(site)):
    """Save as a video: the tour as the viewer sees it, made by the worker."""
    t = tours.tour(c, tour_id)
    if t is None:
        raise HTTPException(404, "No such tour")
    chosen, _ = shown(s, v, c, w, t)
    return ask_for_video(w, v, "tour", tour_id, t["name"], with_title(c, t["name"], chosen), t["spec"]["seconds"],
                         body)


@router.get("/tour/{tour_id}/video", response_class=HTMLResponse)
def tour_video_part(request: Request, tour_id: int, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """How far the tour's video is, for its page to show as it goes."""
    if tours.tour(c, tour_id) is None:
        raise HTTPException(404, "No such tour")
    return page(request, "_slideshow_video.html",
                video=video_part("tour", tour_id, slideshow.latest(w, v.account_id, "tour", tour_id), polled=True))


@router.get("/download/tour/{tour_id}/video")
def download_tour_video(tour_id: int, v=Depends(viewer), c=Depends(con), w=Depends(writer), s: Site = Depends(site)):
    t = tours.tour(c, tour_id)
    if t is None:
        raise HTTPException(404, "No such tour")
    return video_file(s, w, v, "tour", tour_id, t["name"])


@router.get("/tour/{tour_id}/edit", response_class=HTMLResponse)
def edit_tour(request: Request, tour_id: int, c=Depends(con)):
    t = tours.tour(c, tour_id)
    if t is None:
        raise HTTPException(404, "No such tour")
    return wizard(request, c, tours.tour_type(c, t["type_id"]) if t["type_id"] else None, t)


def tour_from(c, v: access.Viewer, body: dict, tour_id: int | None = None) -> tuple[dict, int | None]:
    """The spec the wizard's answers make: from the tour's type, or the tour as it is when its type is gone. A
    suggested occasion, which no type asks for, comes as its whole spec. A member's tour is only of people they
    see."""
    old = tours.tour(c, tour_id) if tour_id else None
    if old is None and isinstance(body.get("spec"), dict):
        spec, type_id = tours.clean(body["spec"]), None
    else:
        asked = str(body.get("type") or "")
        type_id = old["type_id"] if old else search.number(asked)
        t = tours.tour_type(c, type_id) if type_id else None
        if t is None and old is None:
            raise HTTPException(404, "No such tour type")
        spec = tours.answer(t["spec"], body) if t else old["spec"]
    people_or_404(c, *spec["who"]["person_ids"])
    return spec, type_id


def tour_name(c, body: dict, spec: dict) -> str:
    """The name typed, else one made from the spec on the viewer's own connection (the writer's sees everyone)."""
    return str(body.get("name") or "").strip() or tours.title(c, spec)


@router.post("/api/tours/preview", dependencies=[Depends(from_app)])
def preview_tour(body: dict, tour: int | None = None, v=Depends(viewer), c=Depends(con), s: Site = Depends(site)):
    try:
        spec, _ = tour_from(c, v, body, tour)
    except tours.Problem as e:
        return {"count": None, "message": str(e)}
    n = len(tours.photos(c, spec, s.live(c).blurry_below))
    return {"count": n, "name": tours.title(c, spec), "message": f"{n:,} photo{'' if n == 1 else 's'}"}


@router.post("/api/tours", dependencies=[Depends(from_app)])
def create_tour(body: dict, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    spec, type_id = tour_from(c, v, body)
    # whoever made it, an admin as well: a tour of the admins' own is one from before, or one made without accounts
    return {"go": f"/tour/{tours.save_tour(w, None, type_id, spec, tour_name(c, body, spec), v.account_id)}"}


@router.post("/api/tours/{tour_id}", dependencies=[Depends(from_app)])
def update_tour(tour_id: int, body: dict, v=Depends(viewer), c=Depends(con), w=Depends(writer),
                s: Site = Depends(site)):
    own_tour(c, v, tour_id)
    spec, type_id = tour_from(c, v, body, tour_id)
    tours.save_tour(w, tour_id, type_id, spec, tour_name(c, body, spec))
    t = tours.tour(w, tour_id)
    if sharing.seen_by_others(w, "tour", tour_id, t["account_id"]):  # whoever sees it sees what it picks now
        sharing.remember(w, tour_id, [p["id"] for p in maker_photos(s, t)])
    return {"go": f"/tour/{tour_id}"}


@router.post("/api/tours/{tour_id}/delete", dependencies=[Depends(from_app)])
def delete_tour(tour_id: int, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    own_tour(c, v, tour_id)
    w.execute("DELETE FROM tour WHERE id = ?", (tour_id,))
    w.commit()
    return {"go": "/tours"}


@router.get("/settings/tour-types/{type_id}", response_class=HTMLResponse)
def tour_type_page(request: Request, type_id: str, c=Depends(con)):
    n = search.number(type_id)
    t = tours.tour_type(c, n) if n is not None else None
    if t is None and type_id != "new":
        raise HTTPException(404, "No such tour type")
    named = catalog.people(c)
    return page(request, "tour_type.html", nav="settings", type=t,
                spec=t["spec"] if t else tours.clean({"title": ""}), people=named,
                relations=tours.relation_choices(c), seasons=tours.SEASONS, who=tours.WHO, when=tours.WHEN,
                pick=tours.PICK, media=tours.MEDIA)


@router.post("/api/tour-types", dependencies=[Depends(from_app)])
def create_tour_type(body: dict, c=Depends(con), s: Site = Depends(site)):
    tours.save_type(c, None, body)
    s.suggested.clear()  # suggestions are made from the types
    return {"go": "/settings#tours"}


@router.post("/api/tour-types/{type_id}", dependencies=[Depends(from_app)])
def update_tour_type(type_id: int, body: dict, c=Depends(con), s: Site = Depends(site)):
    tours.save_type(c, type_id, body)
    s.suggested.clear()
    return {"go": "/settings#tours"}


@router.post("/api/tour-types/{type_id}/delete", dependencies=[Depends(from_app)])
def delete_tour_type(type_id: int, c=Depends(con), s: Site = Depends(site)):
    c.execute("DELETE FROM tour_type WHERE id = ?", (type_id,))
    c.commit()
    s.suggested.clear()
    return {"go": "/settings#tours"}
