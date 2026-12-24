"""Letting apps in (apps.py; docs/api.md): what an app reads to learn how to sign in (RFC 8414, RFC 9728), an app
registering itself (RFC 7591), the page where someone lets an app in, its code traded for tokens; and the Connected
apps page, where everyone sees the apps they let in, takes them back, and makes tokens for scripts of their own."""
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from markupsafe import escape
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from lineagebox import apps, i18n, passkeys
from lineagebox.web.common import MEMBER, PUBLIC, client_ip, from_app, recently_signed_in, tries_from
from lineagebox.web.deps import page, site, viewer
from lineagebox.web.site import Site

router = APIRouter()
ACCESS = {
    "/.well-known/oauth-protected-resource": PUBLIC,
    "/.well-known/oauth-protected-resource/mcp": PUBLIC,
    "/.well-known/oauth-authorization-server": PUBLIC,
    "/oauth/register": PUBLIC,      # an app, before anyone lets it in: changes nothing of the family's
    "/oauth/token": PUBLIC,         # the app's code (or refresh token) for its tokens
    "/oauth/authorize": MEMBER,     # the page where someone lets it in, signed in as themselves
    "/api/oauth/approve": MEMBER,
    "/connected-apps": MEMBER,
    "/api/connected-apps/token": MEMBER,
    "/api/connected-apps/{grant_id}/remove": MEMBER,
}
DOCS = "https://github.com/mutilator/LineageBox/blob/main/docs/api.md"
LETTING_IN = i18n.N_("let an app in")  # passkeys.may_add's words: a lasting way in, so only soon after signing in
MAKING = i18n.N_("make a token")


def base(request: Request) -> str:
    """This site's address as the app reached it."""
    return f"{request.url.scheme}://{request.headers.get('host', '')}"


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource(request: Request):
    """Where an app is turned away to (RFC 9728): which sign-in this API and the MCP endpoint take."""
    here = base(request)
    resource = here + ("/mcp" if request.url.path.endswith("/mcp") else "")
    return JSONResponse({"resource": resource, "authorization_servers": [here], "scopes_supported": list(apps.SCOPES),
                         "bearer_methods_supported": ["header"], "resource_name": "LineageBox",
                         "resource_documentation": DOCS})


@router.get("/.well-known/oauth-authorization-server")
def authorization_server(request: Request):
    """How an app signs in here (RFC 8414): OAuth 2.1's code flow with PKCE, apps registering themselves."""
    here = base(request)
    return JSONResponse({
        "issuer": here, "authorization_endpoint": f"{here}/oauth/authorize", "token_endpoint": f"{here}/oauth/token",
        "registration_endpoint": f"{here}/oauth/register", "scopes_supported": list(apps.SCOPES),
        "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
        "authorization_response_iss_parameter_supported": True, "service_documentation": DOCS})


def _oauth_error(error: str, description: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": description}, status_code=status,
                        headers={"Cache-Control": "no-store"})


async def _form(request: Request) -> dict:
    """The request's fields: a form, as OAuth sends them, or JSON."""
    raw = await request.body()
    if request.headers.get("content-type", "").startswith("application/json"):
        try:
            found = json.loads(raw or b"{}")
        except ValueError:
            return {}
        return found if isinstance(found, dict) else {}
    return dict(parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True))


@router.post("/oauth/register")
async def register(request: Request, s: Site = Depends(site)):
    """An app registers itself (RFC 7591), before anyone lets it in: its name and where to send people back to."""
    if not s.app_tries.allow(tries_from(request)):
        return _oauth_error("invalid_request", "Too many apps registered from here: try again in an hour.", 429)
    body = await _form(request)
    if not body:
        return _oauth_error("invalid_client_metadata", "Send the app's client_name and redirect_uris as JSON.")

    def work():
        with s.own_con() as c:
            return apps.register(c, body.get("client_name"), body.get("redirect_uris"), client_ip(request))
    try:
        made = await run_in_threadpool(work)
    except apps.Problem as e:
        return _oauth_error(e.error, str(e))
    return JSONResponse(made, status_code=201, headers={"Cache-Control": "no-store"})


