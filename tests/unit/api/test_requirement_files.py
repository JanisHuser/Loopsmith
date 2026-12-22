import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import requirement_files as api
from app.core import store

STORY = "---\ntitle: Calculate in the shell\n---\nA shell user wants to add integers without another program.\n"
ADD = ("---\ntitle: Add two numbers\nstatus: draft\n---\nThe calculator prints the sum of two integers.\n\n"
       "## Examples\n- `add 2 3` → prints 5\n")
SYSTEM = "---\ntitle: Calculator\nstatus: draft\n---\nAdds integers given on the command line.\n\n## Stack\nPython\n"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("calc", "a calculator")["id"]
    ws = store.main_workspace(pid)
    (ws / "docs/requirements/calculate-in-the-shell").mkdir(parents=True)
    (ws / "docs/requirements/calculate-in-the-shell/story.md").write_text(STORY)
    (ws / "docs/requirements/calculate-in-the-shell/add-two-numbers.md").write_text(ADD)
    (ws / "docs/architecture").mkdir()
    (ws / "docs/architecture/calculator.md").write_text(SYSTEM)
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app), pid


def test_the_files_are_listed_and_a_draft_is_no_requirement_of_the_project(client):
    c, pid = client
    got = c.get(f"/api/projects/{pid}/requirement-files").json()
    (story,) = got["stories"]
    assert (story["name"], story["status"]) == ("calculate-in-the-shell", "draft")
    assert story["requirements"][0]["id"] == "" and story["requirements"][0]["passed"] is False
    assert got["systems"][0]["name"] == "calculator" and got["systems"][0]["status"] == "draft"
    assert got["waiting"] == ["calculate-in-the-shell: 1 draft(s) to agree"] and got["problems"] == []
    assert store.load(pid)["requirements"] == []
    assert c.get("/api/projects/nope/requirement-files").status_code == 404


def test_agreeing_a_story_makes_its_requirements_the_projects_at_once(client):
    c, pid = client
    r = c.post(f"/api/projects/{pid}/requirement-files/agree", json={"name": "calculate-in-the-shell"})
    assert r.status_code == 200 and r.json()["agreed"] == ["calculate-in-the-shell/add-two-numbers"]
    p = store.load(pid)
    assert [(q["id"], q["file"], q["acceptance_criteria"]) for q in p["requirements"]] == [
        ("REQ-1", "calculate-in-the-shell/add-two-numbers", ["`add 2 3` → prints 5"])]
    assert p["stories"][0]["folder"] == "calculate-in-the-shell" and p["stories"][0]["ready"]
    story = c.get(f"/api/projects/{pid}/requirement-files").json()["stories"][0]
    assert story["status"] == "agreed" and story["requirements"][0]["id"] == "REQ-1"
    evs, _ = store.read_events(pid, 0)
    assert any("You agreed 1 requirement(s)" in e["text"] for e in evs)
    again = c.post(f"/api/projects/{pid}/requirement-files/agree", json={"name": "calculate-in-the-shell"})
    assert again.json()["agreed"] == []


def test_what_cannot_be_agreed_is_refused_with_the_reason(client):
    c, pid = client
    r = c.post(f"/api/projects/{pid}/requirement-files/agree", json={"name": "no-such-story"})
    assert r.status_code == 400 and "there is no requirement or story" in r.json()["detail"]
    r = c.post(f"/api/projects/{pid}/systems/agree", json={"name": "nope"})
    assert r.status_code == 400 and "there is no system" in r.json()["detail"]


def test_the_user_agrees_a_system(client):
    c, pid = client
    assert c.post(f"/api/projects/{pid}/systems/agree", json={"name": "calculator"}).status_code == 200
    assert c.get(f"/api/projects/{pid}/requirement-files").json()["systems"][0]["status"] == "agreed"


def test_while_the_loop_runs_the_project_follows_at_its_next_boundary(client, monkeypatch):
    c, pid = client
    monkeypatch.setattr(api.runner, "is_running", lambda p: True)
    r = c.post(f"/api/projects/{pid}/requirement-files/agree", json={"name": "calculate-in-the-shell"})
    assert r.json()["agreed"] == ["calculate-in-the-shell/add-two-numbers"] and store.load(pid)["requirements"] == []
    story = c.get(f"/api/projects/{pid}/requirement-files").json()["stories"][0]
    assert story["status"] == "agreed" and story["requirements"][0]["id"] == ""
