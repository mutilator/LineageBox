"""Cleanup: what could go (copies, similar shots, blurry, papers), damaged files, members' changes and people
added twice, Removed, Kept."""
import json
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from lineagebox import (accounts, catalog, changes, check, cleanup, family, family_check, orientation, people,
                        settings, writeback)
from lineagebox import face_ages, faces  # Cleanup → Camera clocks' count; Confirm faces' ages and faces missed
from lineagebox import scan_dates  # Cleanup → Suggested dates' count
from lineagebox import photo_backs  # Cleanup → Backs of prints' count
from lineagebox import private  # Cleanup → Private papers' count
from lineagebox import removal  # Cleanup → Suggested for removal's count
from lineagebox.web.common import ADMIN, MEMBER, ImageIds, SameBody, UndoSinceBody, from_app, merge_spec, moved_answer
from lineagebox.web.deps import con, page, paging, site, viewer, writer
from lineagebox.web.routes.albums import remember_undone
from lineagebox.web.site import Site

router = APIRouter()
ACCESS = {
    "/cleanup": MEMBER,
    "/cleanup/counts/{part}": MEMBER,  # a member's parts only (_parts)
    "/cleanup/turned": MEMBER,  # a member: of theirs (their uploads and what was shared with them)
    "/cleanup/family": MEMBER,
    "/cleanup/damaged": ADMIN,
    "/api/damaged/remove": ADMIN,
    "/api/damaged/ok": ADMIN,
    "/cleanup/changes": ADMIN,
    "/api/changes/{change_id}/undo": ADMIN,
    "/api/changes/undo-since": ADMIN,
    "/api/changes/{change_id}/undo-own": MEMBER,  # a member's own change, just made (changes.undo_own)
    "/cleanup/same": ADMIN,
    "/api/same/merge": ADMIN,
    "/api/same/different": ADMIN,
    "/cleanup/copies": ADMIN,
    "/cleanup/similar": MEMBER,  # a member: of the photos they see, to suggest for removal (listed)
    "/api/similar/remove": ADMIN,
    "/api/similar/remove-all": ADMIN,
    "/cleanup/blurry": MEMBER,  # a member: of the photos they see
    "/cleanup/reference/{kind}": MEMBER,  # a member: of the photos they see
    "/cleanup/removed": ADMIN,
    "/cleanup/kept": ADMIN,
    "/api/cleanup/copies": ADMIN,
}


# The parts of the Cleanup page and how each counts what it shows, on the viewer's connection. The page opens with
# Loading… in every card and app.js fetches each part from /cleanup/counts/{part} (data-later): on a big library some
# take seconds, so each number shows as soon as it is ready instead of the whole page waiting for the slowest. It asks
# for them one at a time: together they slowed each other down, and a card clicked meanwhile waited for them all. Each
# part is one or more cards (reference: one per kind), but "described" is the note under them. A card whose page has
# tabs or lists of more than one thing shows them all added up, and says how many of each (_cleanup_counts.html).
COUNTS = {
    "private": lambda c, now: _private_counts(c),  # above the others (cleanup.html), routes/private.py
    "suggested": lambda c, now: removal.count(c),  # routes/removal.py
    "copies": lambda c, now: cleanup.summary(c, now.blurry_below, {"redundant_copies"}),
    "similar": lambda c, now: cleanup.summary(c, now.blurry_below, {"similar_groups"}),
    "blurry": lambda c, now: cleanup.summary(c, now.blurry_below, {"blurry", "unmeasured"}),
    "reference": lambda c, now: cleanup.summary(c, now.blurry_below, {"reference"}),
    "faces": lambda c, now: _faces_counts(c),
    "nofaces": lambda c, now: {"photos": faces.no_faces(c, 0, 0)[1],  # routes/face_checks.py
                               "waiting": len(settings.get(c, faces.LOOK_AGAIN_KEY, []))},
    "family": lambda c, now: {"issues": len(family_check.check(c))},
    "turned": lambda c, now: {"turned": len(orientation.suggestions(c, now.turn_suggest))},
    "damaged": lambda c, now: check.progress(c),
    "changes": lambda c, now: dict(zip(("recent", "widened"), c.execute(
        """SELECT count(*) FILTER (WHERE at >= datetime('now', 'localtime', '-30 days')), count(widened)
           FROM change_log WHERE undone_at IS NULL""").fetchone())),
    "same": lambda c, now: {"same": len(people.maybe_same(c, set(settings.get(c, people.SAME_OK_KEY, []))))},
    "clocks": lambda c, now: {"cameras": len(face_ages.before_birth_by_camera(c))},  # routes/camera_clock.py
    "dates": lambda c, now: scan_dates.counts(c),  # routes/suggested_dates.py
    "backs": lambda c, now: photo_backs.counts(c),  # routes/photo_backs.py; only when they are switched on
    "kept": lambda c, now: _kept_counts(c, now),
    "removed": lambda c, now: cleanup.summary(c, now.blurry_below, {"removed"}),
    "described": lambda c, now: catalog.stats(c),
}


