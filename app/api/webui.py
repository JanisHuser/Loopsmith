"""The web UI of the app in a sandbox, served on a port of its own (SANDBOX_WEB_PORT): the Browser view.

The app runs inside the sandbox; its requests and WebSockets are relayed there through app/workspace/tunnel.py. It
gets its own port because it is code an agent wrote: on another origin it cannot read Loopsmith's API, and its
absolute paths (/static/…, /api/…) keep working. /__loopsmith/ping answers whether the browser reaches the port.
/__loopsmith/open/<project>?box=… picks the sandbox this browser sees
(a cookie, so one at a time per browser) and goes to the app. Until the app answers, a page that reloads itself is
shown.

The user's demo can be used like any web page. The other sandboxes belong to the agents working in them: there the
relay only reads (GET and HEAD, no WebSockets). The app's HTML pages get app/static/inspect.js, which reports their
address and console to the Sandboxes page.
"""
import asyncio
import re
import threading
from collections.abc import AsyncIterator
from html import escape
from typing import NamedTuple
from urllib.parse import urlsplit

import httpx
import uvicorn
import websockets
from fastapi import FastAPI, Query, Request, WebSocket
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.background import BackgroundTask
from starlette.responses import FileResponse, StreamingResponse

from ..core import config, store
from ..workspace import demo, sandbox, tunnel
from . import access
from .paths import STATIC
from .sandbox import _box, app_config

COOKIE = "loopsmith_sandbox"
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding",
       "upgrade"}
# Set by websockets itself for the connection to the app.
WS_OWN = {"host", "origin", "cookie", "sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions",
          "sec-websocket-protocol"}
TIMEOUT = {"connect": 10.0, "read": None, "write": 60.0, "pool": 60.0}  # no read limit: event streams stay open

