"""Albums picked by hand (albums.py): the list, an album with its slideshow, putting photos in it and in order,
captions, the cover, sharing it, and saving it as a video; and favorites (favorites.py), the hearts on photos."""
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from lineagebox import access, accounts, albums, catalog, changes, favorites, journeys, sharing, slideshow, tours
from lineagebox.catalog import VISIBLE
from lineagebox.web.common import MEMBER, from_app, images_or_404, share_panel
from lineagebox.web.deps import con, page, site, viewer, writer
from lineagebox.web.routes.tours import VideoBody, ask_for_video, video_file, video_part
from lineagebox.web.routes.uploads import zipped
from lineagebox.web.site import Site

router = APIRouter()
ACCESS = {
    "/albums": MEMBER,
    "/favorites": MEMBER,
    "/favourites": MEMBER,          # what the page was called before the spelling was put right
    "/album/{album_id}": MEMBER,
    "/album/{album_id}/journey": MEMBER,
    "/album/{album_id}/video": MEMBER,
    "/download/album/{album_id}": MEMBER,
    "/download/album/{album_id}/video": MEMBER,
    "/api/albums": MEMBER,
    "/api/albums/add": MEMBER,
    "/api/albums/names": MEMBER,
    "/api/albums/{album_id}": MEMBER,
    "/api/albums/{album_id}/order": MEMBER,
    "/api/albums/{album_id}/by-date": MEMBER,
    "/api/albums/{album_id}/cover": MEMBER,
    "/api/albums/{album_id}/journey": MEMBER,
    "/api/albums/{album_id}/caption": MEMBER,
    "/api/albums/{album_id}/remove": MEMBER,
    "/api/albums/{album_id}/delete": MEMBER,
    "/api/albums/{album_id}/video": MEMBER,
    "/api/images/{image_id}/favorite": MEMBER,
    "/api/images/{image_id}/favourite": MEMBER,   # the same, under its old spelling
}
SECONDS = 5  # each photo's in an album's slideshow
JOURNEYS_FOR = 60  # seconds the stop counts of every album are kept for (they read every album's photos)
# this browser's choices, kept in cookies as Home's formers are: the order of the Albums page, and whether an album's
# photos show where and when they were taken
SORT = "albums_sort"
FACTS = "album_facts"
YEAR = 365 * 86400


class AlbumBody(BaseModel):
    """An album's name and words; category, when sent, the kind of album it is ("" for none)."""
    name: str = Field(min_length=1, max_length=albums.NAME)
    about: str = Field("", max_length=albums.ABOUT)
    category: str | None = Field(None, max_length=albums.CATEGORY * 2)
    image_ids: list[int] = Field(default=[], max_length=albums.MOST)


class AddBody(BaseModel):
    """Photos for an album: the ticked ones of a page (image_ids), or one photo's (image_id); the album by its id, or
    by its name (a new one, when the viewer has none of that name)."""
    album: str = Field("", max_length=albums.NAME)
    album_id: int | None = None
    image_ids: list[int] = Field(default=[], max_length=albums.MOST)
    image_id: int | None = None


class PhotosBody(BaseModel):
    image_ids: list[int] = Field(min_length=1, max_length=albums.MOST)


class PhotoBody(BaseModel):
    image_id: int


class CaptionBody(BaseModel):
    image_id: int
    text: str = Field("", max_length=albums.CAPTION * 2)


class HeartBody(BaseModel):
    on: bool


class EndBody(BaseModel):
    """Where an album's journey started or ended (side), and what the family calls it; clear takes it away. both:
    it ended where it started, so the end is put there too."""
    side: str = Field(pattern="^(start|end)$")
    lat: float | None = None
    lon: float | None = None
    name: str = Field("", max_length=albums.PLACE_NAME * 2)
    both: bool = False
    clear: bool = False


def _album_or_404(c, album_id: int) -> dict:
    """An album the viewer sees (a member: their own and those shared with them)."""
    a = albums.get(c, album_id)
    if a is None:
        raise HTTPException(404, "No such album")
    return a


