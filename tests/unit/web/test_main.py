import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import main as engine_app
from app.core import store
from app.loop import workqueue
from app.web import engine, main

from .. import signed


@pytest.fixture
def projects(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    (tmp_path / "projects").mkdir()
    monkeypatch.setattr(workqueue, "_items", [])


def web(monkeypatch, transport) -> TestClient:
    monkeypatch.setattr(main, "engine", engine.Engine("http://engine", transport))
    return signed.client(main.app)


def routes(app) -> dict[tuple[str, str], object]:
    return {(m, r.path): r.endpoint for r in app.routes if isinstance(r, APIRoute) for m in r.methods}


def test_reads_run_here_and_everything_else_goes_to_the_engine():
    here, there = routes(main.app), routes(engine_app.app)
    assert main.READS.issubset({p for m, p in there if m == "GET"})  # no read the engine does not have
    for (method, path), endpoint in there.items():
        if path.startswith("/engine/"):
            assert (method, path) not in here  # the engine's own
        elif method == "GET" and path in main.READS:
            assert here[(method, path)] is endpoint  # the same handler, declared once
        else:
            assert here[(method, path)] is main.forward, (method, path)
    assert here[("POST", "/api/projects")] is main.forward and here[("GET", "/api/queue")] is main.forward


def test_a_command_is_carried_out_by_the_engine(projects, monkeypatch):
    c = web(monkeypatch, httpx.ASGITransport(app=engine_app.app))
    made = c.post("/api/projects", json={"name": "calc"})  # forwarded: the engine writes it
    assert made.status_code == 200
    pid = made.json()["id"]
    assert c.get(f"/api/projects/{pid}").json()["name"] == "calc"  # read here, from the files
    assert c.get("/api/projects/nope").status_code == 404


def test_a_read_writes_nothing(projects, monkeypatch):
    def writes():
        store.emit("calc", "info", "a read that writes")
    main.app.router.add_api_route("/api/test-write", writes)
    try:
        c = signed.client(main.app, raise_server_exceptions=True)
        with pytest.raises(RuntimeError, match="only reads"):
            c.get("/api/test-write")
    finally:
        main.app.router.routes.pop()


def test_with_the_engine_down_reads_go_on_and_commands_say_what_to_start(projects, monkeypatch):
    def refuse(request):
        raise httpx.ConnectError("refused")
    p = store.create_project("calc", "")
    workqueue.mirror([{"id": "Q-1", "pid": p["id"], "kind": "task", "label": "loop", "state": "running",
                       "queued": 1.0}])  # what the engine said before it went away
    c = web(monkeypatch, httpx.MockTransport(refuse))
    assert c.get(f"/api/projects/{p['id']}").json()["running"] is False  # nothing is known to run
    r = c.post(f"/api/projects/{p['id']}/stop")
    assert r.status_code == 503 and "uvicorn app.main:app" in r.json()["detail"] and main.engine.up is False


def test_a_read_sees_the_engines_queue(projects, monkeypatch):
    p = store.create_project("calc", "")
    rows = [{"id": "Q-3", "pid": p["id"], "kind": "task", "label": "the loop", "session": None, "state": "queued",
             "lane": "", "writes": True, "queued": 1.0, "started": None}]
    asked = []

    def engine_side(request):
        asked.append(request.url.path)
        return httpx.Response(200, json={"items": rows, "workers": 2})
    c = web(monkeypatch, httpx.MockTransport(engine_side))
    got = c.get(f"/api/projects/{p['id']}").json()
    assert got["running"] is True and got["queued"] == "next in the queue"
    c.get(f"/api/projects/{p['id']}")
    assert asked == ["/engine/live"]  # mirrored at most every LIVE_TTL seconds


def test_the_desktop_websocket_goes_to_the_same_route_of_the_engine():
    ws = type("WS", (), {"scope": {"path": "/api/projects/calc/sandbox/vnc", "query_string": b"box=F1"}})()
    assert engine.Engine("http://127.0.0.1:8091").ws_url(ws) == "ws://127.0.0.1:8091/api/projects/calc/sandbox/vnc?box=F1"
    assert engine.Engine("https://e:1").ws_url(ws).startswith("wss://e:1/")
    assert any(getattr(r, "endpoint", None) is main.relay for r in main.app.routes)
