"""The contract between the UI (app/static/) and the API: what every GET route answers, as a shape (keys and types,
not values), on a fixed project (contract/calc-b87f0e: a finished mock run of the calculator, with a note, a mockup
and an uploaded file added).

The backend may be redesigned behind the API (docs/build-loop-redesign.md); the UI stays. So a route may add keys,
never drop one or change its type. shapes.json holds the recorded shapes; after a deliberate change (the UI reads a
new key, or no longer reads one) record them again:

    CONTRACT_RECORD=1 .venv/bin/python -m pytest -q tests/unit/api/test_contract.py
"""
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core import livecalls, store, usage
from tests.unit import gitrepo, signed

HERE = Path(__file__).parent / "contract"
PID = "calc-b87f0e"
SESSION = "20261218-183123-8313"  # the Implementation chat
SHAPES = HERE / "shapes.json"

# Every GET route of the app: the URL the contract calls (refs filled in by `urls`), or why it is not in the contract.
ROUTES: dict[str, str] = {
    "/": "/",
    "/api/chat-agents": "/api/chat-agents",
    "/api/debug/calls/{cid}": "/api/debug/calls/{call}",
    "/api/debug/cost": "/api/debug/cost",
    "/api/debug/live": "/api/debug/live",
    "/api/debug/resources": "/api/debug/resources",
    "/api/guidance/presets": "/api/guidance/presets",
    "/api/health": "/api/health",
    "/api/models/roles": "/api/models/roles",
    "/api/models/servers": "/api/models/servers",
    "/api/ollama": "/api/ollama",
    "/api/projects": "/api/projects",
    "/api/projects/{pid}": f"/api/projects/{PID}",
    "/api/projects/{pid}/app": f"/api/projects/{PID}/app",
    "/api/projects/{pid}/chat-files": f"/api/projects/{PID}/chat-files",
    "/api/projects/{pid}/chat-files/{name}": f"/api/projects/{PID}/chat-files/spec.txt",
    "/api/projects/{pid}/events": f"/api/projects/{PID}/events?offset=0",
    "/api/projects/{pid}/exploitation": f"/api/projects/{PID}/exploitation",
    "/api/projects/{pid}/file": f"/api/projects/{PID}/file?path=calc.py",
    "/api/projects/{pid}/git": f"/api/projects/{PID}/git",
    "/api/projects/{pid}/git/branches": f"/api/projects/{PID}/git/branches",
    "/api/projects/{pid}/git/commit/{ref}": f"/api/projects/{PID}/git/commit/{{head}}",
    "/api/projects/{pid}/git/log": f"/api/projects/{PID}/git/log?ref=development",
    "/api/projects/{pid}/guidance": f"/api/projects/{PID}/guidance",
    "/api/projects/{pid}/knowledge": f"/api/projects/{PID}/knowledge",
    "/api/projects/{pid}/knowledge/{name}": f"/api/projects/{PID}/knowledge/architecture.md",
    "/api/projects/{pid}/mockups": f"/api/projects/{PID}/mockups",
    "/api/projects/{pid}/mockups/{name}": f"/api/projects/{PID}/mockups/home",
    "/api/projects/{pid}/mockups/{name}/versions": f"/api/projects/{PID}/mockups/home/versions",
    "/api/projects/{pid}/mockups/{name}/versions/{ref}": f"/api/projects/{PID}/mockups/home/versions/{{mockup}}",
    "/api/projects/{pid}/quality": f"/api/projects/{PID}/quality",
    "/api/projects/{pid}/requirement-files": f"/api/projects/{PID}/requirement-files",
    "/api/projects/{pid}/sandbox": f"/api/projects/{PID}/sandbox",
    "/api/projects/{pid}/sandbox/screenshot": f"/api/projects/{PID}/sandbox/screenshot",
    "/api/projects/{pid}/sandboxes": f"/api/projects/{PID}/sandboxes",
    "/api/projects/{pid}/sandboxes/console": f"/api/projects/{PID}/sandboxes/console",
    "/api/projects/{pid}/screenshots/{name}": f"/api/projects/{PID}/screenshots/shot-1.png",
    "/api/projects/{pid}/sessions": f"/api/projects/{PID}/sessions",
    "/api/projects/{pid}/sessions/{sid}": f"/api/projects/{PID}/sessions/{SESSION}",
    "/api/projects/{pid}/tree": f"/api/projects/{PID}/tree",
    "/api/projects/{pid}/metrics": f"/api/projects/{PID}/metrics",
    "/api/projects/{pid}/usage": f"/api/projects/{PID}/usage",
    "/api/projects/{pid}/workspaces": f"/api/projects/{PID}/workspaces",
    "/api/queue": "/api/queue",
    "/api/settings": "/api/settings",
    "/api/settings/sections": "/api/settings/sections",
    "/api/setup": "/api/setup",
    "/desktop/{pid}": f"/desktop/{PID}",
}
NOT_IN_CONTRACT = {
    "/api/modelhost/{path:path}": "a proxy to the model host: its answers are the host's, not the API's",
    "/download/model-host/{name}": "a file download for the GPU PC, not read by the UI",
    "/docs": "FastAPI's own", "/docs/oauth2-redirect": "FastAPI's own", "/redoc": "FastAPI's own",
    "/openapi.json": "FastAPI's own",
    "/engine/drain": "the engine's own, for whoever restarts it (app/core/drain.py)",
    "/engine/live": "the engine's own, for the web process (app/web/)",
}


