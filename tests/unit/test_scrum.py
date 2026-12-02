import threading

import pytest

from app import scrum, sprints, store


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("scrum", "test")
    p["requirements"] = [{"id": "REQ-1", "title": "Add", "description": "", "acceptance_criteria": ["2+3=5"],
                          "verification": "automated", "priority": "must"}]
    p["plan"] = {"stack": "py", "contract": "calc.py", "tasks": [
        {"title": "Skeleton", "details": "cli", "requirements": [], "sprint": "S0"},
        {"title": "Addition", "details": "add", "requirements": ["REQ-1"], "sprint": "S1"}],
        "sprints": [{"id": "S1", "goal": "Add", "requirements": ["REQ-1"]}]}
    sprints.normalize(p["plan"], ["REQ-1"])
    store.save(p)
    return p["id"]


def test_scrum_master_tickets_are_stored(project, monkeypatch):
    seen = {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(role=role, task=task, tools=[s["function"]["name"] for s in tb.schemas])
        out, _ = tb.execute("create_ticket", {"title": "Parse args", "type": "story", "description": "argv",
                                              "requirements": ["REQ-1"]})
        tb.execute("create_ticket", {"title": "Add", "type": "story", "description": "a+b",
                                     "depends_on": [out.split()[-1]]})
        return {"result": "planned"}

    monkeypatch.setattr(scrum, "run_agent", agent)
    p = store.load(project)
    ids = scrum.plan_sprint(project, threading.Event(), p["plan"]["sprints"][1], {})
    t = store.load(project)["tickets"]
    assert ids == ["TKT-1", "TKT-2"] and t[1]["depends_on"] == ["TKT-1"] and t[0]["sprint"] == "S1"
    assert seen["role"] == "scrum:S1" and "create_ticket" in seen["tools"]
    assert "PLANNED TASK T2: Addition: add (REQ-1)" in seen["task"] and "LATER SPRINTS" in seen["task"]
    assert "USER STORIES OF THIS SPRINT:" in seen["task"] and "REQUIREMENTS OF THIS SPRINT" in seen["task"]


def test_without_tickets_the_planned_tasks_become_tickets(project, monkeypatch):
    monkeypatch.setattr(scrum, "run_agent", lambda *a, **k: {"result": "confused"})
    p = store.load(project)
    scrum.plan_sprint(project, threading.Event(), p["plan"]["sprints"][0], {})
    scrum.plan_sprint(project, threading.Event(), p["plan"]["sprints"][1], {})
    t = store.load(project)["tickets"]
    assert [(x["sprint"], x["type"], x["title"]) for x in t] == [("S0", "task", "Skeleton"),
                                                                 ("S1", "story", "Addition")]
