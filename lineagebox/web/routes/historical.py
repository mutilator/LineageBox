"""The Historical page (historical.py): the people the family's papers are about, each with their papers hung as a
museum would; all of them by collection, kind and decade written; and each paper's own page to read, its pages beside
their words; and the changes people make to a paper: what it is, its words, its pages. Papers are seen as photos
are: a member's connection holds those they may see, with their pages."""
import json
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from lineagebox import (access, catalog, changes, documents, family, historical, introductions, life, moments,
                        paper_cards, paper_reading, paper_search, papers, search)
from lineagebox.folders import FolderIndex
from lineagebox.web.common import (MEMBER, derivative, from_app, images_or_404, kin_labels, paper_people_spec,
                                   paper_spec, people_or_404)
from lineagebox.web.deps import con, page, site, viewer, writer
from lineagebox.web.routes.files import shown
from lineagebox.web.site import Site

router = APIRouter()
ACCESS = {
    "/historical": MEMBER,
    "/historical/moments/{theme}": MEMBER,                     # every moment of one kind (moments.py)
    "/historical/timeline": MEMBER,                            # the family's moments by century and decade
    "/historical/people": MEMBER,                              # everyone the papers are about, A to Z
    "/historical/person/{person_id}": MEMBER,                  # someone's papers, hung as a museum would
    "/historical/{paper_id}": MEMBER,
    "/pp/{sha}/{n}": MEMBER,
    "/api/historical/{paper_id}/details": MEMBER,
    "/api/historical/{paper_id}/pages": MEMBER,
    "/api/historical/{paper_id}/pages/{n}/text": MEMBER,
    "/api/historical/{paper_id}/pages/{n}/read-again": MEMBER,
    "/api/historical/{paper_id}/pages/{n}/take-out": MEMBER,
    "/api/historical/{paper_id}/pages/{n}/move": MEMBER,
    "/search/papers": MEMBER,                                  # the search page's Historical part
    "/person/{person_id}/papers": MEMBER,                      # a person's page's Papers part
    "/api/historical/introduction/{paper_id}/skip": MEMBER,    # Show me another
    "/api/historical/{paper_id}/people/{person_id}": MEMBER,   # is it them? (the card's suggestions)
}
PER_PAGE = 60  # papers listed a page at a time
NEAREST = 12  # people on the Historical page, the viewer's closest family first; the rest on /historical/people
SEARCHED_MOMENTS = 12  # moments a search of the papers shows above them
SEARCH_SHOWN = 8  # papers the search page shows, the best first; the rest on the Historical page
MANY = 24  # people linked to a paper past which its page folds their names away (a book's chapter names a hundred)


class DetailsBody(BaseModel):
    kind: str = Field(min_length=1, max_length=60)
    title: str = Field("", max_length=200)
    written: str = Field("", max_length=120)
    sender: str = Field("", max_length=200)
    recipient: str = Field("", max_length=200)
    summary: str | None = Field(None, max_length=historical.SUMMARY_LIMIT)


class TextBody(BaseModel):
    text: str = Field("", max_length=historical.TEXT_LIMIT)


class PagesBody(BaseModel):
    images: list[int] = Field(min_length=1, max_length=historical.PAGES_AT_ONCE)


class MoveBody(BaseModel):
    to: int


class YesBody(BaseModel):
    yes: bool


def _paper_or_404(c, paper_id: int):
    """A paper the viewer sees (on their connection), still in the library."""
    paper = historical.get(c, paper_id)
    if paper is None or not c.execute(f"SELECT 1 FROM image i WHERE i.id = ? AND {catalog.VISIBLE}",
                                      (paper_id,)).fetchone():
        raise HTTPException(404, "No such document")
    return paper


def _page_or_404(c, paper_id: int, n: int):
    """A page the viewer sees of a paper they see (not one an admin hid): its row's image_id."""
    _paper_or_404(c, paper_id)
    row = c.execute("SELECT image_id FROM paper_page WHERE paper_id = ? AND n = ?", (paper_id, n)).fetchone()
    if row is None:
        raise HTTPException(404, "No such page")
    return row


# ---- pages ---------------------------------------------------------------------------------------------------------