# --------------------------------------------------------------------------- shapes
def shape(v: Any) -> dict:
    """The shape of a JSON value: {"types": [...]} plus "keys" for objects and "items" for lists."""
    if isinstance(v, dict):
        return {"types": ["object"], "keys": {k: shape(x) for k, x in v.items()}}
    if isinstance(v, list):
        out: dict = {"types": ["list"]}
        for x in v:
            out["items"] = merge(out["items"], shape(x)) if "items" in out else shape(x)
        return out
    kind = "null" if v is None else "bool" if isinstance(v, bool) else "number" if isinstance(v, int | float) \
        else "string"
    return {"types": [kind]}


def merge(a: dict, b: dict) -> dict:
    """One shape that both values fit: list elements of different kinds, an object with optional keys."""
    out: dict = {"types": sorted(set(a["types"]) | set(b["types"]))}
    if "keys" in a or "keys" in b:
        ka, kb = a.get("keys", {}), b.get("keys", {})
        out["keys"] = {k: merge(ka[k], kb[k]) if k in ka and k in kb else ka.get(k) or kb[k] for k in {*ka, *kb}}
    if "items" in a or "items" in b:
        out["items"] = merge(a["items"], b["items"]) if "items" in a and "items" in b else a.get("items") or b["items"]
    return out


def missing(old: dict, new: dict, where: str = "$") -> list[str]:
    """What the recorded shape `old` has that `new` lacks: a type, a key, list items."""
    out = [f"{where}: {t} is gone (now {'|'.join(new['types'])})" for t in old["types"] if t not in new["types"]]
    for k, sub in (old.get("keys") or {}).items():
        if k not in (new.get("keys") or {}):
            out.append(f"{where}.{k}: the key is gone")
        else:
            out += missing(sub, new["keys"][k], f"{where}.{k}")
    if "items" in old and "items" not in new:
        out.append(f"{where}[]: the list is empty")
    elif "items" in old:
        out += missing(old["items"], new["items"], f"{where}[]")
    return out


