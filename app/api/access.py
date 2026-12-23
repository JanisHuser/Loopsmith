"""Who may use Loopsmith: every request needs the access key, and none may come from another site.

  key        LOOPSMITH_KEY, else one made at the first start: kept in <data>/access.key (only its owner reads it) and
             written to the log once. Never empty, never a well-known one.
  a browser  signs in once with the key (/signin) and holds a cookie made from it until it signs out (/signout) or the
             key changes. The cookie is not the key.
  a program  sends `Authorization: Bearer <key>`: the web process to the engine, a script. No page of another site knows
             the key, so nothing else is asked of it.
  host       a browser's request must name this machine: localhost, an IP address, or a name in LOOPSMITH_HOSTS (a page
             that points its own name at this machine is refused).
  origin     a request that changes something, and a WebSocket, must come from Loopsmith's own pages.

/healthz says "up" and nothing else. Guard is one ASGI layer around the whole app, so a new route is covered without
doing anything. The port that shows a sandbox's app (webui.py) has it too, without pages of its own there: a path like
/signin is that app's. Cookies know no ports, so that relay never passes this one on to the app.
"""
import hashlib
import hmac
import html
import ipaddress
import logging
import os
import secrets
import time
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs, urlsplit

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..core import config
from .paths import STATIC

COOKIE = "loopsmith"
YEAR = 365 * 24 * 3600
FREE_TRIES, SLOWEST = 5, 60  # wrong keys before an address has to wait, and the longest wait in seconds
WEAK = {"change-me", "changeme", "loopsmith", "password", "secret"}
SHORTEST = 12
READS = ("GET", "HEAD", "OPTIONS")
log = logging.getLogger("uvicorn.error")


def key() -> str:
    """The access key; made and written down when there is none yet."""
    given = os.environ.get("LOOPSMITH_KEY", "").strip()
    if given:
        if given.lower() in WEAK or len(given) < SHORTEST:
            raise RuntimeError(f"LOOPSMITH_KEY is well known or shorter than {SHORTEST} characters: take a random one "
                               f"(openssl rand -hex 24), or leave it out and Loopsmith makes one")
        return given
    file = config.DATA_DIR / "access.key"
    try:
        fd = os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return file.read_text().strip()
    made = secrets.token_urlsafe(24)
    with os.fdopen(fd, "w") as f:
        f.write(made)
    log.warning("Loopsmith's access key (shown once, kept in %s): %s", file, made)
    return made


def session(k: str) -> str:
    """What a signed-in browser holds: of no use to find the key, and void when the key changes."""
    return hmac.new(k.encode(), b"loopsmith session", hashlib.sha256).hexdigest()


def _name(host: str) -> str:
    """The host without its port: `[::1]:8090` -> `::1`."""
    return (urlsplit(f"//{host}").hostname or "").lower()


def known_host(host: str) -> bool:
    name = _name(host)
    if name == "localhost" or name.endswith(".localhost"):
        return True
    if name in {h.strip().lower() for h in os.environ.get("LOOPSMITH_HOSTS", "").split(",") if h.strip()}:
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


class Tries:
    """Wrong keys by address: after FREE_TRIES each further one doubles the wait."""

    def __init__(self) -> None:
        self.wrong: dict[str, tuple[int, float]] = {}

    def wait(self, address: str) -> int:
        """Seconds until this address may try again."""
        n, last = self.wrong.get(address, (0, 0.0))
        if n < FREE_TRIES:
            return 0
        return max(0, round(last + min(SLOWEST, 2 ** (n - FREE_TRIES + 1)) - time.monotonic()))

    def failed(self, address: str) -> None:
        if len(self.wrong) > 1000:
            self.wrong.clear()
        self.wrong[address] = (self.wrong.get(address, (0, 0.0))[0] + 1, time.monotonic())

    def passed(self, address: str) -> None:
        self.wrong.pop(address, None)


def _page(said: str = "", status: int = 200) -> HTMLResponse:
    alert = f'<p class="bad" role="alert">{html.escape(said)}</p>' if said else ""
    return HTMLResponse((STATIC / "signin.html").read_text().replace("<!-- said -->", alert), status)


class Guard:
    def __init__(self, app: ASGIApp, pages: bool = True, open_paths: tuple[str, ...] = ("/healthz",)) -> None:
        self.app, self.pages, self.open_paths, self.tries = app, pages, open_paths, Tries()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        request = Request(scope if scope["type"] == "http" else {**scope, "type": "http", "method": "GET"}, receive)
        answer = await self.answer(request, scope["type"] == "websocket")
        if answer is None:
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            message: Message = {"type": "websocket.close", "code": 1008}
            return await send(message)
        return await answer(scope, receive, send)

    async def answer(self, request: Request, socket: bool) -> Response | None:
        """The answer when the request goes no further; None lets it through."""
        path = request.url.path
        if path in self.open_paths:
            return PlainTextResponse("up")
        k = key()
        kind, _, token = request.headers.get("authorization", "").partition(" ")
        if kind.lower() == "bearer" and hmac.compare_digest(token.strip().encode(), k.encode()):
            return None
        host = request.headers.get("host", "")
        if not known_host(host):
            return JSONResponse({"detail": f"{_name(host) or 'this host'} is no name Loopsmith was told about: add it "
                                           f"to LOOPSMITH_HOSTS and start it again"}, 421)
        if (socket or request.method not in READS) and self.foreign(request, host):
            return JSONResponse({"detail": "refused: this request comes from another site"}, 403)
        if path == "/signin" and self.pages:
            return await self.sign_in(request)
        if path == "/signout" and self.pages and request.method == "POST":
            out = RedirectResponse("/signin", 303)
            out.delete_cookie(COOKIE)
            return out
        if self.signed_in(request, k):
            return None
        if path == "/" and self.pages and not socket:
            return RedirectResponse("/signin", 303)
        return JSONResponse({"detail": "sign in with the access key first"}, 401)

    @staticmethod
    def foreign(request: Request, host: str) -> bool:
        """Whether a browser sends this for a page of another site."""
        if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            return True
        origin = request.headers.get("origin")
        return origin is not None and urlsplit(origin).netloc.lower() != host.lower()

    @staticmethod
    def signed_in(request: Request, k: str) -> bool:
        try:
            held = SimpleCookie(request.headers.get("cookie", "")).get(COOKIE)
        except CookieError:
            return False
        return held is not None and hmac.compare_digest(held.value.encode(), session(k).encode())

    async def sign_in(self, request: Request) -> Response:
        if request.method != "POST":
            return _page()
        address = request.client.host if request.client else ""
        if wait := self.tries.wait(address):
            return _page(f"Too many wrong keys from here: try again in {wait} s.", 429)
        given = parse_qs((await request.body())[:4096].decode(errors="replace")).get("key", [""])[0].strip()
        if not hmac.compare_digest(given.encode(), key().encode()):
            self.tries.failed(address)
            return _page("That is not the key.", 401)
        self.tries.passed(address)
        out = RedirectResponse("/", 303)
        out.set_cookie(COOKIE, session(key()), max_age=YEAR, httponly=True, samesite="lax",
                       secure=request.url.scheme == "https")
        return out