@router.post("/oauth/token")
async def token(request: Request, s: Site = Depends(site)):
    """The app's code, with the verifier its challenge was made from, for its tokens; or its refresh token for new
    ones (RFC 6749 4.1.3, 6)."""
    if not s.app_tries.allow(tries_from(request)):
        return _oauth_error("invalid_request", "Too many tries from here: try again in an hour.", 429)
    f = await _form(request)
    grant = f.get("grant_type", "")

    def work():
        with s.own_con() as c:
            if grant == "authorization_code":
                return apps.take_code(c, f.get("code", ""), f.get("client_id", ""), f.get("redirect_uri", ""),
                                      f.get("code_verifier", ""))
            return apps.refresh(c, f.get("refresh_token", ""), f.get("client_id", ""))
    if grant not in ("authorization_code", "refresh_token"):
        return _oauth_error("unsupported_grant_type", "grant_type is authorization_code or refresh_token.")
    try:
        tokens = await run_in_threadpool(work)
    except apps.Problem as e:
        return _oauth_error(e.error, str(e))
    return JSONResponse(tokens, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


def _back(request: Request, uri: str, **params) -> str:
    """The app's address with the answer added to its query, and who answers (iss, RFC 9207: a refusal's too, as an app
    may take one without it for someone else's)."""
    joined = "&" if urlsplit(uri).query else "?"
    return uri + joined + urlencode({k: x for k, x in params.items() if x} | {"iss": base(request)})


def _app_for(s: Site, client_id: str, redirect_uri: str):
    """The app, and the address to send the person back to: refused (shown here, never sent back) when the app isn't
    registered or that address isn't one it registered."""
    with s.own_con() as c:
        app = apps.client(c, client_id)
    if app is None:
        raise HTTPException(400, "This app isn't registered here (or registered too long ago without being let in). "
                                 "Start connecting it again from the app.")
    if not redirect_uri:
        registered = json.loads(app["redirect_uris"])
        redirect_uri = registered[0] if len(registered) == 1 else ""
    if not redirect_uri or not apps.redirect_matches(app, redirect_uri):
        raise HTTPException(400, "This app asked to send you back to an address it didn't register: it isn't let in.")
    return app, redirect_uri


@router.get("/oauth/authorize", response_class=HTMLResponse)
def authorize(request: Request, client_id: str = Query("", max_length=100),
              redirect_uri: str = Query("", max_length=500), response_type: str = Query("", max_length=40),
              code_challenge: str = Query("", max_length=200), code_challenge_method: str = Query("", max_length=20),
              state: str = Query("", max_length=1000), scope: str = Query("", max_length=200),
              v=Depends(viewer), s: Site = Depends(site)):
    """The page where someone lets an app in, signed in as themselves: what it is, whom it would act as, and whether
    it may only look or also make changes."""
    app, redirect_uri = _app_for(s, client_id, redirect_uri)
    if response_type != "code":
        return RedirectResponse(_back(request, redirect_uri, error="unsupported_response_type", state=state), 303)
    if code_challenge_method != "S256" or not re.fullmatch(r"[A-Za-z0-9_-]{43}", code_challenge):
        return RedirectResponse(_back(request, redirect_uri, error="invalid_request", state=state,
                                      error_description="PKCE with S256 is needed."), 303)
    account = getattr(request.state, "account", None)
    wait = passkeys.may_add(account, i18n.gettext(LETTING_IN)) if account else None
    there = urlsplit(redirect_uri)
    return page(request, "connect_approve.html", app=app, redirect_uri=redirect_uri, challenge=code_challenge,
                state=state, wanted="write" if "write" in scope.split() else "read", wait=wait,
                back_to=there.hostname or f"{there.scheme}:", on_this_computer=there.hostname in apps.LOOPBACK,
                account=account, here=request.url.path + "?" + request.url.query)


class ApproveBody(BaseModel):
    client_id: str = Field(max_length=100)
    redirect_uri: str = Field(max_length=500)
    code_challenge: str = Field(max_length=200)
    state: str = Field("", max_length=1000)
    scope: str = Field("read", max_length=10)
    allow: bool = True


@router.post("/api/oauth/approve", dependencies=[Depends(from_app)])
def approve(request: Request, body: ApproveBody, v=Depends(viewer), s: Site = Depends(site)):
    """Let it in, or not: either way the person goes back to the app, with its code or with no."""
    app, redirect_uri = _app_for(s, body.client_id, body.redirect_uri)
    if not body.allow:
        return {"go": _back(request, redirect_uri, error="access_denied", state=body.state)}
    recently_signed_in(request, i18n.gettext(LETTING_IN))
    if body.scope not in apps.SCOPES:
        raise HTTPException(400, "Pick look only, or look and make changes.")
    with s.own_con() as c:
        code = apps.new_code(c, app["id"], v.account_id, redirect_uri, body.code_challenge, body.scope)
    return {"go": _back(request, redirect_uri, code=code, state=body.state)}


# ---- the Connected apps page ----------------------------------------------------------------------------------------

@router.get("/connected-apps", response_class=HTMLResponse)
def connected_apps(request: Request, v=Depends(viewer), s: Site = Depends(site)):
    """The apps and tokens the viewer let in (an admin also sees everyone else's), to take back; and a token to
    make for a script of their own."""
    with s.own_con() as c:
        mine = apps.listing(c, v.account_id)
        others = [g for g in apps.listing(c, None, everyone=True) if g["account_id"] != v.account_id] \
            if v.admin and v.account_id is not None else []
    account = getattr(request.state, "account", None)
    return page(request, "connected_apps.html", mine=mine, others=others, here=base(request),
                wait=passkeys.may_add(account, i18n.gettext(MAKING)) if account else None)


class TokenBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scope: str = Field("read", max_length=10)


@router.post("/api/connected-apps/token", dependencies=[Depends(from_app)])
def make_token(request: Request, body: TokenBody, v=Depends(viewer), s: Site = Depends(site)):
    """A token for a script, shown once: it acts as the viewer, as an app they let in would."""
    recently_signed_in(request, i18n.gettext(MAKING))
    with s.own_con() as c:
        made = apps.make_token(c, v.account_id, body.name, body.scope)
    shown = escape(made)
    copy = escape(i18n.gettext("Copy"))
    note = escape(i18n.gettext("Copy it now: it is shown only this once. Keep it as you would a password."))
    return {"html": f'<p class="new-token"><code>{shown}</code> <button type="button" data-copy="{shown}">{copy}'
                    f'</button></p><p class="hint">{note}</p>'}


@router.post("/api/connected-apps/{grant_id}/remove", dependencies=[Depends(from_app)])
def remove(grant_id: int, v=Depends(viewer), s: Site = Depends(site)):
    """Take an app or token back: theirs, or (an admin) anyone's. It stops working at once."""
    with s.own_con() as c:
        g = apps.get(c, grant_id)
        if g is None or (g["account_id"] != v.account_id and not v.admin):
            raise HTTPException(404, "No such app")
        apps.revoke(c, grant_id)
    return {"message": "Taken back: it can't reach LineageBox any more.", "reload": True}