def _faces_counts(c) -> dict:
    """What each tab of Confirm faces has, as its tabs count it (browse.cleanup_faces_page, face_checks.counts)."""
    return {"beside": people.beside_named(c), "finish": people.to_finish(c, 0, 0)[1],
            "groups": catalog.clusters(c, 0, 0)[1],
            "ages": len(face_ages.age_checks(c, set(settings.get(c, face_ages.OK_KEY, [])))),
            "missed": faces.missed(c, 0, 0)[1]}


def _private_counts(c, own: set[int] | None = None) -> dict:
    """Private papers' photos (of own: a member's uploads), and how many of them have someone named in them (whom
    family members may see)."""
    found = [f for f in private.suggestions(c) if own is None or f["id"] in own]
    return {"photos": len(found), "named": sum(f["named"] for f in found)}


def _kept_counts(c, now) -> dict:
    """Kept's photos and folder pairs (cleanup.summary counts both together)."""
    pairs = c.execute("SELECT count(*) FROM kept_copies").fetchone()[0]
    return {"kept": cleanup.summary(c, now.blurry_below, {"kept"})["kept"] - pairs, "pairs": pairs}


# A family member's parts, of the photos they see: dates, faces, their part of the tree, and what could go, which they
# suggest for removal (removal.py) unless they uploaded it. What changes a photo's file or who sees it (turning it,
# hiding private papers) keeps to theirs: their uploads and what others shared with them. The rest is the admins': the
# library's copies, damaged files, cameras' clocks, the backs of prints, Removed and Kept, everyone's changes.
MEMBER_PARTS = {"private", "faces", "nofaces", "family", "turned", "dates", "blurry", "similar", "reference",
                "described"}
# a member's numbers that differ from the admins' (the rest: COUNTS on their connection): (c, now, v, a connection
# that sees everyone). Their part of the tree leaves out the links to people outside it (family_check.check).
MEMBER_COUNTS = {
    "private": lambda c, now, v, w: _private_counts(c, theirs(c, v)),
    "blurry": lambda c, now, v, w: {"blurry": cleanup.blurry(c, now.blurry_below, 0, 0, listed(c, v))[1],
                                    "unmeasured": 0},
    "similar": lambda c, now, v, w: {"similar_groups": cleanup.similar_groups(c, "all", only=listed(c, v))[1]},
    "reference": lambda c, now, v, w: {"reference": {k: len(x) for k, x in reference(c, v).items()}},
    "nofaces": lambda c, now, v, w: {"photos": faces.no_faces(c, 0, 0)[1],
                                     "waiting": len(set(settings.get(c, faces.LOOK_AGAIN_KEY, [])) & v.images)},
    "turned": lambda c, now, v, w: {"turned": len(turned(c, v, now.turn_suggest))},
    "family": lambda c, now, v, w: {"issues": len(family_check.check(c, w))},
}
COUNTS_FOR = 60  # seconds each part's numbers are kept