app = FastAPI(title="Loopsmith demo", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(access.Guard, pages=False, open_paths=("/__loopsmith/ping",))
_transport: httpx.AsyncHTTPTransport | None = None
_started = threading.Event()
_INSPECT = b'<script src="/__loopsmith/inspect.js"></script>'
_HEAD = re.compile(rb"<head(?:\s[^>]*)?>|<html(?:\s[^>]*)?>|<!doctype[^>]*>", re.I)


class Target(NamedTuple):
    """The app this browser looks at: the sandbox and the app's port in it."""
    pid: str
    box: str
    prof: str
    port: int
    path: str

    @property
    def read_only(self) -> bool:
        return self.box != sandbox.DEMO

    def local_port(self) -> int:
        return tunnel.local_port(self.pid, self.box, self.prof, self.port)


def app_url(p: dict, box: str) -> str:
    """The app's URL inside sandbox `box` ('' when it has no web UI): the one the demo was started with, else the
    plan's."""
    url = (p.get("demo") or {}).get("url") if box == sandbox.DEMO else None
    url = app_config(p)["url"] if url is None else url
    return url if config.SANDBOX_WEB_PORT and demo.web_target(url) else ""


def start() -> None:
    """Serve the web UIs in a thread of its own (once), when sandboxes are on."""
    port = int(config.SANDBOX_WEB_PORT or 0)
    if not port or not sandbox.enabled() or _started.is_set():
        return
    _started.set()
    host = "0.0.0.0" if sandbox.DATA_VOLUME else "127.0.0.1"  # in Docker the published port needs all interfaces
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning", access_log=False))
    threading.Thread(target=server.run, name="sandbox-web", daemon=True).start()


def _find(pid: str, box: str) -> Target | None:
    """The app in that sandbox of the project (box as the page names it: 'demo:dev', 'F1:dev')."""
    try:
        b, prof = _box(box)
        found = demo.web_target(app_url(store.load(pid), b))
    except Exception:  # no such project or sandbox
        return None
    return Target(pid, b, prof, *found) if found else None


def _target(conn: Request | WebSocket) -> Target | None:
    """What this browser picked."""
    pid, _, box = conn.cookies.get(COOKIE, "").partition("/")
    return _find(pid, box) if pid else None


def _cookies(value: str) -> str:
    """The app's cookies, without ours: with the one of a signed-in browser the app could act as the user."""
    ours = (f"{COOKIE}=", f"{access.COOKIE}=")
    return "; ".join(c for c in (x.strip() for x in value.split(";")) if c and not c.startswith(ours))


def _local(url: str, host: str, port: int) -> str:
    """A URL on this port as the app knows it (Origin, Referer): frameworks compare it with the Host header."""
    u = urlsplit(url)
    return u._replace(scheme="http", netloc=f"localhost:{port}").geturl() if u.netloc == host else url


def _request_headers(request: Request, port: int) -> list[tuple[str, str]]:
    host, out = request.headers.get("host", ""), [("host", f"localhost:{port}")]
    for k, v in request.headers.items():
        if k in HOP or k == "host":
            continue
        if k == "cookie":
            v = _cookies(v)
        elif k in ("origin", "referer"):
            v = _local(v, host, port)
        elif k == "accept-encoding" and "text/html" in request.headers.get("accept", ""):
            v = "identity"  # _with_inspector reads the page
        if v:
            out.append((k, v))
    return out


def _location(value: str, port: int) -> str:
    """A redirect to the app's own address stays on this port."""
    u = urlsplit(value)
    if u.hostname in ("localhost", "127.0.0.1") and (u.port or 80) == port:
        return u._replace(scheme="", netloc="").geturl() or "/"
    return value


def _response_headers(resp: httpx.Response, port: int, changed: bool) -> list[tuple[bytes, bytes]]:
    """The app's headers, without those that forbid showing it inside the Sandboxes page. changed: the body gets
    longer (_with_inspector)."""
    out = []
    for raw_k, raw_v in resp.headers.raw:
        k, v = raw_k.decode("latin-1").lower(), raw_v.decode("latin-1")
        if k in HOP or k in ("x-frame-options", "cache-control") or (changed and k == "content-length"):
            continue
        if k == "content-security-policy":
            v = ";".join(d for d in v.split(";") if not d.strip().lower().startswith("frame-ancestors"))
        elif k == "location":
            v = _location(v, port)
        if v:
            out.append((k.encode("latin-1"), v.encode("latin-1")))
    return [*out, (b"cache-control", b"no-cache")]  # the next project's app has the same addresses


def _is_page(request: Request, resp: httpx.Response) -> bool:
    return (request.method == "GET" and resp.headers.get("content-type", "").startswith("text/html")
            and resp.headers.get("content-encoding", "identity") == "identity" and resp.status_code not in (204, 304))


async def _with_inspector(body: AsyncIterator[bytes]) -> AsyncIterator[bytes]:
    """The page with inspect.js before its own scripts; only its start is held back, so a streamed page streams."""
    start = b""
    async for chunk in body:
        start += chunk
        if re.search(rb"<(?:body|script|meta|title|link|div)[\s>]", start, re.I) or len(start) > 4096:
            break
    found = list(_HEAD.finditer(start))
    at = found[-1].end() if found else 0
    yield start[:at] + _INSPECT + start[at:]
    async for chunk in body:
        yield chunk


def _waiting(title: str, text: str, status: int = 503) -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><meta charset=utf-8><meta http-equiv=refresh content=1><title>{escape(title)}</title>"
        "<body style='margin:0;display:grid;place-content:center;height:100vh;text-align:center;background:#1b1f24;"
        f"color:#c9d1d9;font:14px system-ui'><b>{escape(title)}</b><p>{escape(text)}</p>", status,
        {"Cache-Control": "no-store"})


@app.get("/__loopsmith/inspect.js")
def inspector():
    return FileResponse(STATIC / "inspect.js", headers={"Cache-Control": "no-cache"})


@app.get("/__loopsmith/open/{pid}")
def open_app(pid: str, box: str = Query("demo", pattern=r"^[A-Za-z0-9:]*$"), to: str = ""):
    """Look at the app in sandbox `box` from now on, at the path `to` (default: its start page)."""
    target = _find(pid, box)
    if target is None:
        return _waiting("No web UI", "The app in this sandbox has none.", 404)
    path = to or target.path
    if not re.match(r"/(?![/\\])", path):  # only a path: never another site
        path = "/"
    resp = RedirectResponse(path, 303, {"Cache-Control": "no-store"})
    resp.set_cookie(COOKIE, f"{pid}/{box}", httponly=True, samesite="lax")
    return resp