@router.get("/historical", response_class=HTMLResponse)
def historical_page(request: Request, kind: str = Query("", max_length=60), folder: int | None = None,
                    decade: str = Query("", max_length=8), sort: str = Query("written", max_length=10),
                    q: str = Query("", max_length=300), check: bool = False, nobody: bool = False,
                    every: bool = Query(False, alias="all"), pg: int = Query(1, alias="page", ge=1),
                    v=Depends(viewer), c=Depends(con), w=Depends(writer), s: Site = Depends(site)):
    """The papers the viewer sees: one to be introduced to (introductions.py), and the people they are about, by, to
    or name, each with a few of them (historical.by_person), and those linked to no one. Or all of them (every), what
    they can be narrowed to (kinds, collections, decades, those linked to no one) and a page of them; or those a
    search of their words finds, with the lines that match."""
    facets = s.keep(v, ("historical facets",), 60, lambda: historical.facets(c))
    q = q.strip()
    plain = not (q or kind or folder is not None or decade or check or nobody or every) and pg == 1
    people = s.keep(v, ("historical people",), 60, lambda: _people(c)) if facets["total"] else None
    intro = None
    if plain:
        intro = introductions.offer(c, c if v.admin else w, w, v)
        forget_waiting_mark(s, v)
    to_read = historical.counts(c)["to_read"] if v.admin else 0
    by_person = bool(people and people["people"])  # until someone is linked to a paper, the list is the page
    if plain and by_person:
        found = _moments(s, v, c)
        strips = [(t, _shown(c, moments.strip(found["by_theme"][t.key])), n) for t, n in moments.counts(found)]
        first = moments.default_line(found)  # what the timeline shows first: the viewer's own family
        dated = [m["year"] for m in found["all"] if m["year"] and (first is None or first in m["bloods"])]
        return page(request, "historical.html", nav="historical", facets=facets, people=people, listed=False,
                    by_person=True, intro=intro, to_read=to_read, q="", me=family.me(c), strips=strips,
                    near=_nearest(c, people["people"]), span=(min(dated), max(dated)) if dated else None,
                    on_timeline=len(dated), current="overview")
    unlinked = [p["id"] for p in people["nobody"]] if nobody and people else None
    found = historical.listing(c, kind, folder, decade, sort, ids=unlinked, to_check=check)
    asked, matched = [], []
    if q:  # the best match first, each with the lines that matched, within the filters
        allowed = {p["id"] for p in found}
        found = [p for p in paper_search.query(c, q) if p["id"] in allowed]
        # and the moments it is about: "immigration", "the Civil War", a place, a name
        keys, matched = moments.search(_moments(s, v, c), q, SEARCHED_MOMENTS)
        asked, matched = [moments.BY_KEY[k] for k in keys], _shown(c, matched)
    pages = max(1, -(-len(found) // PER_PAGE))
    pg = min(pg, pages)  # past the end (the last ones were just checked, or linked to someone): its last page
    shown = found[(pg - 1) * PER_PAGE:pg * PER_PAGE]
    names = {f["id"]: f["name"] for f in facets["collections"]}
    here = {k: val for k, val in (("kind", kind), ("folder", folder), ("decade", decade), ("q", q),
                                  ("check", 1 if check else None), ("nobody", 1 if nobody else None)) if val}
    if not here and by_person:
        here = {"all": 1}  # every paper, not the people

    def href(**change) -> str:
        """This list's address with some of its filters changed (to "" or None: taken off)."""
        query = {**here, **({"sort": sort} if sort != "written" else {}), **change}
        defaults = {"sort": "written", "page": 1}  # left out of the address, as are filters taken off
        return "?" + urlencode({k: val for k, val in query.items() if val not in ("", None) and defaults.get(k) != val})

    return page(request, "historical.html", nav="historical", facets=facets, papers=shown, total=len(found),
                pg=pg, pages=pages, kind=kind, folder=folder, decade=decade,
                sort=sort, here=here, href=href, folder_name=names.get(folder), collection_names=names,
                to_read=to_read, undated=historical.UNDATED, q=q, intro=intro, check=check, nobody=nobody,
                listed=True, by_person=by_person, unlinked=len(people["nobody"]) if people else 0,
                moments=matched, asked=asked, current="all")


def _people(c) -> dict:
    """historical.by_person (their faces are found for those shown: a family history names a thousand people)."""
    return historical.by_person(c)


def _moments(s: Site, v, c) -> dict:
    """moments.collect, kept a minute for each viewer, as the people are."""
    return s.keep(v, ("historical moments", v.me), 60, lambda: moments.collect(c))


def _linked(m: dict) -> dict:
    """A moment with where it leads: the page of the paper that tells it, else the page of the one it is about."""
    p = m["paper"]
    href = (f"/historical/{p['id']}" + (f"#page-{p['page']}" if p["page"] else "")) if p else f"/person/{m['people'][0]}"
    return m | {"href": href}


def _shown(c, items: list[dict]) -> list[dict]:
    """Moments to show as cards: where each leads, and the face of the one it is about."""
    return [_linked(m) | {"face": life.portrait(c, m["people"][0])} for m in items]


def _nearest(c, people: list[dict]) -> list[dict]:
    """The people the papers are about, the viewer's closest family first (their own line before cousins), then those
    with the most papers: the first NEAREST of them, with what they are to the viewer and their face."""
    ego = family.me(c)
    rel = family.relations_to(family.load(c), ego) if ego is not None else {}
    ranked = sorted(people, key=lambda p: (rel[p["id"]].distance if p["id"] in rel else 99, -p["count"],
                                           p["name"].casefold()))
    return [p | {"kin": "you" if p["id"] == ego else moments.short_kin(rel[p["id"]].label) if p["id"] in rel else "",
                 "face": life.portrait(c, p["id"])} for p in ranked[:NEAREST]]


@router.get("/historical/moments/{theme}", response_class=HTMLResponse)
def historical_moments(request: Request, theme: str, order: str = Query("family", max_length=10), v=Depends(viewer),
                       c=Depends(con), s: Site = Depends(site)):
    """Every moment of one kind (moments.THEMES): the viewer's closest family first, or by date."""
    if theme not in moments.BY_KEY:
        raise HTTPException(404, "No such kind of moment")
    found = _moments(s, v, c)
    items = found["by_theme"][theme]
    if order == "date":
        items = sorted(items, key=lambda m: (m["sort"] is None, m["sort"] or "", m["event"]))
    return page(request, "historical_moments.html", nav="historical", theme=moments.BY_KEY[theme],
                items=_shown(c, items), order=order, themes=moments.counts(found), current="")


@router.get("/historical/timeline", response_class=HTMLResponse)
def historical_timeline(request: Request, theme: str = Query("", max_length=20),
                        whose: str = Query("", max_length=20), direct: bool = False, line: bool = False,
                        v=Depends(viewer), c=Depends(con), s: Site = Depends(site)):
    """The family's moments along the years, by century and decade: every kind, or one; the viewer's own family
    first (their blood relatives), else a partner's or a parent's side (moments.lines_of), or everyone's; and of
    those, the direct line alone (direct; line=1 is the address it had before)."""
    found = _moments(s, v, c)
    theme = theme if theme in moments.BY_KEY else ""
    lines = {str(r["id"]): r["id"] for r in found["lines"]}
    chosen = None if whose == "all" else lines.get(whose, moments.default_line(found))
    direct = (direct or line) and chosen is not None
    eras = moments.timeline(found, theme, chosen, direct)
    for era in eras:
        for d in era["decades"]:
            d["moments"] = [_linked(m) for m in d["moments"]]

    def link(**change) -> str:
        """This page's address with one choice changed."""
        q = {"theme": theme, "whose": "all" if chosen is None else str(chosen), "direct": "1" if direct else ""}
        q |= change
        if q["whose"] == "all":
            q["direct"] = ""
        return "/historical/timeline?" + urlencode({k: x for k, x in q.items() if x})

    return page(request, "historical_timeline.html", nav="historical", eras=eras, themes=moments.counts(found),
                theme=theme, lines=found["lines"], whose=chosen, direct=direct, link=link, current="timeline")


def _surname(name: str) -> str:
    words = re.sub(r"\s*\(\d{4}\)$|\s+(?:Jr|Sr|II|III|IV)\.?$", "", name).split()
    return words[-1] if words else name


@router.get("/historical/people", response_class=HTMLResponse)
def historical_people(request: Request, q: str = Query("", max_length=80), v=Depends(viewer), c=Depends(con),
                      s: Site = Depends(site)):
    """Everyone the papers the viewer sees are about, by, to or name, A to Z by surname, with how many papers each:
    or those whose name has the words typed."""
    people = s.keep(v, ("historical people",), 60, lambda: _people(c))
    rows = people["people"]
    words = q.casefold().split()
    if words:
        rows = [p for p in rows if all(w in p["name"].casefold() for w in words)]
    groups: dict[str, list] = {}
    for p in sorted(rows, key=lambda p: (_surname(p["name"]).casefold(), p["name"].casefold())):
        groups.setdefault(_surname(p["name"])[:1].upper() or "?", []).append(p)
    kin = {pid: moments.short_kin(label) for pid, label in kin_labels(c).items()}
    return page(request, "historical_people.html", nav="historical", groups=groups, shown=len(rows),
                total=len(people["people"]), nobody=len(people["nobody"]), q=q, kin=kin, me=family.me(c),
                current="people")


@router.get("/historical/person/{person_id}", response_class=HTMLResponse)
def person_history(request: Request, person_id: int, v=Depends(viewer), c=Depends(con)):
    """Someone's papers, hung as a museum would: their portrait and years, a line across their life with the papers
    along it, a gallery for each part of a life (life records, the news, letters, school and honors...), and the
    papers the AI wasn't sure name them, to say yes or no."""
    people_or_404(c, person_id)
    who = c.execute(f"SELECT p.id, p.name, {paper_cards.LIFE} FROM person p WHERE p.id = ?", (person_id,)).fetchone()
    found = historical.for_person(c, person_id)
    theirs = {p["id"] for p in found}
    dated = sorted(p["dated"][:4] for p in found if p["dated"])
    return page(request, "historical_person.html", nav="historical", who=who, face=life.portrait(c, person_id),
                years=paper_cards.life_years(who["birth_date"], who["death_date"]),
                kin=kin_labels(c).get(person_id, ""), me=family.me(c), total=len(found),
                written=(dated[0], dated[-1]) if dated else None, galleries=historical.galleries(found),
                timeline=historical.timeline(found, who["birth_date"], who["death_date"]),
                suggested=[p for p in historical.suggested_for(c, person_id) if p["id"] not in theirs])


@router.get("/historical/{paper_id}", response_class=HTMLResponse)
def paper_page(request: Request, paper_id: int, v=Depends(viewer), c=Depends(con), w=Depends(writer),
               s: Site = Depends(site)):
    """One paper to read: its pages, each beside its words, what it is and where it came from, and what can be done to
    it. A later page's own address leads to its paper, at that page."""
    first = historical.paper_of(c, paper_id)
    if first is not None and first != paper_id:
        n = c.execute("SELECT n FROM paper_page WHERE paper_id = ? AND image_id = ?", (first, paper_id)).fetchone()
        return RedirectResponse(f"/historical/{first}" + (f"#page-{n[0]}" if n else ""), 303)
    paper = _paper_or_404(c, paper_id)
    introductions.mark_seen(w, v, paper_id)  # opened: never offered to them again
    forget_waiting_mark(s, v)
    pages = historical.pages(c, paper_id)
    for p in pages:
        p["lines"] = (p["text"] or "").split("\n") if p["text"] else []
        if p["sha256"]:
            p["picture"] = f"/p/{p['sha256']}"
        elif p["n"] == 1 or paper["format"] == "pdf" and not paper["unreadable"]:
            p["picture"] = f"/p/{paper['sha256']}" if p["n"] == 1 else f"/pp/{paper['sha256']}/{p['n']}"
        else:
            p["picture"] = None
    files = [f for f in catalog.image_files(c, paper_id) if not f["missing"]]
    collection = historical.collection(c, paper_id)
    beside = historical.beside(c, paper_id) if paper["media"] == "photo" else []
    named = paper_cards.people(c, paper_id)
    in_it = [p for p in named if p["state"] in ("auto", "user")]
    there = {p["n"] for p in pages}  # the pages the viewer sees
    for x in in_it:  # the pages they are on, when known: on their chip, and each page lists who is on it
        x["at"] = [n for n in historical.page_list(x["pages"]) if n in there]
        x["at_label"] = historical.page_ranges(x["at"])
    for p in pages:
        p["people"] = [x for x in in_it if p["n"] in x["at"]]
    linked = {p["person_id"] for p in in_it}
    # those added by hand: to the paper, or to a scan that became one of its later pages
    added = [dict(r) for r in c.execute("""
        SELECT p.id AS person_id, p.name, l.image_id, g.n FROM image_person l JOIN person p ON p.id = l.person_id
        LEFT JOIN paper_page g ON g.paper_id = :paper AND g.image_id = l.image_id AND g.n > 1
        WHERE l.image_id = :paper OR g.n IS NOT NULL ORDER BY p.name, g.n""", {"paper": paper_id})
             if r["person_id"] not in linked]
    for p in pages:
        p["people"] += [x for x in added if x["n"] == p["n"]]
    suggested = [p | {"years": paper_cards.life_years(p["birth_date"], p["death_date"])}
                 for p in named if p["state"] == "suggested"]
    return page(request, "paper.html", nav="historical", paper=paper, pages=pages, kinds=documents.KINDS, many=MANY,
                download=files[0]["id"] if files else None, collection=collection, beside=beside,
                citations=documents.citations(c, paper_id), can_regroup=paper["media"] == "photo",
                file_paper=paper["media"] == "document", in_it=in_it, added=added, suggested=suggested,
                places=json.loads(paper["places"]) if paper["places"] else [],
                related=historical.related(c, paper_id))


@router.get("/pp/{sha}/{n}")
def paper_file_page(sha: str, n: int, v=Depends(viewer), c=Depends(con), s: Site = Depends(site)):
    """A later page of a PDF the viewer sees, drawn the first time it is asked for and kept (paper_reading)."""
    if not shown(v, sha) or not 2 <= n <= papers.MOST_PAGES:
        raise HTTPException(404)
    row = c.execute(f"""SELECT i.id FROM image i JOIN paper_page p ON p.paper_id = i.id AND p.n = ?
                        WHERE i.sha256 = ? AND i.media = 'document' AND i.format = 'pdf' AND {catalog.VISIBLE}""",
                    (n, sha)).fetchone()
    if row is None:
        raise HTTPException(404)
    if not s.cfg.page_path(sha, n).is_file():
        try:
            paper_reading.drawn_page(c, s.cfg, row[0], sha, n)
        except (OSError, papers.Unreadable, papers.Damaged):
            raise HTTPException(404) from None
    return derivative(s.cfg.page_path(sha, n), "image/jpeg")


def forget_waiting_mark(s: Site, v) -> None:
    """Something was offered or opened: the menu's mark is worked out again on their next page."""
    with s.kept.lock:
        s.kept.kept.pop(("papers waiting", introductions.key(v)), None)


@router.get("/search/papers", response_class=HTMLResponse)
def search_papers(request: Request, q: str = Query("", max_length=300), v=Depends(viewer), c=Depends(con)):
    """The search page's Historical part: the papers whose words match, the best first, with the lines that do.
    Its filters of people and years hold for papers too."""
    f = search.checked(c, search.Filters.from_params(request.query_params))
    q = q.strip()
    found = paper_search.query(c, q, people=f.people, year_from=f.year_from, year_to=f.year_to) if q else []
    return page(request, "_search_papers.html", papers=found[:SEARCH_SHOWN], total=len(found), q=q)


@router.get("/person/{person_id}/papers", response_class=HTMLResponse)
def person_papers(request: Request, person_id: int, v=Depends(viewer), c=Depends(con)):
    """A person's page's Papers part: the papers about them, by them, to them, or naming them."""
    if c.execute("SELECT 1 FROM person WHERE id = ?", (person_id,)).fetchone() is None:
        raise HTTPException(404, "No such person")
    return page(request, "_person_papers.html", papers=historical.for_person(c, person_id), person_id=person_id)


# ---- changes ---------------------------------------------------------------------------------------------------------

def _indexed(w, *paper_ids: int) -> None:
    """What was said of a paper is found by search at once, not after the worker's next pass."""
    folders = FolderIndex(w)
    for paper_id in paper_ids:
        search.index_group(w, paper_id, folders)
    w.commit()


@router.post("/api/historical/introduction/{paper_id}/skip", dependencies=[Depends(from_app)])
def skip_introduction(paper_id: int, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """Show me another: this one goes behind the rest."""
    _paper_or_404(c, paper_id)
    introductions.skip(w, v, paper_id)
    w.commit()
    return {}


@router.post("/api/historical/{paper_id}/people/{person_id}", dependencies=[Depends(from_app)])
def confirm_person(paper_id: int, person_id: int, body: YesBody, v=Depends(viewer), c=Depends(con),
                   w=Depends(writer)):
    """Whether someone the AI took a name in the paper for is them."""
    _paper_or_404(c, paper_id)
    if c.execute("SELECT 1 FROM person WHERE id = ?", (person_id,)).fetchone() is None:
        raise HTTPException(404, "No such person")
    row = c.execute("SELECT role FROM paper_person WHERE paper_id = ? AND person_id = ?",
                    (paper_id, person_id)).fetchone()
    with changes.tracking(w, v, "documents", "Said who is named in a document", paper_people_spec(paper_id)) as kept:
        paper_cards.confirm(w, paper_id, person_id, body.yes, row["role"] if row else "named")
    _indexed(w, paper_id)
    return {"undo": kept.id}


@router.post("/api/historical/{paper_id}/details", dependencies=[Depends(from_app)])
def save_details(paper_id: int, body: DetailsBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    _paper_or_404(c, paper_id)
    with changes.tracking(w, v, "documents", f"Said what a document is ({body.kind})", paper_spec(paper_id)) as kept:
        historical.set_details(w, paper_id, historical.Details(body.kind, body.title, body.written, body.sender,
                                                               body.recipient, body.summary))
    _indexed(w, paper_id)
    return {"message": "Saved.", "undo": kept.id}


@router.post("/api/historical/{paper_id}/pages/{n}/text", dependencies=[Depends(from_app)])
def save_text(paper_id: int, n: int, body: TextBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """A person's words for a page: typed, or the AI's corrected."""
    _page_or_404(c, paper_id, n)
    with changes.tracking(w, v, "documents", f"Corrected the words of page {n} of a document",
                          paper_spec(paper_id)) as kept:
        historical.set_text(w, paper_id, n, body.text)
    _indexed(w, paper_id)
    return {"message": "Saved.", "undo": kept.id}


@router.post("/api/historical/{paper_id}/pages/{n}/read-again", dependencies=[Depends(from_app)])
def read_again(paper_id: int, n: int, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    _page_or_404(c, paper_id, n)
    historical.read_again(w, paper_id, n)
    w.commit()
    return {"message": "The AI reads it again on the worker's next pass."}


@router.post("/api/historical/{paper_id}/pages", dependencies=[Depends(from_app)])
def add_pages(paper_id: int, body: PagesBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    """Scans put after a paper's last page, in the order given: each one the viewer sees."""
    _paper_or_404(c, paper_id)
    images_or_404(c, v, body.images)
    if any(catalog.image(c, i) is None for i in body.images):
        raise HTTPException(404, "No such photo")
    with changes.tracking(w, v, "documents", f"Put {len(body.images)} page{'' if len(body.images) == 1 else 's'} "
                                             f"with a document", paper_spec(paper_id, body.images)) as kept:
        added = historical.add_pages(w, paper_id, body.images)
    _indexed(w, paper_id)
    return {"message": f"Added {added} page{'' if added == 1 else 's'}.", "undo": kept.id}


@router.post("/api/historical/{paper_id}/pages/{n}/take-out", dependencies=[Depends(from_app)])
def take_out(paper_id: int, n: int, v=Depends(viewer), c=Depends(con), w=Depends(writer), s: Site = Depends(site)):
    page_row = _page_or_404(c, paper_id, n)
    with changes.tracking(w, v, "documents", f"Took page {n} out of a document",
                          paper_spec(paper_id, [page_row[0]] if page_row[0] else [])) as kept:
        alone = historical.take_out(w, paper_id, n)
    _indexed(w, paper_id, alone)
    message = "It is a document of its own now."
    if v.limited and not access.compute(w, v.account, alone=s.viewers.alone).sees_image(alone):
        message += " Nobody from your part of the family is known to be on it, so you don't see it any more."
    return {"message": message, "undo": kept.id}


@router.post("/api/historical/{paper_id}/pages/{n}/move", dependencies=[Depends(from_app)])
def move_page(paper_id: int, n: int, body: MoveBody, v=Depends(viewer), c=Depends(con), w=Depends(writer)):
    _page_or_404(c, paper_id, n)
    with changes.tracking(w, v, "documents", f"Moved page {n} of a document", paper_spec(paper_id)) as kept:
        historical.move_page(w, paper_id, n, body.to)
    _indexed(w, paper_id)
    return {"undo": kept.id}
