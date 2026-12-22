import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import projects as api
from app.core import store
from app.loop import analysis, runner
from tests.unit import gitrepo


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    launched = []
    monkeypatch.setattr(runner, "launch", lambda pid, target, *a: launched.append(target))
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app), launched


def test_creating_a_project_from_existing_code_starts_the_analysis(client, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    gitrepo.init(src)
    gitrepo.commit(src, {"calc.py": "print(1)\n"}, "init")
    c, launched = client
    r = c.post("/api/projects", json={"name": "calc", "repo": {"mode": "clone", "url": str(src)}})
    assert r.status_code == 200 and r.json()["repo"]["mode"] == "clone"
    assert launched == [analysis.job]


STORY = "---\ntitle: Add in the shell\n---\nA shell user wants to add integers without another program.\n"
ADD = ("---\ntitle: Add two numbers\nstatus: agreed\n---\nThe calculator prints the sum of two integers.\n\n"
       "## Examples\n- 2 and 3 → 5\n- -2 and 5 → 3\n")


def test_a_cloned_repo_brings_its_requirements_as_its_requirement_files(client, tmp_path):
    """One place holds a requirement: docs/requirements/. The copy an older Loopsmith left in .loopsmith/ is not
    read."""
    src = tmp_path / "src"
    src.mkdir()
    gitrepo.init(src)
    old = '{"requirements": [{"id": "R1", "title": "from the copy", "description": "old"}]}'
    gitrepo.commit(src, {"calc.py": "print(1)\n", ".loopsmith/requirements.json": old,
                         "docs/requirements/add-in-the-shell/story.md": STORY,
                         "docs/requirements/add-in-the-shell/add-two-numbers.md": ADD}, "init")
    c, _ = client
    p = c.post("/api/projects", json={"name": "calc", "repo": {"mode": "clone", "url": str(src)}}).json()
    assert [(r["title"], r["file"]) for r in p["requirements"]] == [
        ("Add two numbers", "add-in-the-shell/add-two-numbers")]
    assert not (store.lsdir(p["id"]) / "requirements.json").exists()
    fresh = {"name": "calc2", "repo": {"mode": "clone", "url": str(src), "fresh": True}}
    assert c.post("/api/projects", json=fresh).json()["requirements"] == []  # asked to start without what was there


def test_a_new_project_starts_nothing(client):
    c, launched = client
    assert c.post("/api/projects", json={"name": "calc"}).status_code == 200
    assert launched == []


def test_what_the_team_does_is_chosen_when_the_project_is_created(client, tmp_path, monkeypatch):
    c, launched = client
    assert c.post("/api/projects", json={"name": "calc", "exploiter": "off"}).json()["exploiter"] == "off"
    assert c.post("/api/projects", json={"name": "calc", "exploiter": "x"}).status_code == 400
    src = tmp_path / "src"
    src.mkdir()
    gitrepo.init(src)
    gitrepo.commit(src, {"calc.py": "print(1)\n"}, "init")
    body = {"name": "calc", "exploiter": "only", "repo": {"mode": "clone", "url": str(src)}}
    assert "sandboxes" in c.post("/api/projects", json=body).json()["detail"] and launched == []
    monkeypatch.setattr(api.sandbox, "enabled", lambda: True)
    assert c.post("/api/projects", json=body).json()["exploiter"] == "only"
    assert launched == [api.audit.run]


@pytest.mark.parametrize("repo", ["none", "new"])
def test_a_project_that_is_only_attacked_can_start_empty_and_says_what_to_add(client, monkeypatch, repo):
    c, launched = client
    if repo == "new":
        url = "https://github.com/me/target.git"  # no GitHub in tests
        monkeypatch.setattr(api.store.github, "create_repo", lambda *a, **k: url)
    body = {"name": "target", "exploiter": "only", "repo": {"mode": repo}}
    assert "sandboxes" in c.post("/api/projects", json=body).json()["detail"]
    monkeypatch.setattr(api.sandbox, "enabled", lambda: True)
    p = c.post("/api/projects", json=body).json()
    assert p["exploiter"] == "only" and p["repo"]["mode"] == repo and launched == []
    assert "no app to attack yet" in p["phase_detail"] and "Exploitation" in p["phase_detail"]
    assert "no app to attack yet" in c.post(f"/api/projects/{p['id']}/build").json()["detail"]


def test_feature_routes_keep_their_old_sprint_urls(client, monkeypatch):
    c, _ = client
    calls = []
    monkeypatch.setattr(api.actions, "reopen_feature", lambda pid, sid: calls.append(("reopen", sid)) or {})
    monkeypatch.setattr(api.actions, "skip_feature", lambda pid, sid: calls.append(("skip", sid)) or {})
    for url in ("/api/projects/x/features/F1/reopen", "/api/projects/x/sprints/F2/reopen",
                "/api/projects/x/features/F3/skip", "/api/projects/x/sprints/F4/skip"):
        assert c.post(url).status_code == 200
    assert calls == [("reopen", "F1"), ("reopen", "F2"), ("skip", "F3"), ("skip", "F4")]


def test_archive_and_restore_a_project(client):
    c, _ = client
    pid = c.post("/api/projects", json={"name": "calc"}).json()["id"]
    assert c.put(f"/api/projects/{pid}/archived", json={"archived": True}).json()["archived"] is True
    assert c.get("/api/projects").json()[0]["archived"] is True
    assert c.put(f"/api/projects/{pid}/archived", json={"archived": False}).json()["archived"] is False


def test_delete_a_project(client):
    c, _ = client
    pid = c.post("/api/projects", json={"name": "calc"}).json()["id"]
    assert c.delete(f"/api/projects/{pid}").status_code == 200
    assert c.get(f"/api/projects/{pid}").status_code == 404
    assert c.get("/api/projects").json() == []
    assert c.delete(f"/api/projects/{pid}").status_code == 404


def test_a_running_project_is_neither_archived_nor_deleted(client, monkeypatch):
    c, _ = client
    pid = c.post("/api/projects", json={"name": "calc"}).json()["id"]
    monkeypatch.setattr(runner, "is_running", lambda p: True)
    assert c.delete(f"/api/projects/{pid}").status_code == 400
    assert c.put(f"/api/projects/{pid}/archived", json={"archived": True}).status_code == 400
    assert c.get(f"/api/projects/{pid}").status_code == 200


def test_a_project_with_a_busy_chat_is_not_deleted(client, monkeypatch):
    c, _ = client
    pid = c.post("/api/projects", json={"name": "calc"}).json()["id"]
    s = store.create_session(pid, "ask")
    monkeypatch.setattr(api.sessions, "busy_map", lambda: {s["id"]: "running"})
    assert c.delete(f"/api/projects/{pid}").status_code == 400


def test_resetting_the_usage_statistics(client, monkeypatch, tmp_path):
    from app.core import usage
    monkeypatch.setattr(usage, "PROJECTS_DIR", tmp_path / "projects")
    c, _ = client
    pid = c.post("/api/projects", json={"name": "calc"}).json()["id"]
    usage.record({"pid": pid, "role": "builder"}, model="m", prompt=10, completion=5, ms=100, estimated=False)
    assert c.get(f"/api/projects/{pid}/usage").json()["total"]["calls"] == 1
    r = c.post(f"/api/projects/{pid}/usage/reset")
    assert r.status_code == 200 and r.json()["total"]["calls"] == 0
    assert c.post("/api/projects/missing/usage/reset").status_code == 404


def test_the_metrics_of_a_stretch_of_time(client, monkeypatch):
    """Whether a harness change helped: the stretch before it against the one after (docs/harness-measurements.md)."""
    c, _ = client
    pid = store.create_project("measured", "test")["id"]
    monkeypatch.setattr(api.runs, "read", lambda p: [
        {"group": "builder", "ended": 150.0, "outcome": "finished", "seconds": 60.0, "llm_ms": 30000.0},
        {"group": "builder", "ended": 950.0, "outcome": "no_progress", "seconds": 60.0}])
    whole = c.get(f"/api/projects/{pid}/metrics").json()
    assert set(whole) == {"total", "by_group", "by_ticket"} and whole["total"]["runs"] == 2  # as before
    part = c.get(f"/api/projects/{pid}/metrics", params={"since": 100, "until": 200}).json()
    assert (part["runs"], part["finished_share"], part["model_minutes"], part["done"]) == (1, 1.0, 0.5, 0)
    assert c.get(f"/api/projects/{pid}/metrics", params={"since": 900}).json()["runs"] == 1  # until now
