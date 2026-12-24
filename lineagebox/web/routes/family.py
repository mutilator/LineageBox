"""Family links by id, how a child belongs to a parent (birth, adopted, foster), the family checks, partners together
or not, and the person marked as me."""
from fastapi import APIRouter, Depends, HTTPException

from lineagebox import catalog, changes, family, family_check, settings
from lineagebox.web.common import (ADMIN, MEMBER, CheckBody, MeBody, PediBody, UnlinkBody, family_spec, from_app,
                                   people_or_404, seen_people)
from lineagebox.web.deps import con, viewer, writer

router = APIRouter()
ACCESS = {
    "/api/family/unlink": MEMBER,
    "/api/family/link": MEMBER,
    "/api/family/checks/ok": ADMIN,
    "/api/family/current": MEMBER,
    "/api/family/me": ADMIN,
    "/api/family/kind": MEMBER,
}


@router.post("/api/family/unlink", dependencies=[Depends(from_app)])
def unlink(body: UnlinkBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    people_or_404(c, body.a, body.b)
    a, b = catalog.person(c, body.a)["name"], catalog.person(c, body.b)["name"]
    done = "Took off " + {"parent": f"{b} as {a}'s parent", "sibling": f"{a} and {b} as brother or sister",
                          "partner": f"{a} and {b} as a couple"}.get(body.kind, f"{a} as {b}'s {body.what}")
    with changes.tracking(w, v, "family", done, family_spec(v, body.a, body.b)) as kept:
        family.unlink(w, body.kind, body.a, body.b, body.what)
    return {"message": f"{done}.", "undo": kept.id}


@router.post("/api/family/link", dependencies=[Depends(from_app)])
def link_ids(body: UnlinkBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """b is a's <what> ("parent", "mother"), for people already known by id (the name may be shared)."""
    if catalog.person(c, body.a) is None or catalog.person(c, body.b) is None:
        raise HTTPException(404, "No such person")
    names = (catalog.person(c, body.b)["name"], catalog.person(c, body.a)["name"])
    done = f"Linked {names[0]} as {names[1]}'s {body.what}"
    with changes.tracking(w, v, "family", done, family_spec(v, body.a, body.b)) as kept:
        family.link(w, body.a, body.what, body.b, shown=seen_people(v))
    return {"message": f"{done}.", "undo": kept.id}


@router.post("/api/family/checks/ok", dependencies=[Depends(from_app)])
def family_check_ok(body: CheckBody, c=Depends(con)):
    """A problem on Cleanup → Family tree that is right as it is: not listed again."""
    family_check.mark_ok(c, body.key)
    return {}


@router.post("/api/family/current", dependencies=[Depends(from_app)])
def set_current_partner(body: UnlinkBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    people_or_404(c, body.a, body.b)
    current = body.what == "current"
    done = (f"Said {catalog.person(c, body.a)['name']} and {catalog.person(c, body.b)['name']} are "
            f"{'partners' if current else 'former partners'}")
    with changes.tracking(w, v, "family", done, family_spec(v, body.a, body.b)) as kept:
        family.set_current(w, body.a, body.b, current, seen_people(v))
    return {"message": f"{done}.", "undo": kept.id}


@router.post("/api/family/me", dependencies=[Depends(from_app)])
def set_me(body: MeBody, c=Depends(con)):
    if catalog.person(c, body.person_id) is None:
        raise HTTPException(404, "No such person")
    settings.put(c, "me", body.person_id)
    return {}


@router.post("/api/family/kind", dependencies=[Depends(from_app)])
def set_kind(body: PediBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """A child entered as born to a parent was adopted, or fostered, or the other way round."""
    people_or_404(c, body.child, body.parent)
    if not c.execute("SELECT 1 FROM parent WHERE child_id = ? AND parent_id = ?", (body.child, body.parent)).fetchone():
        raise HTTPException(404, "They aren't entered as parent and child.")
    names = (catalog.person(c, body.child)["name"], catalog.person(c, body.parent)["name"])
    word = {"birth": "born to", "adopted": "adopted by", "foster": "fostered by"}.get(body.kind, body.kind)
    with changes.tracking(w, v, "family", f"Said {names[0]} was {word} {names[1]}",
                          family_spec(v, body.child, body.parent)) as kept:
        family.set_pedi(w, body.child, body.parent, body.kind, seen_people(v))
    return {"undo": kept.id}