# --------------------------------------------------------------------------- the served project
@pytest.fixture(params=["engine", "web"])
def client(request, tmp_path, monkeypatch):
    """The engine alone (app/main.py, all of Loopsmith in one process), and the web process in front of it
    (app/web/main.py): both must answer the UI the same."""
    projects = tmp_path / "projects"
    shutil.copytree(HERE / PID, projects / PID)
    for module in (store, usage):
        monkeypatch.setattr(module, "PROJECTS_DIR", projects, raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:9/v1")  # nothing listens there: no model server
    monkeypatch.setenv("LLM_MODEL", "mock")
    ws = projects / PID / "workspace"
    gitrepo.init(ws, "development")
    mockup = ws / "docs/mockups/home.html"
    final = mockup.read_text()
    mockup.write_text(final.replace("<button>Add</button>", ""))
    refs = {"mockup": gitrepo.commit(ws, {}, "first version of the mockup")}
    mockup.write_text(final)
    refs["head"] = gitrepo.commit(ws, {}, "TKT-1: the add button")
    cid = livecalls.begin({"pid": PID, "role": "builder:TKT-1"}, "mock", [{"role": "user", "content": "add"}])
    livecalls.end(cid, content="done", prompt=12, completion=3)
    refs["call"] = str(cid)
    from app.main import app  # its startup (recover, web UI relay, idle sandboxes) does not run without `with`
    if request.param == "web":
        import httpx
        from app.web import engine, main
        monkeypatch.setattr(main, "engine", engine.Engine("http://engine", httpx.ASGITransport(app=app)))
        app = main.app
    return signed.client(app), refs


def answer(c: TestClient, url: str) -> dict:
    r = c.get(url, follow_redirects=False)
    kind = r.headers.get("content-type", "").split(";")[0]
    out: dict = {"status": r.status_code, "type": kind}
    if kind == "application/json":
        out["shape"] = shape(r.json())
    return out


def test_every_get_route_is_in_the_contract_or_says_why_not():
    from app.main import app
    paths = {r.path for r in app.routes if "GET" in (getattr(r, "methods", None) or ())}
    assert paths - ROUTES.keys() - NOT_IN_CONTRACT.keys() == set(), "add the new route to ROUTES, then record"
    assert set(ROUTES) | set(NOT_IN_CONTRACT) <= paths, "a route in the contract is gone"


def test_every_route_answers_what_the_ui_reads(client):
    c, refs = client
    now = {path: answer(c, url.format(**refs)) for path, url in ROUTES.items()}
    if os.environ.get("CONTRACT_RECORD") and c.app.title == "Loopsmith":
        SHAPES.write_text(json.dumps(now, indent=1, sort_keys=True) + "\n")
        pytest.skip("recorded the contract")
    if os.environ.get("CONTRACT_RECORD"):
        pytest.skip("recording: the web process is checked against it in a normal run")
    recorded = json.loads(SHAPES.read_text())
    problems = []
    for path, was in recorded.items():
        got = now[path]
        if (got["status"], got["type"]) != (was["status"], was["type"]):
            problems.append(f"{path}: {was['status']} {was['type']} became {got['status']} {got['type']}")
        elif "shape" in was:
            problems += [f"{path} {p}" for p in missing(was["shape"], got["shape"])]
    assert problems == []


def test_the_contract_shapes():
    assert shape({"a": [1, "x", None], "b": {}}) == {"types": ["object"], "keys": {
        "a": {"types": ["list"], "items": {"types": ["null", "number", "string"]}},
        "b": {"types": ["object"], "keys": {}}}}
    tickets = shape([{"id": "TKT-1", "story": "US-1"}, {"id": "TKT-2", "parent": "TKT-1"}])
    assert set(tickets["items"]["keys"]) == {"id", "story", "parent"}  # optional keys are part of the shape
    old = shape({"status": "done", "lanes": {"F1": {"step": "qa"}}, "tickets": [{"id": "TKT-1"}]})
    assert missing(old, shape({"status": "done", "lanes": {"F1": {"step": "qa"}}, "tickets": [{"id": "TKT-1"}],
                               "new": 1})) == []  # a new key is fine
    assert missing(old, shape({"status": None, "lanes": {"F1": {}}, "tickets": []})) == [
        "$.status: string is gone (now null)", "$.lanes.F1.step: the key is gone", "$.tickets[]: the list is empty"]
