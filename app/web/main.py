"""The web process: the UI and the API it calls, apart from the engine (docs/build-loop-redesign.md §4).

    uvicorn app.main:app --host 127.0.0.1 --port 8091     the engine: runs all work, the only writer of data/
    uvicorn app.web.main:app --port 8090                   the web process (LOOPSMITH_ENGINE: where the engine is)

The routes are the engine's (app/main.py), declared once. READS run here, on the files under data/, inside
store.reads_only: a write raises instead of racing the engine. What they need of the engine's memory, the work queue
(a project's job running or queued, a chat busy), comes from its mirror (engine.Engine.refresh). Every other route,
and the sandbox desktop's WebSocket, is forwarded to the engine as it came. Nothing runs here, so this process can be
restarted at any time, for an update or a change to the API, without stopping a build.
"""
from fastapi import FastAPI, Request, WebSocket
from fastapi.routing import APIRoute, APIWebSocketRoute
from starlette.routing import Mount

from .. import main as engine_app
from ..api import access
from ..core import store
from .engine import Engine

# Reads that need only the files (and the mirrored queue). The rest need the engine: what only it has in memory (live
# model calls, model servers, Ollama pulls), the sandboxes it holds, or it changes something.
READS = {
    "/", "/api/chat-agents", "/api/debug/cost", "/api/guidance/presets", "/api/models/roles", "/api/projects",
    "/api/projects/{pid}", "/api/projects/{pid}/chat-files", "/api/projects/{pid}/chat-files/{name}",
    "/api/projects/{pid}/events", "/api/projects/{pid}/exploitation", "/api/projects/{pid}/file",
    "/api/projects/{pid}/git", "/api/projects/{pid}/git/branches", "/api/projects/{pid}/git/commit/{ref}",
    "/api/projects/{pid}/git/log", "/api/projects/{pid}/guidance", "/api/projects/{pid}/knowledge",
    "/api/projects/{pid}/knowledge/{name}", "/api/projects/{pid}/metrics", "/api/projects/{pid}/mockups",
    "/api/projects/{pid}/mockups/{name}", "/api/projects/{pid}/mockups/{name}/versions",
    "/api/projects/{pid}/mockups/{name}/versions/{ref}",
    "/api/projects/{pid}/quality", "/api/projects/{pid}/requirement-files",
    "/api/projects/{pid}/screenshots/{name}", "/api/projects/{pid}/sessions",
    "/api/projects/{pid}/sessions/{sid}", "/api/projects/{pid}/tree", "/api/projects/{pid}/usage",
    "/api/projects/{pid}/workspaces", "/api/settings", "/api/settings/sections", "/download/model-host/{name}",
}

engine = Engine()
app = FastAPI(title="Loopsmith web")


def _assemble() -> None:
    for r in engine_app.app.routes:
        if isinstance(r, APIRoute) and r.path.startswith("/engine/"):
            continue  # the engine's own, for this process
        if isinstance(r, APIRoute) and r.path in READS and r.methods == {"GET"}:
            app.router.routes.append(r)
        elif isinstance(r, APIRoute):
            app.add_api_route(r.path, forward, methods=sorted(r.methods), include_in_schema=False)
        elif isinstance(r, APIWebSocketRoute):
            app.add_api_websocket_route(r.path, relay)
        elif isinstance(r, Mount):  # the UI's files, noVNC
            app.router.routes.append(r)


async def forward(request: Request):
    return await engine.forward(request)


async def relay(ws: WebSocket):
    await engine.relay(ws)


@app.middleware("http")
async def reads_here(request: Request, call_next):
    """A read sees the engine's queue as it is now and writes nothing; no answer is cached (as the engine's)."""
    if request.method == "GET":
        await engine.refresh()
    with store.reads_only():
        resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


_assemble()
app.add_middleware(access.Guard)