def _own_album(c, v: access.Viewer, album_id: int) -> dict:
    """An album the viewer may change: any, for an admin; a member's own. Others are not there for them."""
    a = albums.get(c, album_id)
    if a is None or not albums.theirs(v, a):
        raise HTTPException(404, "No such album of yours")
    return a


def _seen(c, v: access.Viewer, image_ids) -> list[int]:
    """The photos, once each, refused as a whole when any of them isn't the viewer's to see (or isn't there)."""
    ids = list(dict.fromkeys(image_ids))
    images_or_404(c, v, ids)
    if ids and c.execute(f"SELECT count(*) FROM image i WHERE i.id IN (SELECT value FROM json_each(?)) AND {VISIBLE}",
                         (_json(ids),)).fetchone()[0] != len(ids):
        raise HTTPException(404, "No such photo")
    return ids


def _json(ids) -> str:
    return json.dumps(list(ids))


def _chosen(request: Request, name: str, asked: str | None, allowed, otherwise: str) -> tuple[str, bool]:
    """A choice this browser keeps: what the page was just asked (when it is one of those allowed), else what was
    chosen before (the cookie), else `otherwise`; and whether it was just asked, to be kept."""
    if asked in allowed:
        return asked, True
    kept = request.cookies.get(name)
    return (kept if kept in allowed else otherwise), False


def _keep(request: Request, response, name: str, value: str):
    response.set_cookie(name, value, max_age=YEAR, samesite="lax", secure=request.url.scheme == "https")
    return response


def passed_on(s: Site, album: dict) -> list[int]:
    """The photos of an album its maker may pass on when it is shared: all of them for an admin's; for a member's,
    those of their own part of the family and uploads (not what others shared with them), as a tour's are."""
    with s.own_con() as c:
        maker = accounts.get(c, album["account_id"]) if album["account_id"] is not None else None
        if maker is not None and maker["role"] != "admin":
            access.scope(c, s.viewers.get(c, dict(maker), shared=False))
        return albums.photo_ids(c, album["id"])


def remember(s: Site, w, album: dict) -> None:
    """Keep what a shared album passes on, now that it may have changed; those it is shared with -- or whoever made
    it is partnered with -- see it at once."""
    if (sharing.seen_by_others(w, "album", album["id"], album["account_id"])
            and sharing.remember_album(w, album["id"], passed_on(s, album))):
        s.viewers.changed()


def remember_undone(s: Site, w, change_ids: list[int]) -> None:
    """After changes are undone: what the shared albums they touched pass on now. A photo taken out again is closed to
    those the album is shared with, and one put back is open to them, without waiting for the album to be opened."""
    for album_id in sorted(changes.albums_in(w, change_ids)):
        if album := albums.get(w, album_id):
            remember(s, w, album)


def _track(w, v: access.Viewer, summary: str, album_ids):
    """changes.tracking of what a change does to albums (the albums, their photos, whom they are shared with and
    what they pass on), so that it can be undone. album_ids: those it touches; one it makes is above `top`."""
    ids = _json(album_ids)
    return changes.tracking(w, v, "album", summary, lambda new: [
        ("album", "id IN (SELECT value FROM json_each(?))", (ids,)),
        ("album_photo", "album_id IN (SELECT value FROM json_each(?))", (ids,)),
        ("album_passed", "album_id IN (SELECT value FROM json_each(?))", (ids,)),
        ("share", "album_id IN (SELECT value FROM json_each(?))", (ids,))])


# ---- pages ---------------------------------------------------------------------------------------------------------

