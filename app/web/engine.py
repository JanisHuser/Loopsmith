"""The web process's line to the engine (docs/build-loop-redesign.md §4): forward a request, relay a WebSocket,
mirror the work queue.

LOOPSMITH_ENGINE says where the engine listens (default http://127.0.0.1:8091). When it does not answer, a forwarded
request gets 503 with what to start, and the mirrored queue is empty: the UI still shows the projects as the files
have them.
"""
import asyncio
import contextvars
import os
import time

import httpx
import websockets
from fastapi import Request, WebSocket
from fastapi.responses import JSONResponse, Response

from ..api import access
from ..api.webui import pump
from ..loop import workqueue

URL = os.environ.get("LOOPSMITH_ENGINE", "http://127.0.0.1:8091").rstrip("/")
LIVE_TTL = 0.5  # seconds a mirrored queue is good for: the UI polls about once a second
TIMEOUT = httpx.Timeout(600, connect=3)  # some commands run long (a sandbox build, a push)
HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "upgrade", "accept-encoding",
       "authorization", "cookie", "origin", "sec-fetch-site"}  # who asks was checked here already
PASSED_BACK = ("content-type", "content-disposition", "location", "etag", "last-modified")


class Engine:
    def __init__(self, url: str = URL, transport: httpx.AsyncBaseTransport | None = None):
        self.url = url
        self.client = httpx.AsyncClient(base_url=url, transport=transport, timeout=TIMEOUT)
        self.checked = 0.0
        self.up: bool | None = None  # None: not asked yet

    def down(self) -> JSONResponse:
        return JSONResponse({"detail": f"the engine is not running at {self.url}: start it with "
                                       f"`uvicorn app.main:app --host 127.0.0.1 --port 8091`"}, 503)

    @staticmethod
    def key() -> dict[str, str]:
        """This process checked who asks (api/access.py); to the engine it signs in with the key both hold."""
        return {"authorization": f"Bearer {access.key()}"}

    async def forward(self, request: Request) -> Response:
        """The request as it came, to the engine; its answer as it came back."""
        url = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        headers = {k: v for k, v in request.headers.items() if k not in HOP} | self.key()
        call = self.client.request(request.method, url, headers=headers, content=await request.body())
        try:  # in a context of its own: the engine is the writer, whatever this process forbids itself
            r = await asyncio.create_task(call, context=contextvars.Context())
        except httpx.TransportError:
            self.up = False
            return self.down()
        self.up = True
        return Response(r.content, r.status_code, {k: r.headers[k] for k in PASSED_BACK if k in r.headers})

    async def refresh(self) -> None:
        """The engine's work queue, mirrored here (workqueue.mirror) at most every LIVE_TTL seconds."""
        if time.monotonic() - self.checked < LIVE_TTL:
            return
        self.checked = time.monotonic()
        try:
            r = await self.client.get("/engine/live", timeout=3, headers=self.key())
            r.raise_for_status()
            items = r.json()["items"]
            self.up = True
        except (httpx.HTTPError, ValueError, KeyError):
            items, self.up = [], False
        workqueue.mirror(items)

    def ws_url(self, ws: WebSocket) -> str:
        base = self.url.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        query = ws.scope["query_string"].decode("latin-1")
        return base + ws.scope["path"] + (f"?{query}" if query else "")

    async def relay(self, ws: WebSocket) -> None:
        """A WebSocket (the sandbox desktop's VNC) to the same route of the engine."""
        protocols = [websockets.Subprotocol(s) for s in ws.scope.get("subprotocols", [])] or None
        try:
            upstream = await websockets.connect(self.ws_url(ws), subprotocols=protocols, max_size=None, proxy=None,
                                                additional_headers=self.key())
        except (OSError, TimeoutError, websockets.WebSocketException):
            await ws.close(code=1011)
            return
        await ws.accept(subprotocol=upstream.subprotocol)
        await pump(ws, upstream)
