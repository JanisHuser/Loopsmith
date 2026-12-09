import pytest

from app.agents import builder
from app.core import store

RUN = {"start": "uvicorn app.main:app --port 8000", "ready": "curl -sf http://localhost:8000/health",
       "smoke": "curl -sf http://localhost:8000/api/projects"}


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("api", "an api")
    p["plan"] = {"stack": "py", "contract": "c", "run": dict(RUN)}
    store.save(p)
    return p["id"]


def hook(pid):
    return builder.run_commands_hook(pid, "builder:TKT-2", lambda: "run: PASS")


def test_a_worker_corrects_a_wrong_ready_probe(project):
    out = hook(project)("the app has no /health", ready="curl -s -o /dev/null http://localhost:8000/")
    assert out.startswith("run commands changed (ready: `curl -sf http://localhost:8000/health` -> `curl -s")
    assert out.endswith("run: PASS")
    run = store.load(project)["plan"]["run"]
    assert run == {**RUN, "ready": "curl -s -o /dev/null http://localhost:8000/"}
    assert "builder:TKT-2 changed the run commands" in store.read_events(project, 0)[0][-1]["text"]


@pytest.mark.parametrize("args, error", [
    ({"smoke": ""}, "cannot be removed"),
    ({"ready": "true"}, "checks nothing"),
    ({"smoke": "echo ok"}, "checks nothing"),
    ({"start": "exit 0"}, "checks nothing"),
    ({}, "give the command"),
])
def test_the_run_gate_cannot_be_switched_off(project, args, error):
    assert error in hook(project)("because", **args)
    assert store.load(project)["plan"]["run"] == RUN


def test_a_reason_is_required(project):
    assert hook(project)(" ", ready="curl -sf http://localhost:8000/").startswith("error: say why")


def test_the_builder_has_the_tool(project):
    tb, _ = builder.toolbox(project)
    assert "set_run_commands" in tb.names and tb.names[-1] == "finish"
