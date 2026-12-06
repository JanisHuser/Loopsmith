import threading

import pytest

from app.agents import scrum_master
from app.core import store
from app.project import sprint_plan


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
    sprint_plan.normalize(p["plan"], ["REQ-1"])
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

    monkeypatch.setattr(scrum_master, "run_agent", agent)
    p = store.load(project)
    ids = scrum_master.plan_sprint(project, threading.Event(), p["plan"]["sprints"][1], {})
    t = store.load(project)["tickets"]
    assert ids == ["TKT-1", "TKT-2"] and t[1]["depends_on"] == ["TKT-1"] and t[0]["sprint"] == "S1"
    assert seen["role"] == "scrum:S1" and "create_ticket" in seen["tools"]
    assert "PLANNED TASK T2: Addition: add (REQ-1)" in seen["task"] and "LATER SPRINTS" in seen["task"]
    assert "USER STORIES OF THIS SPRINT:" in seen["task"] and "REQUIREMENTS OF THIS SPRINT" in seen["task"]


def test_without_tickets_the_planned_tasks_become_tickets(project, monkeypatch):
    monkeypatch.setattr(scrum_master, "run_agent", lambda *a, **k: {"result": "confused"})
    p = store.load(project)
    scrum_master.plan_sprint(project, threading.Event(), p["plan"]["sprints"][0], {})
    scrum_master.plan_sprint(project, threading.Event(), p["plan"]["sprints"][1], {})
    t = store.load(project)["tickets"]
    assert [(x["sprint"], x["type"], x["title"]) for x in t] == [("S0", "task", "Skeleton"),
                                                                 ("S1", "story", "Addition")]


def test_scrum_master_builds_a_ticket_tree(project, monkeypatch):
    def agent(pid, role, system, task, tb, **kw):
        assert "Big work becomes a tree" in system
        top = tb.execute("create_ticket", {"title": "Calculator", "type": "story", "description": "all of it"})[0]
        mid = tb.execute("create_ticket", {"title": "Parser", "type": "task", "description": "p",
                                           "parent": top.split()[1]})[0]
        tb.execute("create_ticket", {"title": "Tokens", "type": "chore", "description": "t", "parent": mid.split()[1]})
        assert tb.execute("create_ticket", {"title": "x", "type": "task", "description": "x",
                                            "parent": "TKT-99"})[0].startswith("error: parent TKT-99")
        return {"result": "planned"}

    monkeypatch.setattr(scrum_master, "run_agent", agent)
    scrum_master.plan_sprint(project, threading.Event(), store.load(project)["plan"]["sprints"][1], {})
    t = store.load(project)["tickets"]
    assert [(x["id"], x["parent"]) for x in t] == [("TKT-1", ""), ("TKT-2", "TKT-1"), ("TKT-3", "TKT-2")]


def test_an_imported_repository_is_planned_as_existing_code(project, monkeypatch):
    seen = {}
    monkeypatch.setattr(scrum_master, "run_agent", lambda pid, role, system, task, tb, **kw: seen.update(task=task)
                        or {"result": "x"})
    p = store.load(project)
    scrum_master.plan_sprint(project, threading.Event(), p["plan"]["sprints"][0], {})
    assert "EXISTING CODEBASE" not in seen["task"] and "skeleton of the whole system" in seen["task"]
    p["repo"]["mode"] = "clone"
    store.save(p)
    scrum_master.plan_sprint(project, threading.Event(), p["plan"]["sprints"][0], {})
    assert "EXISTING CODEBASE" in seen["task"] and "skeleton of the new parts" in seen["task"]
