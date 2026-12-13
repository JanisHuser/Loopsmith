import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import sandbox as sandbox_api
from app.api import sandboxes as api
from app.core import store
from app.workspace import branches, clones, leases, sandbox

from ..gitrepo import git


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    leases._boxes.clear()
    app = FastAPI()
    app.include_router(api.router)
    app.include_router(sandbox_api.router)
    pid = store.create_project("calc", "a calculator")["id"]
    main = store.main_workspace(pid)
    branches.ensure_dev(main)
    (main / "calc.py").write_text("print(1)\n")
    git(main, "add", "-A")
    git(main, "commit", "-qm", "calculator")
    yield TestClient(app), pid
    leases._boxes.clear()


def test_the_page_lists_your_demo_the_main_workspace_and_the_features_with_a_sandbox(client):
    c, pid = client
    features = [{"id": "F1", "goal": "Add", "status": "active"}, {"id": "F2", "goal": "Later", "status": "planned"}]
    store.mutate(pid, lambda p: p.update(plan={"contract": "", "features": features}))
    clones.ensure(pid, "F1", "loopsmith-ai/feature-1/add")
    with leases.acting_as(pid, "builder"), leases.use(sandbox.name(pid, "F1"), pid, "F1", "dev", "pytest -q"):
        d = c.get(f"/api/projects/{pid}/sandboxes").json()
    keys = [b["key"] for b in d["boxes"]]
    assert keys == ["demo:dev", "main:dev", "F1:dev"]  # F2 has no clone or sandbox yet
    f1 = d["boxes"][2]
    assert f1["holders"][0]["label"] == "builder" and f1["doing"] == "builder: pytest -q" and f1["copyable"]
    clones.close(pid, "F1")  # the feature ended: its sandbox is gone from the page
    assert [b["key"] for b in c.get(f"/api/projects/{pid}/sandboxes").json()["boxes"]] == ["demo:dev", "main:dev"]
    assert d["enabled"] is False and d["in_use"] == 1 and not d["demo_ready"]


def test_copy_into_my_demo_puts_a_features_work_in_progress_into_the_demo(client):
    c, pid = client
    clone = clones.ensure(pid, "F1", "loopsmith-ai/feature-1/add")
    (clone / "calc.py").write_text("print(2)\n")
    git(clone, "commit", "-qam", "wip")
    d = c.post(f"/api/projects/{pid}/sandboxes/demo/copy", json={"source": "F1"}).json()
    assert d["demo"]["source"] == "F1" and d["demo"]["subject"] == "wip" and d["demo_ready"]
    assert c.post(f"/api/projects/{pid}/sandboxes/demo/copy", json={"source": "F7"}).status_code == 400


def test_the_demo_app_needs_sandboxes_and_stopping_a_worker_needs_one_running(client):
    c, pid = client
    assert c.post(f"/api/projects/{pid}/sandboxes/demo/app/start", json={}).status_code == 400
    assert c.post(f"/api/projects/{pid}/sandboxes/lanes/F1/stop").status_code == 400


def test_desktops_are_addressed_per_sandbox_and_unknown_ones_are_refused(client):
    c, pid = client
    assert sandbox_api._box("F1:prod") == ("F1", "prod") and sandbox_api._box("main") == ("", "dev")
    assert sandbox_api._box("demo") == ("demo", "dev")
    r = c.get(f"/api/projects/{pid}/sandbox/screenshot", params={"box": "../x"})
    assert r.status_code == 400


def test_start_app_makes_a_new_demo_instance_of_the_chosen_code_and_stop_removes_it(client, monkeypatch):
    c, pid = client
    calls: list[tuple] = []
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "boxes", lambda pid: [])
    monkeypatch.setattr(sandbox, "_docker", lambda: pytest.fail("a unit test asks no real Docker"))
    monkeypatch.setattr(sandbox, "app_running", lambda pid, box="": False)
    monkeypatch.setattr(sandbox, "reset", lambda pid, sid="", images=False, profiles=(): calls.append(("reset", sid)))
    monkeypatch.setattr(sandbox, "app_start", lambda pid, cmd, url="", ready="", wait=300, box="": calls.append(
        ("start", box, cmd)))
    clone = clones.ensure(pid, "F1", "loopsmith-ai/feature-1/add")
    (clone / "calc.py").write_text("print(2)\n")
    git(clone, "commit", "-qam", "wip")
    d = c.post(f"/api/projects/{pid}/sandboxes/demo/app/start",
               json={"command": "python calc.py", "source": "F1"}).json()
    assert d["demo"]["source"] == "F1" and d["demo"]["subject"] == "wip"
    assert calls == [("reset", sandbox.DEMO), ("start", sandbox.DEMO, "python calc.py")]
    assert d["app"]["command"] == "python calc.py" and d["app"]["defaults"]["command"] == ""  # Restart runs it again
    calls.clear()
    c.post(f"/api/projects/{pid}/sandboxes/demo/app/stop")
    assert calls == [("reset", sandbox.DEMO)]


def test_the_console_shows_the_apps_output_and_the_commands_with_theirs(client, monkeypatch):
    c, pid = client
    with leases.use(sandbox.name(pid, "F1"), pid, "F1", "dev", "pytest -q"):
        leases.record_exit(sandbox.name(pid, "F1"), 1, "1 failed")
    d = c.get(f"/api/projects/{pid}/sandboxes/console", params={"box": "F1:dev"}).json()
    assert d["app"] == "" and [(e["cmd"], e["exit"], e["out"]) for e in d["commands"]] == [("pytest -q", 1, "1 failed")]
    url = f"/api/projects/{pid}/sandboxes/demo/console"
    assert c.post(url, json={"command": "ls"}).status_code == 409  # no demo sandbox: start the app first
    monkeypatch.setattr(sandbox, "run_in_running", lambda *a: (0, "calc.py\n"))
    assert c.post(url, json={"command": "ls"}).json()["commands"][-1]["out"] == "calc.py\n"
    assert c.post(url, json={"command": " "}).status_code == 400
