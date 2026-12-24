"""LineageBox's API (/api/v1/...) and its MCP endpoint (/mcp), for AI assistants and scripts (docs/api.md). Both are
made from api_tools.TOOLS: each tool is one address of the API and one tool of the MCP server, with the same checks.

Only an app's token is taken here (Authorization: Bearer, apps.py; the gate in app.py looks it up), never a browser's
session, so no other site's page can use them through a signed-in browser: that is what common.from_app is for on
the site's own changes. A token acts as the account that let it in; one that may only look can't change anything.

The MCP endpoint is the Streamable HTTP transport (MCP 2025-06-18), answering each JSON-RPC message with JSON (it
has nothing to say on its own, so a GET has no stream: 405). Tools only: no resources or prompts."""
import json
import sqlite3
import traceback

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from lineagebox import __version__, errors
from lineagebox.web import api_tools
from lineagebox.web.api_tools import TOOLS, Call, Tool
from lineagebox.web.common import ADMIN, MEMBER, catalog_trouble
from lineagebox.web.deps import con, site, viewer
from lineagebox.web.site import Site

router = APIRouter()
ACCESS = {t.path: (ADMIN if t.admin else MEMBER) for t in TOOLS.values()} | {"/mcp": MEMBER}
# bodies over common.BODY_MOST: a GEDCOM file or a file through MCP, and an upload (read in pieces, to its limit)
BODIES = {"/mcp": 64 * 2**20, "/api/v1/imports": 128 * 2**20, "/api/v1/files": None}
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # MCP versions answered, newest first


def bearer(request: Request) -> dict:
    """The grant of the app's token the gate found: every route here needs one (the gate turned away the rest)."""
    grant = getattr(request.state, "token", None)
    if grant is None:
        raise HTTPException(401, "This needs an app's token.")
    return grant


def _endpoint(t: Tool):
    """The API's route for a tool: its ids from the address, the rest from the query (GET) or a JSON body (POST)."""
    async def endpoint(request: Request, v=Depends(viewer), c=Depends(con), s: Site = Depends(site),
                       grant=Depends(bearer)):
        args = dict(request.path_params)
        extra = {}
        if t.method == "GET":
            args |= dict(request.query_params)
        elif t.name == "upload_file":  # the file is the body: its name and folder are in the query
            args |= dict(request.query_params)
            extra["stream"] = request.stream()
        else:
            raw = await request.body()
            try:
                body = json.loads(raw) if raw.strip() else {}
            except ValueError:
                raise HTTPException(400, "The body should be JSON.") from None
            if not isinstance(body, dict):
                raise HTTPException(400, "The body should be a JSON object.")
            args = body | args  # the address's ids win
        call = Call(request, s, v, c, grant)
        try:
            answer = await api_tools.run(t, call, args, **extra)
        finally:
            call.close()
        request.state.changed = t.write
        return JSONResponse(answer)
    endpoint.__name__ = f"api_{t.name}"
    endpoint.__doc__ = t.description
    return endpoint


for _t in TOOLS.values():
    router.add_api_route(_t.path, _endpoint(_t), methods=[_t.method], name=f"api_{_t.name}")


# ---- MCP ------------------------------------------------------------------------------------------------------------

def _for(t: Tool, v, grant: dict) -> bool:
    """Whether the app may use the tool: admins' tools for admins, changes for a token that may make them."""
    return (v.admin or not t.admin) and (grant.get("scope") == "write" or not t.write)


def _listed(t: Tool) -> dict:
    return {"name": t.name, "title": t.title, "description": t.description, "inputSchema": t.schema,
            "annotations": {"title": t.title, "readOnlyHint": not t.write, "destructiveHint": t.destructive,
                            "idempotentHint": not t.write, "openWorldHint": False}}


def _error(id_, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def _refused(id_, said: str) -> dict:
    """A tool that couldn't: MCP has it said in a result, so that the assistant reads why and can do better."""
    return {"jsonrpc": "2.0", "id": id_, "result": {"content": [{"type": "text", "text": said}], "isError": True}}


async def _answer(message, request: Request, s: Site, v, c, grant: dict) -> dict | None:
    """One JSON-RPC message's answer, or None for a notification."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return _error(message.get("id") if isinstance(message, dict) else None, -32600, "Not a JSON-RPC 2.0 request.")
    method, id_, params = message["method"], message.get("id"), message.get("params") or {}
    if "id" not in message:
        return None  # notifications/initialized, cancelled...: nothing to answer
    if method == "initialize":
        asked = params.get("protocolVersion") if isinstance(params, dict) else None
        return {"jsonrpc": "2.0", "id": id_, "result": {
            "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "lineagebox", "title": "LineageBox", "version": __version__},
            "instructions": api_tools.INSTRUCTIONS}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": id_, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": id_, "result": {
            "tools": [_listed(t) for t in TOOLS.values() if _for(t, v, grant)]}}
    if method in ("resources/list", "prompts/list", "resources/templates/list"):
        key = {"resources/list": "resources", "prompts/list": "prompts",
               "resources/templates/list": "resourceTemplates"}[method]
        return {"jsonrpc": "2.0", "id": id_, "result": {key: []}}
    if method != "tools/call":
        return _error(id_, -32601, f"No such method: {method}")
    if not isinstance(params, dict) or not isinstance(params.get("name"), str):
        return _error(id_, -32602, "tools/call takes a tool's name and its arguments.")
    t = TOOLS.get(params["name"])
    if t is None or not (v.admin or not t.admin):
        return _error(id_, -32602, f"No such tool: {params['name']}")
    args = params.get("arguments") or {}
    if not isinstance(args, dict):
        return _error(id_, -32602, "arguments should be an object.")
    call = Call(request, s, v, c, grant)
    try:
        found = await api_tools.run(t, call, args)
    except (errors.Problem, HTTPException) as e:
        return _refused(id_, str(e) if isinstance(e, errors.Problem) else str(e.detail))
    except Exception as e:  # not a bare 500 or 503, which an assistant can only take for a server that is broken
        if isinstance(e, sqlite3.OperationalError) and (said := catalog_trouble(e)):
            return _refused(id_, said)
        traceback.print_exc()
        return _refused(id_, f"Something went wrong in LineageBox ({type(e).__name__}); its log says more. Look at what is "
                             "there before trying again.")
    finally:
        call.close()
    if t.write:
        request.state.changed = True
    return {"jsonrpc": "2.0", "id": id_, "result": {
        "content": [{"type": "text", "text": json.dumps(found, ensure_ascii=False)}], "structuredContent": found}}


@router.post("/mcp")
async def mcp(request: Request, v=Depends(viewer), c=Depends(con), s: Site = Depends(site),
              grant=Depends(bearer)):
    """MCP's Streamable HTTP endpoint: a JSON-RPC message (or, as MCP 2025-03-26 allowed, a list of them) in, its
    answer out as JSON; 202 for notifications alone."""
    origin = request.headers.get("origin")
    if origin and origin.split("://", 1)[-1] != request.headers.get("host", ""):  # MCP: a page elsewhere is refused
        raise HTTPException(403, "Not from another site's page.")
    request.state.changed = False  # a look changes nothing: the kept answers stay (app.py)
    try:
        body = json.loads(await request.body())
    except ValueError:
        return JSONResponse(_error(None, -32700, "That isn't JSON."), status_code=400)
    many = isinstance(body, list)
    answers = [a for m in (body if many else [body]) if (a := await _answer(m, request, s, v, c, grant)) is not None]
    if not answers:
        return Response(status_code=202)
    return JSONResponse(answers if many else answers[0])