@router.get("/albums", response_class=HTMLResponse)
def albums_page(request: Request, sort: str | None = Query(None, max_length=10),
                category: str = Query("", max_length=albums.CATEGORY * 2), uncategorized: bool = False,
                v=Depends(viewer), c=Depends(con), w=Depends(writer), s: Site = Depends(site)):
    """Their own albums (an admin's: every album), those others shared with them, and their favorites: by name or the
    latest changed first (this browser's choice, kept), and of one category, or none, when asked."""
    sort, chose = _chosen(request, SORT, sort, albums.SORTS, "changed")
    seen = albums.listing(c)
    kinds = albums.categories(seen)  # the buttons: every kind of album they see, whichever is shown
    unsorted = sum(1 for a in seen if not a["category"])
    # which of them draw a journey: every album's photos are read for this, so the answer is kept for a minute (for
    # all of them, whichever kind is shown)
    stops = s.keep(v, ("album journeys",), JOURNEYS_FOR, lambda: journeys.how_many(c, [a["id"] for a in seen]))
    category = " ".join(category.split())
    every = albums.in_order([a for a in seen if (not a["category"] if uncategorized else
                                                 not category or a["category"].casefold() == category.casefold())],
                            sort)
    shared ={r[0] for r in w.execute("SELECT DISTINCT album_id FROM main.share WHERE album_id IS NOT NULL")}
    from_whom = {x["item_id"]: x["by_name"] for x in sharing.with_me(w, v) if x["kind"] == "album"} \
        if v.limited else {}
    for a in every:
        # their partner sees what they add without a share of its own (access.partner_shares)
        a["shared"] = a["id"] in shared or (bool(v.partners) and a["account_id"] == v.account_id)
        a["from"] = from_whom.get(a["id"])
    mine = [a for a in every if albums.theirs(v, a)]
    for a in every:
        a["stops"] = stops.get(a["id"], 0)
    loved = [i for i in favorites.mine(w, v) if v.sees_image(i)]
    cover = catalog.image(c, loved[0]) if loved else None
    response = page(request, "albums.html", nav="tours", albums=mine, others=[a for a in every if a not in mine],
                    favorites=len(loved), favorite_cover=cover["sha256"] if cover else None, least=journeys.LEAST,
                    sort=sort, kinds=kinds, unsorted=unsorted, category="" if uncategorized else category,
                    uncategorized=uncategorized)
    return _keep(request, response, SORT, sort) if chose else response


@router.get("/favourites", include_in_schema=False)
def favourites_page() -> RedirectResponse:
    """Where the page used to be: anyone with it bookmarked or shared lands on it all the same."""
    return RedirectResponse("/favorites", status_code=301)


