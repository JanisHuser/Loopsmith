"""The project's sandbox container, the app it runs, and its remote desktop (noVNC)."""
import asyncio

from fastapi import APIRouter, HTTPException, WebSocket
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel

from ..core import store
from ..loop import runner
from ..workspace import sandbox, screenshots
from .deps import guard
from .paths import NOVNC_DIR

router = APIRouter()


@router.get("/api/projects/{pid}/sandbox")
def sandbox_status(pid: str):
    guard(store.load, pid)
    return sandbox.status(pid)


@router.post("/api/projects/{pid}/sandbox/{action}")
def sandbox_action(pid: str, action: str):
    guard(store.load, pid)
    if runner.is_running(pid):
        raise HTTPException(400, "stop the build loop first")
    if action == "reset":
        guard(sandbox.reset, pid)
    elif action == "rebuild":  # also drop the provisioned images: the playbooks run again on the next start
        guard(sandbox.reset, pid, "", True)
    elif action == "stop":
        guard(sandbox.stop, pid)
    elif action == "start":
        guard(sandbox.ensure, pid)
    else:
        raise HTTPException(404, "unknown action")
    return sandbox.status(pid)


@router.get("/api/projects/{pid}/sandbox/screenshot")
def sandbox_screenshot(pid: str, q: int = 70):
    guard(store.load, pid)
    try:
        img = sandbox.screenshot(pid, max(20, min(q, 95)))
    except sandbox.SandboxError as e:
        raise HTTPException(409, str(e)) from e
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def _app_defaults(p: dict) -> dict:
    """What Start app runs unless the user changed it: setup + run.start (web/GUI), or setup + run.smoke (CLI)."""
    plan = p.get("plan") or {}
    run = plan.get("run") or {}
    start = run.get("start") or run.get("smoke") or ""
    setup = plan.get("setup_command") or ""
    web = bool(run.get("start"))
    return {"command": f"{setup} && {start}" if setup and start else start,
            "url": screenshots.guess_url(run) if web else "", "ready": (run.get("ready") or "") if web else ""}


def _app_config(p: dict) -> dict:
    d, o = _app_defaults(p), p.get("app_run") or {}
    url = o.get("url", d["url"])
    return {"command": o.get("command") or d["command"], "url": url,
            "ready": d["ready"] if url == d["url"] else "",  # a custom URL is polled directly
            "defaults": d, "custom": bool(o)}


@router.get("/api/projects/{pid}/app")
def app_info(pid: str):
    p = guard(store.load, pid)
    return {**_app_config(p), "running": sandbox.app_running(pid)}


class AppIn(BaseModel):
    command: str | None = None  # None = keep; the plan's default value = forget the override
    url: str | None = None


@router.post("/api/projects/{pid}/app/start")
def app_start(pid: str, body: AppIn):
    p = guard(store.load, pid)
    if not sandbox.enabled():
        raise HTTPException(400, "Start app needs per-project sandboxes (Settings → Sandbox)")
    if runner.is_running(pid):
        raise HTTPException(400, "stop the build loop first: it starts the app itself to verify it")
    o, d = dict(p.get("app_run") or {}), _app_defaults(p)
    for k in ("command", "url"):
        v = getattr(body, k)
        if v is None:
            continue
        v = v.strip()
        if v == d[k] or (k == "command" and not v):
            o.pop(k, None)
        else:
            o[k] = v
    if o != (p.get("app_run") or {}):
        p = store.update(pid, app_run=o)
    cfg = _app_config(p)
    if not cfg["command"]:
        raise HTTPException(400, "no start command: the plan has no run.start / run.smoke yet, enter one")
    try:
        sandbox.app_start(pid, cfg["command"], cfg["url"], cfg["ready"])
    except sandbox.SandboxError as e:
        raise HTTPException(409, str(e)) from e
    store.emit(pid, "info", f"App started on the sandbox desktop: {cfg['command']}")
    return {**cfg, "running": True}


@router.post("/api/projects/{pid}/app/stop")
def app_stop(pid: str):
    guard(store.load, pid)
    sandbox.app_stop(pid)
    return {"running": False}


@router.websocket("/api/projects/{pid}/sandbox/vnc")
async def sandbox_vnc(ws: WebSocket, pid: str):
    """noVNC <-> the sandbox's VNC server. Bytes are relayed unchanged in both directions."""
    try:
        store.load(pid)
        stream = await run_in_threadpool(sandbox.VncStream, pid)
    except Exception:
        await ws.close(code=1011)
        return
    await ws.accept(subprotocol="binary" if "binary" in ws.scope.get("subprotocols", []) else None)
    loop = asyncio.get_running_loop()

    async def to_browser():
        while data := await loop.run_in_executor(None, stream.read):
            await ws.send_bytes(data)

    async def to_vnc():
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            data = msg.get("bytes") or (msg.get("text") or "").encode()
            if data:
                await loop.run_in_executor(None, stream.write, data)

    tasks = [asyncio.create_task(to_browser()), asyncio.create_task(to_vnc())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        stream.close()
        for t in tasks:
            t.cancel()
        try:
            await ws.close()
        except Exception:
            pass


@router.get("/desktop/{pid}")
def desktop(pid: str):
    """Shareable link to the project's live sandbox desktop (noVNC, full screen)."""
    guard(store.load, pid)
    if not (NOVNC_DIR / "vnc.html").exists():
        raise HTTPException(404, f"noVNC is not installed ({NOVNC_DIR}); rebuild the Loopsmith image")
    return RedirectResponse(f"/novnc/vnc.html?path=api/projects/{pid}/sandbox/vnc&autoconnect=true"
                            f"&reconnect=true&resize=remote&show_dot=true")
