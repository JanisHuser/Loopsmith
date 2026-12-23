"""The demo's web UI relayed from a port inside the sandbox; a local server stands in for the app."""
import asyncio
import os
import socket
import threading
import time

import pytest
import uvicorn
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import access, webui
from app.core import store
from app.workspace import sandbox, tunnel


def project_app() -> FastAPI:
    a = FastAPI()

    @a.get("/")
    def index():
        r = HTMLResponse("<h1>recipes</h1>", headers={
            "X-Frame-Options": "DENY", "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'"})
        r.set_cookie("session", "s1")
        r.set_cookie("theme", "dark")
        return r

    @a.api_route("/echo/{x:path}", methods=["GET", "POST"])
    async def echo(request: Request):
        return {"path": request.scope["raw_path"].decode(), "query": request.url.query,
                "headers": dict(request.headers), "body": (await request.body()).decode()}

    @a.get("/old")
    def old():
        return RedirectResponse("http://localhost:8000/new?a=1")

    @a.websocket("/ws")
    async def ws(sock: WebSocket):
        await sock.accept(subprotocol="chat")
        await sock.send_text(f"{await sock.receive_text()} {sock.headers['origin']} {sock.headers.get('cookie')}")
        await sock.close()
    return a


@pytest.fixture(scope="module")
def app_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(project_app(), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.01)
    yield port
    server.should_exit = True
    t.join(5)


@pytest.fixture
def browser(monkeypatch, tmp_path, app_port):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    monkeypatch.setattr(webui, "_transport", None)
    monkeypatch.setattr(tunnel, "local_port", lambda pid, box, prof, port: app_port)
    pid = store.create_project("recipes", "")["id"]
    store.update(pid, demo={"source": "main", "url": "http://localhost:8000/"})
    with TestClient(webui.app, base_url="http://127.0.0.1:8091", cookies={
            access.COOKIE: access.session(os.environ["LOOPSMITH_KEY"])}) as c:
        yield c, pid


def test_opening_a_project_shows_its_app_inside_the_page(browser):
    c, pid = browser
    assert c.get("/").status_code == 503  # this browser picked no project yet
    r = c.get(f"/__loopsmith/open/{pid}")
    assert r.status_code == 200 and r.text == webui._INSPECT.decode() + "<h1>recipes</h1>"
    assert "x-frame-options" not in r.headers and "frame-ancestors" not in r.headers["content-security-policy"]
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert c.cookies["session"] == "s1" and c.cookies["theme"] == "dark"


def test_requests_reach_the_app_as_if_opened_locally(browser):
    c, pid = browser
    c.get(f"/__loopsmith/open/{pid}")
    d = c.post("/echo/a%2Fb?q=1%202", content="body", headers={"Origin": "http://127.0.0.1:8091",
                                                              "Referer": "http://127.0.0.1:8091/x"}).json()
    h = d["headers"]
    assert (d["path"], d["query"], d["body"]) == ("/echo/a%2Fb", "q=1%202", "body")
    assert h["host"] == "localhost:8000" and h["origin"] == "http://localhost:8000"
    assert h["referer"] == "http://localhost:8000/x"
    assert "session=s1" in h["cookie"] and "loopsmith" not in h["cookie"]  # nor the one that signs in to Loopsmith
    assert c.get("/old", follow_redirects=False).headers["location"] == "/new?a=1"


def test_without_the_access_key_no_app_is_shown(browser):
    c, pid = browser
    c.get(f"/__loopsmith/open/{pid}")
    c.cookies.delete(access.COOKIE)
    assert c.get("/").status_code == 401 and c.get("/signin").status_code == 401
    assert c.get("/__loopsmith/ping").status_code == 200


def test_websockets_reach_the_app(browser):
    c, pid = browser
    c.cookies.set(webui.COOKIE, f"{pid}/demo")
    with c.websocket_connect("/ws", subprotocols=["chat"], headers={"origin": "http://127.0.0.1:8091",
                                                                    "host": "127.0.0.1:8091"}) as ws:
        ws.send_text("hi")
        assert ws.receive_text() == "hi http://localhost:8000 None" and ws.accepted_subprotocol == "chat"


def test_until_the_app_answers_a_page_that_reloads_itself_is_shown(browser, monkeypatch):
    c, pid = browser
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        closed = s.getsockname()[1]
    monkeypatch.setattr(tunnel, "local_port", lambda *a: closed)
    r = c.get(f"/__loopsmith/open/{pid}")
    assert r.status_code == 503 and "refresh" in r.text and "port 8000" in r.text


def test_a_workers_app_is_read_only(browser):
    c, pid = browser
    store.update(pid, app_run={"url": "http://localhost:8000/"})
    assert c.get(f"/__loopsmith/open/{pid}", params={"box": "F1:dev", "to": "/echo/x?y=1"}).json()["query"] == "y=1"
    assert c.post("/echo/x").status_code == 403
    with pytest.raises(WebSocketDisconnect), c.websocket_connect("/ws"):
        pass


def test_open_goes_to_a_path_of_the_app_never_to_another_site(browser):
    c, pid = browser
    for to in ("//evil.example", "https://evil.example", "/\\evil.example"):
        r = c.get(f"/__loopsmith/open/{pid}", params={"to": to}, follow_redirects=False)
        assert r.headers["location"] == "/"
    assert c.get("/__loopsmith/open/nope").status_code == 404


def test_the_inspector_goes_first_in_the_pages_head_and_the_page_still_streams():
    async def pages(*chunks):
        async def body():
            for x in chunks:
                yield x
        return [x async for x in webui._with_inspector(body())]

    tag = webui._INSPECT
    out = asyncio.run(pages(b"<!doctype html><html lang=en><he", b"ad><title>x</title>", b"rest"))
    assert out == [b"<!doctype html><html lang=en><head>" + tag + b"<title>x</title>", b"rest"]
    assert asyncio.run(pages(b"plain")) == [tag + b"plain"]
    assert asyncio.run(pages(b"<header>x</header><body>")) == [tag + b"<header>x</header><body>"]


def test_the_demos_own_url_wins_over_the_plans(monkeypatch):
    p = {"app_run": {"url": "http://localhost:3000/"}, "demo": {"url": "http://localhost:8000/x"}}
    assert webui.app_url(p, "demo") == "http://localhost:8000/x" and webui.app_url(p, "F1") == "http://localhost:3000/"
    assert webui.app_url({**p, "demo": {"url": ""}}, "demo") == ""  # started without one: a desktop or command app
    monkeypatch.setenv("SANDBOX_WEB_PORT", "0")
    assert webui.app_url(p, "demo") == ""


def test_nothing_is_served_while_sandboxes_are_off(monkeypatch):
    monkeypatch.setattr(sandbox, "enabled", lambda: False)
    webui.start()
    assert not webui._started.is_set()