@router.get("/favorites", response_class=HTMLResponse)
def favorites_page(request: Request, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """The photos the viewer gave a heart, the latest first, to look through, play, or make an album of."""
    order = favorites.mine(w, v)
    rows = {r["id"]: r for r in c.execute(f"""SELECT i.id, i.sha256, i.taken_at, i.taken_at_source, i.media, i.duration
                                              FROM image i WHERE i.id IN (SELECT value FROM json_each(?))
                                              AND {VISIBLE}""", (_json(order),))}
    images = [rows[i] for i in order if i in rows]
    chosen = tours.picked(c, [im["id"] for im in images])
    slides = [tours.title_card("Favorites", chosen), *tours.slides(c, chosen)] if chosen else []
    return page(request, "favorites.html", nav="tours", images=images, slides=slides, seconds=SECONDS,
                ids=[im["id"] for im in images])


@router.get("/album/{album_id}", response_class=HTMLResponse)
def album_page(request: Request, album_id: int, select: bool = False, facts: str | None = Query(None, max_length=1),
               v=Depends(viewer), c=Depends(con), w=Depends(writer), s: Site = Depends(site)):
    """An album, its photos in order to look at (to arrange, for its maker); with select, to tick some of them and
    change those together (date, place, tag, take out...). facts 1: each photo shows where and when it was taken, and
    0 not (this browser's choice, kept), to see which photos of a trip have no place or date, or are out of order."""
    facts, chose = _chosen(request, FACTS, facts, ("0", "1"), "0")
    a = _album_or_404(c, album_id)
    mine = albums.theirs(v, a)
    remember(s, w, a)  # what it passes on follows its maker's part of the family, as a tour's does
    photos = albums.photos(c, album_id)
    chosen = tours.picked(c, [p["id"] for p in photos])
    slides = [tours.title_card(a["name"], chosen, a["about"]),
              *tours.slides(c, chosen, {p["id"]: p["caption"] for p in photos})] if chosen else []
    from_whom = next((x["by_name"] for x in sharing.with_me(w, v)
                      if x["kind"] == "album" and x["item_id"] == album_id), None) if not mine else None
    signed_in = getattr(request.state, "account", None)
    cover = albums.cover(c, a)
    shown = None
    if facts == "1" and photos:
        where = journeys.place_words(c, [p["id"] for p in photos])
        shown = {"places": where, "early": albums.out_of_order(photos),
                 "spans": {p["id"]: span for p in photos if (span := albums.date_span(p))},
                 "no_place": sum(1 for p in photos if p["id"] not in where),
                 "no_date": sum(1 for p in photos if not p["taken_at"])}
    response = page(request, "album.html", nav="tours", album=a, photos=photos, slides=slides, mine=mine,
                    select=select, from_whom=from_whom, ctx=f"album:{album_id}", seconds=SECONDS, cover=cover,
                    stops=journeys.how_many(c, [album_id])[album_id], least=journeys.LEAST, facts=shown,
                    facts_on=facts == "1", categories=albums.known_categories(c) if mine else [],
                    sharing=share_panel(w, v, "album", album_id) if mine and signed_in else None,
                    video=video_part("album", album_id, slideshow.latest(w, v.account_id, "album", album_id)))
    return _keep(request, response, FACTS, facts) if chose else response


@router.get("/album/{album_id}/video", response_class=HTMLResponse)
def album_video_part(request: Request, album_id: int, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """How far the album's video is, for its page to show as it goes."""
    _album_or_404(c, album_id)
    return page(request, "_slideshow_video.html",
                video=video_part("album", album_id, slideshow.latest(w, v.account_id, "album", album_id), polled=True))


@router.get("/album/{album_id}/journey", response_class=HTMLResponse)
def album_journey(request: Request, album_id: int, near: str = Query("", max_length=8),
                  v=Depends(viewer), c=Depends(con), w=Depends(writer), s: Site = Depends(site)):
    """The album read as a trip: its stops in its own order, drawn on the map with the way between them."""
    a = _album_or_404(c, album_id)
    remember(s, w, a)  # what a shared album passes on follows its maker's part of the family, as on its own page
    near_km = journeys.nearness(near)
    mine = albums.theirs(v, a)
    # where its maker said it started and ended, for them to see and change above the map
    ends = {side: end and {**end, "called": journeys.called(end)} for side, end in journeys.ends(a).items()}
    journey = journeys.of_album(c, album_id, near_km)
    return page(request, "journey.html", nav="tours", album=a, journey=journey, mine=mine,
                ends=ends if mine else None, ctx=f"album:{album_id}", near=journey["near"],
                nearness=journeys.NEARNESS, least=journeys.LEAST, cfg=s.live(c))


@router.get("/download/album/{album_id}")
def download_album(album_id: int, v=Depends(viewer), c=Depends(con), s: Site = Depends(site)):
    """The album's photos that the viewer sees, as a zip."""
    if s.limits(v) and not s.zip_tries.allow(str(v.account_id)):
        raise HTTPException(429, "That's a lot of downloads in one hour. Wait a while, then try again.")
    a = _album_or_404(c, album_id)
    return zipped(s, c, albums.photo_ids(c, album_id), a["name"])


@router.get("/download/album/{album_id}/video")
def download_album_video(album_id: int, v=Depends(viewer), c=Depends(con), w=Depends(writer),
                         s: Site = Depends(site)):
    a = _album_or_404(c, album_id)
    return video_file(s, w, v, "album", album_id, a["name"])


@router.get("/api/albums/names")
def album_names(v=Depends(viewer), w=Depends(writer)):
    """The names of the albums the viewer may add photos to, for the box that picks one."""
    return list(dict.fromkeys(a["name"] for a in albums.changeable(w, v)))


# ---- changes -------------------------------------------------------------------------------------------------------

@router.post("/api/albums", dependencies=[Depends(from_app)])
def create_album(body: AlbumBody, v=Depends(viewer), c=Depends(con), w=Depends(writer), s: Site = Depends(site)):
    """A new album, with the photos given (favorites made into an album), or none yet; made while the Albums page
    shows one category, of that category."""
    ids = _seen(c, v, body.image_ids)
    # whoever made it, an admin as well
    album_id = albums.create(w, body.name, v.account_id, body.about, body.category or "")
    albums.add(w, album_id, ids)
    w.commit()
    remember(s, w, albums.get(w, album_id))  # a partner sees it from the first, without waiting for it to be opened
    return {"go": f"/album/{album_id}"}


@router.post("/api/albums/add", dependencies=[Depends(from_app)])
def add_to_album(body: AddBody, v=Depends(viewer), c=Depends(con), w=Depends(writer), s: Site = Depends(site)):
    """Put photos at the end of an album of the viewer's, picked by its id or by its name; with a name they have no
    album of, a new album of that name."""
    ids = _seen(c, v, body.image_ids + ([body.image_id] if body.image_id is not None else []))
    if not ids:
        raise HTTPException(400, "Tick the photos to add first.")
    if body.album_id is not None:
        a = _own_album(c, v, body.album_id)
    elif not body.album.strip():
        raise HTTPException(400, "Type the name of an album (a new name makes a new album).")
    else:
        a = albums.by_name(w, body.album, v)
    top = w.execute("SELECT coalesce(max(id), 0) FROM main.album").fetchone()[0]
    with _track(w, v, f"Added photos to the album “{a['name'] if a else body.album.strip()}”",
                [a["id"] if a else top + 1]) as kept:
        if a is None:
            a = albums.get(w, albums.create(w, body.album, v.account_id))
        added = albums.add(w, a["id"], ids)
    remember(s, w, a)
    there, into = len(ids) - added, albums.called(w, a, v)
    message = (f"Added {added} to {into}" + (f" ({there} already in it)" if there else "")
               if added else f"{'It is' if len(ids) == 1 else 'They are'} in {into} already")
    return {"message": message + ".", "undo": kept.id, "album_id": a["id"]}


@router.post("/api/albums/{album_id}", dependencies=[Depends(from_app)])
def rename_album(album_id: int, body: AlbumBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """A new name and words for the album, and the kind of album it is, spelled as one the viewer sees already."""
    _own_album(c, v, album_id)
    albums.rename(w, album_id, body.name, body.about, body.category, albums.known_categories(c))
    w.commit()
    return {"reload": True}


@router.post("/api/albums/{album_id}/order", dependencies=[Depends(from_app)])
def order_album(album_id: int, body: PhotosBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """The album's photos in a new order (dragged, or moved up and down): those the viewer sees, in the order sent."""
    _own_album(c, v, album_id)
    albums.reorder(w, album_id, body.image_ids)
    w.commit()
    return {}


@router.post("/api/albums/{album_id}/by-date", dependencies=[Depends(from_app)])
def order_album_by_date(album_id: int, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """The album's photos in the order they were taken: a trip put in the order it was traveled, without dragging
    a few hundred photos. Tracked, so Undo puts the order back."""
    a = _own_album(c, v, album_id)
    with _track(w, v, f"Put the album “{a['name']}” in date order", [album_id]) as kept:
        albums.reorder(w, album_id, albums.in_date_order(c, album_id))
    return {"message": "In the order the photos were taken.", "undo": kept.id, "reload": True}


@router.post("/api/albums/{album_id}/cover", dependencies=[Depends(from_app)])
def album_cover(album_id: int, body: PhotoBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    _own_album(c, v, album_id)
    _seen(c, v, [body.image_id])
    albums.set_cover(w, album_id, body.image_id)
    w.commit()
    return {"reload": True}


@router.post("/api/albums/{album_id}/journey", dependencies=[Depends(from_app)])
def album_journey_end(album_id: int, body: EndBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """Where the album's journey started or ended, though no photo was taken there (home, mostly), or with clear,
    at its photos again: its maker's, or an admin's, to say. Those who see the album see it on its journey."""
    a = _own_album(c, v, album_id)
    if not body.clear and (body.lat is None or body.lon is None):
        raise HTTPException(400, "Click the map where it started first." if body.side == "start"
                            else "Click the map where it ended first.")
    sides = ["start", "end"] if body.both and body.side == "start" and not body.clear else [body.side]
    did = " and ".join({"start": "started", "end": "ended"}[side] for side in sides)
    summary = (f"Took the {body.side} of the journey of “{a['name']}” off the map" if body.clear
               else f"Put where the journey of “{a['name']}” {did} on the map")
    with _track(w, v, summary, [album_id]) as kept:
        for side in sides:
            albums.set_end(w, album_id, side, *((None, None) if body.clear else (body.lat, body.lon)), body.name)
    if body.clear:
        message = ("The journey starts at its first photos again." if body.side == "start"
                   else "The journey ends at its last photos again.")
    else:
        message = f"Saved where the journey {did}."
    return {"go": f"/album/{album_id}/journey", "message": message, "undo": kept.id}


@router.post("/api/albums/{album_id}/caption", dependencies=[Depends(from_app)])
def album_caption(album_id: int, body: CaptionBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """The album's words for one of its photos ("" takes them off: the photo's own caption shows instead)."""
    _own_album(c, v, album_id)
    _seen(c, v, [body.image_id])
    text = albums.set_caption(w, album_id, body.image_id, body.text)
    w.commit()
    return {"message": "Caption saved." if text else "Caption taken off."}


@router.post("/api/albums/{album_id}/remove", dependencies=[Depends(from_app)])
def remove_from_album(album_id: int, body: PhotosBody, v=Depends(viewer), c=Depends(con), w=Depends(writer),
                      s: Site = Depends(site)):
    """Take photos out of the album; the photos themselves stay where they are."""
    a = _own_album(c, v, album_id)
    ids = _seen(c, v, body.image_ids)
    with _track(w, v, f"Took {len(ids)} photo{'' if len(ids) == 1 else 's'} out of the album “{a['name']}”",
                [album_id]) as kept:
        albums.remove(w, album_id, ids)
    remember(s, w, a)
    return {"message": "Taken out of the album.", "undo": kept.id}


@router.post("/api/albums/{album_id}/delete", dependencies=[Depends(from_app)])
def delete_album(album_id: int, v=Depends(viewer), c=Depends(con), w=Depends(writer), s: Site = Depends(site)):
    a = _own_album(c, v, album_id)
    shared = sharing.seen_by_others(w, "album", album_id, a["account_id"])
    with _track(w, v, f"Deleted the album “{a['name']}”", [album_id]) as kept:
        albums.delete(w, album_id)
    if shared:  # those it was shared with, or a partner, see its photos no more
        s.viewers.changed()
    return {"go": "/albums", "message": f"The album “{a['name']}” was deleted; its photos are where they were.",
            "undo": kept.id}


@router.post("/api/albums/{album_id}/video", dependencies=[Depends(from_app)])
def album_video(album_id: int, body: VideoBody | None = None, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """Save as a video: the album's slideshow as the viewer sees it, made by the worker."""
    a = _album_or_404(c, album_id)
    photos = albums.photos(c, album_id)
    chosen = tours.picked(c, [p["id"] for p in photos])
    slides = [tours.title_card(a["name"], chosen, a["about"]),
              *tours.slides(c, chosen, {p["id"]: p["caption"] for p in photos})] if chosen else []
    return ask_for_video(w, v, "album", album_id, a["name"], slides, SECONDS, body)


@router.post("/api/images/{image_id}/favorite", dependencies=[Depends(from_app)])
@router.post("/api/images/{image_id}/favourite", dependencies=[Depends(from_app)], include_in_schema=False)
def favorite(image_id: int, body: HeartBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """The viewer's heart on a photo, given or taken off. Only theirs: it changes nothing anyone else sees, so it
    isn't kept on Recent changes (pressing ♡ again takes it back)."""
    _seen(c, v, [image_id])
    favorites.put(w, v, image_id, body.on)
    w.commit()
    return {"on": body.on}
