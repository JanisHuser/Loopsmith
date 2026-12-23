import pytest
from fastapi import FastAPI
from app.api import requirement_files as api
from app.core import store

from .. import signed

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
    return signed.client(app), pid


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
    assert p["stories"][0]["folder"] == "calculate-in-the-shell"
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


def test_a_rename_takes_every_reference_along(client):
    c, pid = client
    c.post(f"/api/projects/{pid}/requirement-files/agree", json={"name": "calculate-in-the-shell"})
    ws = store.main_workspace(pid)
    line = "# @serves calculate-in-the-shell/add-two-numbers\ndef main(): ...\n"
    (ws / "calc.py").write_text(line + "# calculate-in-the-shell/add-two-numbers in a comment of ours\n")
    store.mutate(pid, lambda p: p.update(stub_plan={"links": {
        "calc.py:main": ["calculate-in-the-shell/add-two-numbers"]}, "stubs": {}, "calls": {}}))
    url = f"/api/projects/{pid}/requirement-files/rename"
    old = store.load(pid)
    got = c.post(url, json={"name": "calculate-in-the-shell/add-two-numbers", "title": "Print a sum"})
    assert got.status_code == 200 and got.json()["name"] == "calculate-in-the-shell/print-a-sum"
    p = store.load(pid)
    (r,) = p["requirements"]
    assert (r["id"], r["file"], r["title"]) == ("REQ-1", "calculate-in-the-shell/print-a-sum", "Print a sum")
    assert p["stub_plan"]["links"]["calc.py:main"] == [r["file"]] and list(p["agreed"]) == [r["file"]]
    assert p["agreed"][r["file"]] == old["agreed"]["calculate-in-the-shell/add-two-numbers"]
    text = (ws / "docs/requirements/calculate-in-the-shell/print-a-sum.md").read_text()
    assert "title: Print a sum" in text and "status: agreed" in text
    assert (ws / "calc.py").read_text().splitlines()[0] == "# @serves calculate-in-the-shell/print-a-sum"
    got = c.post(url, json={"name": "calculate-in-the-shell", "title": "Use the shell"})
    assert got.json()["name"] == "use-the-shell"
    p = store.load(pid)
    assert p["stories"][0]["folder"] == "use-the-shell" and p["requirements"][0]["file"] == "use-the-shell/print-a-sum"
    assert "use-the-shell/print-a-sum" in (ws / "calc.py").read_text()


def test_a_rename_to_a_name_that_is_taken_changes_nothing(client):
    c, pid = client
    folder = store.main_workspace(pid) / "docs/requirements/calculate-in-the-shell"
    (folder / "print-a-sum.md").write_text(ADD.replace("Add two numbers", "Print a sum").replace("2 3", "4 5"))
    url = f"/api/projects/{pid}/requirement-files/rename"
    got = c.post(url, json={"name": "calculate-in-the-shell/add-two-numbers", "title": "Print a sum"})
    assert got.status_code == 400 and "is there already" in got.json()["detail"]
    assert (folder / "add-two-numbers.md").read_text() == ADD
    assert c.post(url, json={"name": "calculate-in-the-shell/nope", "title": "X"}).status_code == 400
