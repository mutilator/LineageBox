"""Settings → Usage reports (admins): which parts of the daily usage report LineageBox sends its project
(telemetry.py), what was sent last and what the next one holds, and deleting what was sent. The page links to the
documentation's page that says what each part sends, field by field (docs/telemetry.md, the wiki's Telemetry)."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from lineagebox import telemetry
from lineagebox.config import Config
from lineagebox.web.common import ADMIN, from_app
from lineagebox.web.deps import con, page, site, writer
from lineagebox.web.site import Site

router = APIRouter()
ACCESS = {
    "/settings/usage-reports": ADMIN,
    "/api/usage-reports": ADMIN,
    "/api/usage-reports/forget": ADMIN,
}
DOCS = "https://github.com/{}/wiki/Telemetry"  # docs/telemetry.md, as the wiki has it (.github/wiki.py)


def docs_link(now: Config) -> str:
    """Where the documentation of usage reports is: the wiki of the repository releases come from (a fork's own)."""
    return DOCS.format(now.update_repository or Config.update_repository)


@router.get("/settings/usage-reports", response_class=HTMLResponse)
def usage_page(request: Request, c=Depends(con), s: Site = Depends(site)):
    now = s.live(c)
    return page(request, "settings_usage.html", nav="settings", cfg=now, usage=telemetry.page(c, now),
                docs=docs_link(now), sections=telemetry.SECTIONS)


@router.post("/api/usage-reports", dependencies=[Depends(from_app)])
def save_usage(body: dict, w=Depends(writer), s: Site = Depends(site)):
    """The parts ticked ("send": a list of SECTIONS); from now on reports may be sent, and the menu stops asking."""
    telemetry.choose(w, s.cfg, body.get("send", []))
    s.shared["at"] = -1e9
    s.usage_asked["at"] = -1e9
    return {"message": "Saved."}


@router.post("/api/usage-reports/forget", dependencies=[Depends(from_app)])
def forget_usage(w=Depends(writer), s: Site = Depends(site)):
    if not telemetry.forget(w, s.live(w)):
        return {"message": "No report was sent yet: there is nothing to delete."}
    return {"message": "Deleted: the service keeps no report from this LineageBox any more."}
