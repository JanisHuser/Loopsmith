
import pytest

from app.agents import base
from app.agents.scrum_master import ScrumMaster
from app.core import store
from app.project import feature_plan


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("scrum", "test")
    p["requirements"] = [{"id": "REQ-1", "title": "Add", "description": "", "acceptance_criteria": ["2+3=5"],
                          "verification": "automated", "priority": "must"}]
    p["plan"] = {"stack": "py", "contract": "calc.py", "tasks": [
        {"title": "Skeleton", "details": "cli", "requirements": [], "feature": "F0"},
        {"title": "Addition", "details": "add", "requirements": ["REQ-1"], "feature": "F1"}],
        "features": [{"id": "F1", "goal": "Add", "requirements": ["REQ-1"]}]}
    feature_plan.normalize(p["plan"], ["REQ-1"])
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

    monkeypatch.setattr(base, "run_agent", agent)
    p = store.load(project)
    ids = ScrumMaster(project, p["plan"]["features"][1]).plan()
    t = store.load(project)["tickets"]
    assert ids == ["TKT-1", "TKT-2"] and t[1]["depends_on"] == ["TKT-1"] and t[0]["feature"] == "F1"
    assert seen["role"] == "scrum:F1" and "create_ticket" in seen["tools"]
    assert "PLANNED TASK T2: Addition: add (REQ-1)" in seen["task"] and "LATER FEATURES" in seen["task"]
    assert "USER STORIES OF THIS FEATURE:" in seen["task"] and "REQUIREMENTS OF THIS FEATURE" in seen["task"]


def test_dependencies_must_exist_and_only_direct_ones_are_kept(project, monkeypatch):
    outs = []

    def agent(pid, role, system, task, tb, **kw):
        assert "DEPENDENCIES ARE MANDATORY" in system and "DIRECT prerequisites" in system
        for args in ({"title": "a"}, {"title": "b", "depends_on": ["TKT-1"]},
                     {"title": "c", "depends_on": ["TKT-1", "TKT-2"]}, {"title": "d", "depends_on": ["TKT-9"]}):
            outs.append(tb.execute("create_ticket", {"type": "task", "description": "x", **args})[0])
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, store.load(project)["plan"]["features"][1]).plan()
    assert outs[2] == ("created TKT-3, depends on TKT-2 (dropped indirect dependencies TKT-1: they come through "
                       "the others)")
    assert outs[3].startswith("error: depends_on names unknown tickets TKT-9")
    assert [t["depends_on"] for t in store.load(project)["tickets"]] == [[], ["TKT-1"], ["TKT-2"]]


def test_without_tickets_the_planned_tasks_become_tickets(project, monkeypatch):
    monkeypatch.setattr(base, "run_agent", lambda *a, **k: {"result": "confused"})
    p = store.load(project)
    ScrumMaster(project, p["plan"]["features"][0]).plan()
    ScrumMaster(project, p["plan"]["features"][1]).plan()
    t = store.load(project)["tickets"]
    assert [(x["feature"], x["type"], x["title"]) for x in t] == [("F0", "task", "Skeleton"),
                                                                 ("F1", "story", "Addition")]
    assert t[1]["depends_on"] == [] and t[0]["depends_on"] == []  # one planned task per feature: nothing to chain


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

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, store.load(project)["plan"]["features"][1]).plan()
    t = store.load(project)["tickets"]
    assert [(x["id"], x["parent"]) for x in t] == [("TKT-1", ""), ("TKT-2", "TKT-1"), ("TKT-3", "TKT-2")]


def test_a_ticket_is_created_once(project, monkeypatch):
    outs = []

    def agent(pid, role, system, task, tb, **kw):
        assert "Each piece of work is ONE ticket" in system
        outs.append(tb.execute("create_ticket", {"title": "Vendor API endpoints", "type": "task"})[0])
        top = tb.execute("create_ticket", {"title": "Vendors", "type": "story"})[0].split()[1]
        outs.append(tb.execute("create_ticket", {"title": "vendor API  endpoints.", "type": "task",
                                                 "parent": top})[0])
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, store.load(project)["plan"]["features"][1]).plan()
    assert outs[1].startswith('error: TKT-1 already is "Vendor API endpoints" in F1') and "depends_on" in outs[1]
    assert [t["title"] for t in store.load(project)["tickets"]] == ["Vendor API endpoints", "Vendors"]


def test_an_imported_repository_is_planned_as_existing_code(project, monkeypatch):
    seen = {}
    monkeypatch.setattr(base, "run_agent", lambda pid, role, system, task, tb, **kw: seen.update(task=task)
                        or {"result": "x"})
    p = store.load(project)
    ScrumMaster(project, p["plan"]["features"][0]).plan()
    assert "EXISTING CODEBASE" not in seen["task"] and "skeleton of the whole system" in seen["task"]
    p["repo"]["mode"] = "clone"
    store.save(p)
    ScrumMaster(project, p["plan"]["features"][0]).plan()
    assert "EXISTING CODEBASE" in seen["task"] and "inside the existing architecture" in seen["task"]
    assert "ARCHITECTURE IS FIXED" in seen["task"]
    p["repo"]["mode"] = "fork"
    store.save(p)
    ScrumMaster(project, p["plan"]["features"][0]).plan()
    assert "ARCHITECTURE IS FIXED" in seen["task"]


def test_every_ticket_names_a_user_story_of_its_feature(project, monkeypatch):
    p = store.load(project)
    p["stories"] = [{"id": "US-1", "title": "Adding", "requirements": ["REQ-1"]},
                    {"id": "US-2", "title": "Other", "requirements": []}]
    p["plan"]["features"][1]["stories"] = ["US-1"]
    store.save(p)
    outs, seen = [], {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(system=system, task=task)
        for args in ({"title": "a"}, {"title": "b", "story": "US-2"}, {"title": "c", "story": "us-1"},
                     {"title": "d", "parent": "TKT-1"}):
            outs.append(tb.execute("create_ticket", {"type": "task", "description": "x", **args})[0])
        return {"result": "planned"}

    monkeypatch.setattr(base, "run_agent", agent)
    ScrumMaster(project, store.load(project)["plan"]["features"][1]).plan()
    assert "EVERY TICKET BELONGS TO A USER STORY" in seen["system"]
    assert "PLANNED TASK T2: Addition: add (REQ-1) · story US-1" in seen["task"]
    assert outs[0].startswith("error: story is missing") and "one of US-1" in outs[0]
    assert outs[1].startswith("error: US-2 is not a user story of this feature")
    assert outs[2] == "created TKT-1 for US-1" and outs[3] == "created TKT-2 under TKT-1 for US-1"
    assert [t["story"] for t in store.load(project)["tickets"]] == ["US-1", "US-1"]
