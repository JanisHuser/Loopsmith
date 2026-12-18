"""Loopsmith's engine: the HTTP API (app/api/, one router per area), the work it starts, and the static UI
(app/static/). Run alone it is all of Loopsmith in one process. With the web process in front (app/web/main.py) it
listens on 127.0.0.1 only and the web process serves the UI and the reads."""
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .api import (engine, exploitation, files, git, mockups, models, projects, sandbox, sandboxes, sessions, settings,
                  system, webui)
from .api.paths import NOVNC_DIR, STATIC
from .chat import sessions as chat
from .core import store
from .workspace import idle

app = FastAPI(title="Loopsmith")
for router in (system, projects, sandbox, sandboxes, files, sessions, mockups, git, settings, models, exploitation,
               engine):
    app.include_router(router.router)


@app.on_event("startup")
def recover_interrupted():
    """A restart kills running loops; mark them so the UI offers 'Continue loop' instead of looking busy."""
    for row in store.list_projects():
        if row["status"] in ("requirements", "planning", "testing", "building", "verifying"):
            store.update(row["id"], status="stopped",
                         phase_detail="Interrupted by a server restart. Press Continue loop to resume.")
        chat.drain_project(row["id"])  # messages queued for a loop or a turn the restart ended
    webui.start()  # the demo's web UI, on a port of its own
    idle.start()  # idle sandboxes are removed from now on


@app.middleware("http")
async def no_cache(request, call_next):
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


# --------------------------------------------------------------------------- UI
app.mount("/static", StaticFiles(directory=STATIC), name="static")
if NOVNC_DIR.is_dir():
    app.mount("/novnc", StaticFiles(directory=NOVNC_DIR), name="novnc")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