async def _send(request: Request, target: Target) -> httpx.Response:
    global _transport
    if _transport is None:  # made here: it belongs to this server's event loop
        _transport = httpx.AsyncHTTPTransport(limits=httpx.Limits(max_connections=64, keepalive_expiry=30))
    url = httpx.URL(f"http://127.0.0.1:{target.local_port()}",
                    raw_path=request.scope["raw_path"] + (b"?" + q if (q := request.scope["query_string"]) else b""))
    body = "content-length" in request.headers or "transfer-encoding" in request.headers

    def build() -> httpx.Request:
        return httpx.Request(request.method, url, headers=_request_headers(request, target.port),
                             content=request.stream() if body else None, extensions={"timeout": TIMEOUT})
    try:
        return await _transport.handle_async_request(build())
    except (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError):
        if body or request.method not in ("GET", "HEAD"):
            raise
        return await _transport.handle_async_request(build())  # a kept connection the app had just closed


@app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
async def relay(request: Request, path: str):
    target = _target(request)
    if target is None:
        return _waiting("No web UI", "Open a sandbox on Loopsmith's Sandboxes page to see its app here.")
    if target.read_only and request.method not in ("GET", "HEAD"):
        return Response(f"You are watching {target.box or 'main'}: read-only. Copy it into your demo to use it.", 403)
    try:
        resp = await _send(request, target)
    except httpx.TransportError:
        return _waiting("Waiting for the app", f"Nothing answers on port {target.port} in this sandbox right now. "
                                               "The Console view shows what runs in it.")
    page = _is_page(request, resp)
    body = _with_inspector(resp.aiter_raw()) if page else resp.aiter_raw()
    out = StreamingResponse(body, resp.status_code, background=BackgroundTask(resp.aclose))
    out.raw_headers = _response_headers(resp, target.port, page)
    return out


@app.websocket("/{path:path}")
async def relay_ws(ws: WebSocket, path: str):
    target = _target(ws)
    if target is None or target.read_only:
        await ws.close(code=1011)
        return
    port = target.port
    query = ws.scope["query_string"].decode("latin-1")
    uri = f"ws://localhost:{port}{ws.scope['raw_path'].decode('latin-1')}" + (f"?{query}" if query else "")
    headers = [(k, v) for k, v in ws.headers.items() if k not in HOP | WS_OWN]
    if cookies := _cookies(ws.headers.get("cookie", "")):
        headers.append(("cookie", cookies))
    origin = ws.headers.get("origin")
    try:
        upstream = await websockets.connect(
            uri, host="127.0.0.1", port=target.local_port(), additional_headers=headers,
            origin=websockets.Origin(_local(origin, ws.headers.get("host", ""), port)) if origin else None,
            subprotocols=[websockets.Subprotocol(s) for s in ws.scope.get("subprotocols", [])] or None,
            user_agent_header=None, max_size=None, proxy=None)
    except (OSError, TimeoutError, websockets.WebSocketException):
        await ws.close(code=1011)
        return
    await ws.accept(subprotocol=upstream.subprotocol)
    await pump(ws, upstream)


async def pump(ws: WebSocket, upstream: websockets.ClientConnection) -> None:
    """Relay messages both ways until either side closes (the web process relays the desktop with it too)."""
    async def to_browser():
        async for msg in upstream:
            await (ws.send_text(msg) if isinstance(msg, str) else ws.send_bytes(msg))

    async def to_app():
        while (msg := await ws.receive())["type"] != "websocket.disconnect":
            data = msg.get("text")
            await upstream.send(data if data is not None else msg.get("bytes") or b"")

    tasks = [asyncio.create_task(to_browser()), asyncio.create_task(to_app())]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await upstream.close()
    try:
        await ws.close()
    except RuntimeError:  # the browser closed it
        pass
