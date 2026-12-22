import json

import pytest

from app.agents import base, supervisor
from app.core import store
from app.project import ticket_failures, tickets


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("api", "an api")
    p["plan"] = {"stack": "py", "contract": "VendorService: static methods, db first", "test": {"command": "pytest"}}
    t = tickets.add(p, "F1", "the tests gate fails QA")
    ticket_failures.record_failure(t, "qa", "FAILED tests/test_v.py::test_get - TypeError")
    ticket_failures.record_failure(t, "run", "step limit (180) reached\nFAILED tests/test_v.py::test_get")
    store.save(p)
    return p["id"], t["id"]


def test_the_supervisor_diagnoses_read_only_with_the_failure_history(project, monkeypatch):
    pid, tid = project
    seen = {}

    def agent(pid_, role, system, task, tb, **kw):
        seen.update(role=role, system=system, task=task, terminal=kw["terminal"], tools=tb.names, mode=tb.mode)
        out, done = tb.execute("submit_diagnosis", {"cause": "two test files contradict", "category": "tests",
                                                    "plan": "1. remove test_v_fixed.py"})
        assert done
        return {"ok": True, "tool": "submit_diagnosis", "result": out}

    monkeypatch.setattr(base, "run_agent", agent)
    d = supervisor.Supervisor(pid, tid, ["tests/test_v.py::test_get"]).verdict()
    assert d["category"] == "tests" and d["plan"] == "1. remove test_v_fixed.py"
    assert seen["role"] == f"supervisor:{tid}" and seen["terminal"] == "submit_diagnosis" and seen["mode"] == "reviewer"
    assert "You are the supervisor of an autonomous software team" in seen["system"]  # the mock LLM matches on this
    assert "keeps failing on: tests/test_v.py::test_get" in seen["task"] and "1. qa: tests/test_v.py::test_get" in \
        seen["task"] and "static methods, db first" in seen["task"]
    assert not {"write_file", "edit_file", "write_comment", "allow_rewrite"} & set(seen["tools"])


def test_without_a_diagnosis_the_category_is_unknown(project, monkeypatch):
    pid, tid = project
    monkeypatch.setattr(base, "run_agent", lambda *a, **k: {"ok": False, "tool": None, "result": "step limit"})
    d = supervisor.Supervisor(pid, tid, ["x"]).verdict()
    assert d["category"] == "unknown" and "step limit" in d["cause"]


def test_the_diagnosis_tool_wants_a_cause_a_plan_and_for_the_user_a_question(tmp_path):
    from app.agents.tools import ToolBox
    tb = ToolBox(tmp_path, "reviewer", ["submit_diagnosis"])
    assert tb.execute("submit_diagnosis", {"cause": "c", "category": "vibes", "plan": "p"})[0].startswith("error")
    assert tb.execute("submit_diagnosis", {"cause": " ", "category": "code", "plan": "p"})[0].startswith("error")
    assert tb.execute("submit_diagnosis", {"cause": "c", "category": "needs_user", "plan": ""})[0].startswith("error")
    out, done = tb.execute("submit_diagnosis", {"cause": "c", "category": "needs_user", "plan": "",
                                                "question": "dicts or models?"})
    assert done and json.loads(out)["question"] == "dicts or models?"


def test_the_diagnosis_as_the_workers_read_it():
    text = supervisor.text({"cause": "two files", "category": "tests", "plan": "1. remove one", "evidence": "ran it",
                            "question": ""}, ["gate:tests"])
    assert text.startswith("Diagnosis (tests): this ticket kept failing on gate:tests.")
    assert "Root cause: two files" in text and "Evidence: ran it" in text and "Plan:\n1. remove one" in text


def test_it_sees_what_the_ticket_changed_over_all_its_runs(project):
    pid, tid = project
    ws = store.workspace(pid)
    (ws / "vendor.py").write_text("stub\n")
    store.git_commit(pid, "TKT-9: before")
    assert supervisor.Supervisor(pid, tid, []).changes() == ""
    (ws / "vendor.py").write_text("built\n")
    store.git_commit(pid, f"{tid}: an earlier run")
    text = supervisor.Supervisor(pid, tid, []).task()
    assert "M vendor.py (+1 -1)" in text and "PASSED before" not in text
    store.mutate(pid, lambda p: tickets.get(p, tid).update(gate_baseline={"tests": True}))
    assert "All unit tests PASSED before this ticket started" in supervisor.Supervisor(pid, tid, []).task()


def test_with_other_tickets_failing_the_same_it_reads_them_all(project):
    pid, tid = project

    def change(p):
        o = tickets.add(p, "F1", "meal plan repository")
        ticket_failures.record_failure(o, "run", "No module named 'sqlalchemy'")
        return o["id"]
    other = store.mutate(pid, change)
    task = supervisor.Supervisor(pid, tid, ["missing:sqlalchemy"], others=[tid, other]).task()
    assert "OTHER TICKETS OF THIS FEATURE FAILING FOR THE SAME REASON" in task
    assert f"{other}: meal plan repository" in task and "1. run: missing:sqlalchemy" in task
    assert f"{tid}: " not in task.split("OTHER TICKETS")[1]  # itself is not one of the others
    assert "OTHER TICKETS" not in supervisor.Supervisor(pid, tid, ["x"]).task()