def _parts(v, now) -> tuple[str, ...]:
    """The parts of the Cleanup page this viewer gets, in order."""
    return tuple(p for p in COUNTS if (p != "turned" or now.turn_suggest != "off") and (p != "backs" or now.photo_backs)
                 and (not v.limited or p in MEMBER_PARTS))


def theirs(c, v) -> set[int] | None:
    """The photos a viewer may turn, and hide from family members, here: every one for an admin (None); a member's
    own uploads (own_uploads) and the photos others shared with them as themselves (access.Shared.given)."""
    return own_uploads(c, v) | set(v.given) if v.limited else None


def listed(c, v) -> set[int] | None:
    """The photos a viewer's lists of what could go show: every one for an admin (None); for a member, those they see
    but those they suggested for removal already."""
    return set(v.images) - removal.suggested_by(c, v.account_id) if v.limited else None


def reference(c, v) -> dict[str, list[dict]]:
    """The reference photos by kind (cleanup.reference_photos), of those the viewer's lists show (listed)."""
    found, shown = cleanup.reference_photos(c), listed(c, v)
    return found if shown is None else {k: [x for x in xs if x["id"] in shown] for k, xs in found.items()}


def turned(c, v, level: str) -> list[dict]:
    """The photos that look turned (orientation.suggestions), of those the viewer may turn (theirs)."""
    found, mine = orientation.suggestions(c, level), theirs(c, v)
    return found if mine is None else [s for s in found if s["id"] in mine]


@router.get("/cleanup", response_class=HTMLResponse)
def cleanup_page(request: Request, v=Depends(viewer), c=Depends(con), s: Site = Depends(site)):
    """Every card with Loading… for its number, filled in by cleanup_counts (see COUNTS)."""
    now = s.live(c)
    return page(request, "cleanup.html", parts=_parts(v, now), n=None, labels=cleanup.REFERENCE_LABELS,
                watched=now.folders)


@router.get("/cleanup/counts/{part}", response_class=HTMLResponse)
def cleanup_counts(request: Request, part: str, v=Depends(viewer), c=Depends(con), w=Depends(writer),
                   s: Site = Depends(site)):
    """One part of the Cleanup page with its numbers, to take the place of its Loading…."""
    now = s.live(c)
    if part not in _parts(v, now):
        raise HTTPException(404)
    # kept a minute (Site.kept): coming back to Cleanup counts nothing again, unless something was changed meanwhile
    if v.limited and part in MEMBER_COUNTS:
        work = lambda: MEMBER_COUNTS[part](c, now, v, w)  # noqa: E731
    else:
        work = lambda: COUNTS[part](c, now)  # noqa: E731
    n = s.keep(v, ("cleanup", part, now.blurry_below, now.turn_suggest), COUNTS_FOR, work)
    return page(request, "_cleanup_counts.html", part=part, n=n, labels=cleanup.REFERENCE_LABELS)


@router.get("/cleanup/turned", response_class=HTMLResponse)
def cleanup_turned_page(request: Request, v=Depends(viewer), c=Depends(con), s: Site = Depends(site)):
    """The photos that look turned; a member's of theirs (their uploads and what was shared with them): turning one
    changes its file."""
    now = s.live(c)
    found = turned(c, v, now.turn_suggest)
    rows = {r["id"]: r for r in c.execute(f"""SELECT id, sha256, taken_at, format, media FROM image
                                              WHERE id IN ({','.join('?' * len(found))})""", [s["id"] for s in found])}
    for s in found:
        s["image"] = rows[s["id"]]
        s["problem"] = writeback.why_not(rows[s["id"]], turn=True)
    fine = set(settings.get(c, orientation.OK_KEY, []))
    mine = theirs(c, v)
    return page(request, "cleanup_turned.html", nav="cleanup", sure=[s for s in found if not s["doubt"]],
                unsure=[s for s in found if s["doubt"]], level=now.turn_suggest,
                ok_count=len(fine if mine is None else fine & mine))


