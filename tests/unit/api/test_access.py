import os

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api import access
from app.core import config

KEY = os.environ["LOOPSMITH_KEY"]
HOME = "http://localhost:8090"


@pytest.fixture
def app():
    app = FastAPI()

    @app.get("/api/projects")
    def projects():
        return ["secret project"]

    @app.post("/api/projects")
    def create():
        return {"ok": True}

    @app.get("/")
    def index():
        return "the pages"

    @app.websocket("/ws")
    async def ws(ws: WebSocket):
        await ws.accept()
        await ws.send_text("hi")
    app.add_middleware(access.Guard)
    return app


@pytest.fixture
def c(app):
    return TestClient(app, base_url=HOME, follow_redirects=False)


def sign_in(c, key=KEY):
    return c.post("/signin", data={"key": key}, headers={"origin": HOME})


def test_without_the_key_nothing_is_answered_but_that_it_is_up(c):
    r = c.get("/api/projects")
    assert r.status_code == 401 and "secret" not in r.text
    assert c.get("/nope").status_code == 401  # not even which routes there are
    assert (c.get("/").status_code, c.get("/").headers["location"]) == (303, "/signin")
    assert c.get("/healthz").text == "up"


def test_a_browser_signs_in_once_and_stays_until_it_signs_out(c):
    r = sign_in(c)
    assert r.status_code == 303 and KEY not in r.headers["set-cookie"]
    assert "HttpOnly" in r.headers["set-cookie"] and "samesite=lax" in r.headers["set-cookie"].lower()
    assert c.get("/api/projects").json() == ["secret project"] and c.get("/").status_code == 200
    c.post("/signout", headers={"origin": HOME})
    assert c.get("/api/projects").status_code == 401


def test_a_program_sends_the_key(c):
    assert c.post("/api/projects", headers={"authorization": f"Bearer {KEY}"}).status_code == 200
    assert c.post("/api/projects", headers={"authorization": "Bearer wrong"}).status_code == 401


def test_wrong_keys_slow_their_address_down(c, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(access.time, "monotonic", lambda: now[0])
    assert [sign_in(c, "guess").status_code for _ in range(access.FREE_TRIES)] == [401] * access.FREE_TRIES
    assert sign_in(c).status_code == 429  # the right one has to wait too
    now[0] += 3
    assert sign_in(c, "guess").status_code == 401 and sign_in(c).status_code == 429
    now[0] += 5
    assert sign_in(c).status_code == 303 and c.get("/api/projects").status_code == 200


def test_a_page_of_another_site_changes_nothing_even_when_signed_in(c):
    sign_in(c)
    for headers in ({"origin": "https://evil.example"}, {"sec-fetch-site": "cross-site"}, {"origin": "null"}):
        assert c.post("/api/projects", headers=headers).status_code == 403
    assert c.post("/api/projects", headers={"origin": HOME, "sec-fetch-site": "same-origin"}).status_code == 200


def test_a_name_loopsmith_was_not_told_about_is_refused(c, app, monkeypatch):
    sign_in(c)
    r = c.get("/api/projects", headers={"host": "rebound.example:8090"})
    assert r.status_code == 421 and "LOOPSMITH_HOSTS" in r.json()["detail"]
    monkeypatch.setenv("LOOPSMITH_HOSTS", "office-pc, Rebound.example")
    assert c.get("/api/projects", headers={"host": "rebound.example:8090"}).status_code == 200
    for host in ("127.0.0.1:8090", "192.168.1.20:8090", "[::1]:8090", "localhost"):
        assert access.known_host(host)


def test_a_websocket_needs_the_cookie_and_loopsmiths_own_page(c):
    for signed in (False, True):
        if signed:
            sign_in(c)
        with pytest.raises(WebSocketDisconnect), c.websocket_connect("/ws", headers={"origin": "https://evil.example"}):
            pass
    own = {"origin": HOME, "host": "localhost:8090", "cookie": f"{access.COOKIE}={access.session(KEY)}"}
    with c.websocket_connect("/ws", headers=own) as ws:
        assert ws.receive_text() == "hi"


def test_the_first_start_makes_a_key_that_stays(monkeypatch, tmp_path, caplog):
    monkeypatch.delenv("LOOPSMITH_KEY")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    made = access.key()
    assert len(made) > 30 and access.key() == made and caplog.text.count(made) == 1
    assert (tmp_path / "access.key").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("weak", ["change-me", "short", "loopsmith"])
def test_a_well_known_key_does_not_start(monkeypatch, weak):
    monkeypatch.setenv("LOOPSMITH_KEY", weak)
    with pytest.raises(RuntimeError, match="openssl rand"):
        access.key()
