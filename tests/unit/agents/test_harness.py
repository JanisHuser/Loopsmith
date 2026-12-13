import json

import pytest

from app.agents import analyst, harness, qa, reviewer, runtime, scrum_master, supervisor
from app.core import store


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("calc", "a calculator")["id"]


@pytest.fixture
def scratch():
    """Skills and skillsets registered by a test are dropped afterwards."""
    skills, sets = dict(harness._skills), dict(harness._skillsets)
    yield
    harness._skills.clear(), harness._skills.update(skills)
    harness._skillsets.clear(), harness._skillsets.update(sets)


def test_the_migrated_agents_keep_their_tools_access_and_prompt():
    """The same tools in the same order as before the harness, read-only, the prompt word for word (the mock LLM
    matches on it)."""
    expect = {
        "supervisor": ["list_files", "read_file", "search", "run_command", "run_tests", "read_task", "read_comments",
                       "submit_diagnosis"],
        "qa": ["list_files", "read_file", "search", "run_command", "run_tests", "run_app", "read_task",
               "read_comments", "submit_verdict"],
        "reviewer": ["list_files", "read_file", "search", "run_command", "run_tests", "run_app", "submit_verdict"],
        "analyst": ["list_files", "read_file", "search", "run_command", "save_analysis", "finish"],
        "scrum": ["list_files", "read_file", "search", "create_ticket", "list_tickets", "finish"],
    }
    for name, tools in expect.items():
        s = harness.get(name)
        assert harness.tools(s) == tools and harness.access(s) == "read", name
    for mod in (supervisor, qa, reviewer, analyst, scrum_master):
        assert harness.system(mod.SKILLSET) == mod.SYSTEM


def test_access_is_the_highest_any_skill_needs(scratch):
    harness.skill(harness.Skill("write_tests", ("write_file",), access="acceptance"))
    s = harness.Skillset("t", "p", ("read_code", "edit_code"), harness.finish())
    assert harness.access(s) == "write"
    with pytest.raises(ValueError, match="writes code and another writes acceptance"):
        harness.access(harness.Skillset("t", "p", ("edit_code", "write_tests"), harness.finish()))
    with pytest.raises(ValueError, match="access must be"):
        harness.skill(harness.Skill("x", (), access="root"))


def test_a_skillset_needs_known_skills_and_a_handler_for_every_tool(project, scratch):
    with pytest.raises(ValueError, match="unknown skills nope"):
        harness.skillset(harness.Skillset("t", "p", ("read_code", "nope"), harness.finish()))
    s = harness.skillset(harness.Skillset("t", "p", ("read_code", "plan_backlog"), harness.finish()))
    with pytest.raises(ValueError, match="no handler for create_ticket, list_tickets"):
        harness.toolbox(s, harness.Ctx(project, "t"))
    tb = harness.toolbox(s, harness.Ctx(project, "t", hooks={"create_ticket": lambda **k: "ok",
                                                             "list_tickets": lambda: "none"}))
    assert tb.mode == "reviewer" and tb.execute("list_tickets", {}) == ("none", False)


def test_skills_add_instructions_and_can_be_added_to_a_skillset(project, scratch, monkeypatch):
    harness.skill(harness.Skill("house_style", ("read_file",), instructions="Use our ORM conventions."))
    harness.skillset(harness.Skillset("t", "You review.", ("read_code",), harness.finish()))
    s = harness.extend("t", "house_style", "read_code")
    assert s.skills == ("read_code", "house_style") and harness.get("t") is s
    assert harness.system(s) == "You review.\n\nUse our ORM conventions."
    seen = {}
    monkeypatch.setattr(runtime, "run_agent", lambda pid, role, system, task, tb, **kw: seen.update(
        system=system, kw=kw) or {"ok": True, "tool": "finish", "result": "done"})
    r = harness.run(s, harness.Ctx(project, "t"), "task", max_steps=5)
    assert r.reached and r.value == "done" and "ORM conventions" in seen["system"]
    assert seen["kw"]["terminal"] == "finish" and seen["kw"]["max_steps"] == 5


def test_the_outcome_is_parsed_or_falls_back(project, monkeypatch):
    s = harness.get("reviewer")
    monkeypatch.setattr(runtime, "run_agent", lambda *a, **k: {"tool": "submit_verdict",
                                                                "result": json.dumps({"passed": True})})
    assert harness.run(s, harness.Ctx(project, "reviewer:REQ-1"), "t").value == {"passed": True}
    monkeypatch.setattr(runtime, "run_agent", lambda *a, **k: {"tool": None, "result": "step limit (30) reached"})
    r = harness.run(s, harness.Ctx(project, "reviewer:REQ-1"), "t")
    assert not r.reached and r.value["passed"] is False and "step limit" in r.value["evidence"]