@router.get("/cleanup/family", response_class=HTMLResponse)
def cleanup_family_page(request: Request, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """What looks wrong in the tree; for a member, in their part of it, as the whole tree (w) has it too."""
    issues = defaultdict(list)
    for issue in family_check.check(c, None if v.admin else w):
        issues[issue.kind].append(issue)
    return page(request, "cleanup_family.html", nav="cleanup", issues=issues, kinds=family_check.KINDS,
                g=family.load(c), ok_count=len(settings.get(c, family_check.OK_KEY, [])))


@router.get("/cleanup/damaged", response_class=HTMLResponse)
def damaged_page(request: Request, c=Depends(con), s: Site = Depends(site)):
    """Files a disk damaged (check.py), to remove or to keep; how far the checking is."""
    return page(request, "cleanup_damaged.html", nav="cleanup", files=check.damaged(c, s.cfg), p=check.progress(c))


@router.post("/api/damaged/remove", dependencies=[Depends(from_app)])
def remove_damaged(body: ImageIds, c=Depends(con), s: Site = Depends(site)):
    """The ticked damaged files (their file ids, sent as image_ids by the tick-photos form) to the Removed folder,
    the only copy of a photo too: a damaged copy is no copy. Not the first page of a document whose other pages,
    which may be fine, would go with it."""
    ids = [r[0] for r in c.execute("""SELECT id FROM file WHERE damage IS NOT NULL AND NOT missing
                                       AND id IN (SELECT value FROM json_each(?))""", (json.dumps(body.image_ids),))]
    return moved_answer(cleanup.remove_files(c, s.live(c), ids, body.reason, keep_last_copy=False,
                                             pages_in=None))


@router.post("/api/damaged/ok", dependencies=[Depends(from_app)])
def damaged_ok(body: ImageIds, c=Depends(con)):
    """Looked at and fine as they are: not listed, nor checked again."""
    check.mark_fine(c, body.image_ids)
    return {}


@router.get("/cleanup/changes", response_class=HTMLResponse)
def recent_changes_page(request: Request, members: bool = False, c=Depends(con)):
    """What was changed, newest first, with undo; members' changes that let someone see more are marked.
    members: only family members' changes."""
    rows = changes.recent(c, members_only=members)
    everyone = accounts.everyone(c)
    return page(request, "cleanup_changes.html", nav="cleanup", rows=rows, members=members,
                widened=sum(1 for r in rows if r["widened"] and not r["undone_at"]),
                has_members=any(a["role"] == "member" for a in everyone),
                emails={a["id"]: a["email"] for a in everyone})


@router.post("/api/changes/{change_id}/undo", dependencies=[Depends(from_app)])
def undo_change(change_id: int, c=Depends(con), s: Site = Depends(site)):
    try:
        summary = changes.undo(c, change_id)
    except changes.Conflict as e:
        raise HTTPException(409, str(e)) from None
    remember_undone(s, c, [change_id])
    return {"message": f"Undone: {summary}", "reload": True}


@router.post("/api/changes/{change_id}/undo-own", dependencies=[Depends(from_app)])
def undo_own_change(change_id: int, v=Depends(viewer), w=Depends(writer), s: Site = Depends(site)):
    """The Undo shown just after a change: a member's own, for a while; anything, for an admin."""
    try:
        summary = changes.undo_own(w, v, change_id)
    except changes.Conflict as e:
        raise HTTPException(409, str(e)) from None
    remember_undone(s, w, [change_id])
    return {"message": f"Undone: {summary}", "reload": True}


@router.post("/api/changes/undo-since", dependencies=[Depends(from_app)])
def undo_changes_since(body: UndoSinceBody, c=Depends(con), s: Site = Depends(site)):
    done, skipped = changes.undo_since(c, body.account_id, body.since)
    remember_undone(s, c, [r[0] for r in c.execute("SELECT id FROM change_log WHERE account_id = ? AND id >= ?",
                                                   (body.account_id, body.since))])
    return {"message": f"Undid {done} change{'' if done == 1 else 's'}."
                       + (f" {len(skipped)} were changed again since and left as they are." if skipped else ""),
            "reload": True}


@router.get("/cleanup/same", response_class=HTMLResponse)
def same_person_page(request: Request, c=Depends(con)):
    """People family members added who may already be in the catalog: merge them, link them, or leave them."""
    found = people.maybe_same(c, set(settings.get(c, people.SAME_OK_KEY, [])))
    return page(request, "cleanup_same.html", nav="cleanup", found=found,
                emails={a["id"]: (a["person_name"] or a["email"]) for a in accounts.everyone(c)})


@router.post("/api/same/merge", dependencies=[Depends(from_app)])
def merge_same(body: SameBody, v=Depends(viewer), c=Depends(con)):
    """The same person: the one a member added goes into the other. keep_seeing: the member who added them goes
    on seeing them (an exception on their account), whether they are family or a friend from another tree."""
    added = catalog.person(c, body.added)
    if added is None or catalog.person(c, body.other) is None or body.added == body.other:
        raise HTTPException(404, "No such person")
    other = catalog.person(c, body.other)
    with changes.tracking(c, v, "person", f"Merged {added['name']} into {other['name']}",
                          merge_spec(c, v, body.added, body.other)):
        if body.keep_seeing and added["added_by"]:
            c.execute("INSERT OR IGNORE INTO access_rule(account_id, person_id, show, branch) VALUES (?, ?, 1, 0)",
                      (added["added_by"], body.other))
        people.merge(c, body.added, body.other)
    return {"reload": True}


@router.post("/api/same/different", dependencies=[Depends(from_app)])
def not_the_same(body: SameBody, c=Depends(con)):
    pairs = settings.get(c, people.SAME_OK_KEY, [])
    pair = f"{min(body.added, body.other)}-{max(body.added, body.other)}"
    settings.put(c, people.SAME_OK_KEY, sorted({*pairs, pair}))
    return {}


@router.get("/cleanup/copies", response_class=HTMLResponse)
def copies_page(request: Request, pg: int = Query(1, alias="page", ge=1), per: str | None = None,
                c=Depends(con)):
    p = paging(request, "copies", pg, per, "25")
    pairs = p.fill(lambda offset, size: cleanup.copy_pairs(c, offset, size))
    return page(request, "cleanup_copies.html", pairs=pairs, total=p.total, paging=p)


@router.get("/cleanup/similar", response_class=HTMLResponse)
def similar_page(request: Request, kind: str = "all", keep: str = "raw", pg: int = Query(1, alias="page", ge=1),
                 per: str | None = None, v=Depends(viewer), c=Depends(con), s: Site = Depends(site)):
    """Groups of similar shots to clear; a member's of the photos they see, to suggest for removal, without Keep (the
    library's lists are the admins') and without clearing every group at once."""
    if kind not in cleanup.SIMILAR_KINDS:
        raise HTTPException(404)
    p = paging(request, "similar", pg, per, "25")
    own = listed(c, v)
    members = cleanup.similar_members(c, own)
    # how many of each kind, kept a minute as the Cleanup page's numbers are: paging through them counts nothing again
    counts = s.keep(v, ("cleanup", "similar kinds"), COUNTS_FOR, lambda: cleanup.similar_counts(c, members=members))
    bulk = kind in cleanup.COPY_KINDS and not v.limited
    ticked = len(cleanup.similar_ticked(c, kind, keep != "jpeg", members)) if bulk else 0
    groups = p.fill(lambda offset, size: cleanup.similar_groups(c, kind, keep != "jpeg", offset, size, members=members))
    return page(request, "cleanup_similar.html", groups=groups, total=p.total, paging=p,
                kind=kind, keep=keep, kinds=cleanup.SIMILAR_KINDS,
                hint=cleanup.SIMILAR_HINTS[kind], counts=counts, bulk=bulk, ticked=ticked,
                page_query={"kind": kind, "keep": keep} if kind == "raw" else {"kind": kind})


@router.post("/api/similar/remove", dependencies=[Depends(from_app)])
def remove_ticked_similar(body: ImageIds, c=Depends(con), s: Site = Depends(site)):
    """The ticked photos of Similar shots; one stays when those left of its group are damaged or gone from the disk."""
    return moved_answer(cleanup.remove_images(c, s.live(c), body.image_ids, body.reason, similar=True))


@router.post("/api/similar/remove-all", dependencies=[Depends(from_app)])
def remove_all_similar(kind: str = Query(), keep: str = "raw", c=Depends(con), s: Site = Depends(site)):
    if kind not in cleanup.COPY_KINDS:
        raise HTTPException(400, "Only copies of one picture can be removed from every group at once.")
    return moved_answer(cleanup.remove_similar(c, s.live(c), kind, keep != "jpeg"))


@router.get("/cleanup/blurry", response_class=HTMLResponse)
def blurry_page(request: Request, pg: int = Query(1, alias="page", ge=1), per: str | None = None,
                v=Depends(viewer), c=Depends(con), s: Site = Depends(site)):
    """Photos with almost no sharp detail, worst first; a member's of the photos they see, to suggest for removal."""
    p = paging(request, "blurry", pg, per, "100")
    below = s.live(c).blurry_below
    own = listed(c, v)
    images = p.fill(lambda offset, size: cleanup.blurry(c, below, offset, size, own))
    return page(request, "cleanup_list.html", title="Blank and blurry", images=images, total=p.total, paging=p,
                reason="blank or blurry", kind="blurry",
                unmeasured=0 if v.limited else cleanup.summary(c, below, {"unmeasured"})["unmeasured"])


def own_uploads(c, v) -> set[int]:
    """The photos a member uploaded and nobody else has: every copy of them on the share is in their uploads folder.
    Those are theirs to move to Removed (routes/photos.py); a photo with a copy elsewhere is the library's, for an
    admin to clean up."""
    folder = (v.account or {}).get("upload_folder")
    if not folder:
        return set()
    return {r[0] for r in c.execute("""SELECT image_id FROM file WHERE NOT missing AND image_id IS NOT NULL
                                       GROUP BY image_id HAVING sum(path LIKE :under ESCAPE '!') = count(*)""",
                                    {"under": catalog.under(folder)})}


@router.get("/cleanup/reference/{kind}", response_class=HTMLResponse)
def reference_page(request: Request, kind: str, pg: int = Query(1, alias="page", ge=1), per: str | None = None,
                   v=Depends(viewer), c=Depends(con)):
    """Photos taken to remember something (cleanup.REFERENCE); a member's of the photos they see, to suggest for
    removal."""
    if kind not in cleanup.REFERENCE:
        raise HTTPException(404)
    p = paging(request, "reference", pg, per, "100")
    images = reference(c, v)[kind]
    p.total = len(images)
    s = catalog.stats(c)
    return page(request, "cleanup_list.html", title=cleanup.REFERENCE_LABELS[kind],
                images=images[p.offset:p.offset + p.size], total=p.total, paging=p,
                reason=cleanup.REFERENCE_LABELS[kind].lower(), kind=kind,
                phrases=cleanup.REFERENCE[kind], described=s["described"], to_describe=s["to_describe"])


@router.get("/cleanup/removed", response_class=HTMLResponse)
def removed_page(request: Request, c=Depends(con), s: Site = Depends(site)):
    batches = cleanup.removed_batches(c)
    return page(request, "cleanup_removed.html", batches=batches, total=sum(b["files"] for b in batches),
                total_bytes=sum(b["bytes"] for b in batches), watched=s.live(c).folders)


@router.get("/cleanup/kept", response_class=HTMLResponse)
def kept_page(request: Request, c=Depends(con)):
    images, pairs = cleanup.kept(c)
    return page(request, "cleanup_kept.html", images=images, pairs=pairs)


@router.post("/api/cleanup/copies", dependencies=[Depends(from_app)])
def remove_copies(remove_from: int = Query(), keep_in: int = Query(), c=Depends(con), s: Site = Depends(site)):
    return moved_answer(cleanup.remove_copies(c, s.live(c), remove_from, keep_in), files=True)
