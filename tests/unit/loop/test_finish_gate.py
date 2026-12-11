import pytest

from app.core import store
from app.loop import finish_gate
from app.project import feature_plan, tickets

REQS = ["REQ-1", "REQ-2", "REQ-3"]


@pytest.fixture
def project(monkeypatch, tmp_path):
    """F1 is done (REQ-1 passed); TKT-2 completes REQ-2 of F2; REQ-3 belongs to another ticket."""
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    p = store.create_project("calc", "test")
    p["requirements"] = [{"id": r, "title": r, "description": "", "acceptance_criteria": [],
                          "verification": "automated", "priority": "must", "check": {"command": f"bash {r}.sh"}}
                         for r in REQS]
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [],
                 "features": [{"id": "F1", "goal": "a", "requirements": ["REQ-1"]},
                              {"id": "F2", "goal": "b", "requirements": ["REQ-2", "REQ-3"]}]}
    feature_plan.normalize(p["plan"], REQS)
    p["requirements"][0]["result"] = {"passed": True}
    next(f for f in p["plan"]["features"] if f["id"] == "F1")["status"] = "done"
    tickets.add(p, "F2", "api", requirements=["REQ-2"])
    tickets.add(p, "F2", "errors", requirements=["REQ-3"])
    store.save(p)
    for r in REQS:
        script(p["id"], r, "echo ok")
    return p["id"]


def script(pid, name, body):
    (store.workspace(pid) / f"{name}.sh").write_text(body + "\n")


def test_the_checks_qa_runs_on_the_ticket_pass(project):
    script(project, "REQ-3", "exit 1")  # not this ticket's: QA does not check it
    res = finish_gate.check(project, "TKT-1")
    assert res["passed"]
    assert "REQ-1 check: PASS (`bash REQ-1.sh`)" in res["text"] and "REQ-2 check: PASS" in res["text"]
    assert "REQ-3" not in res["text"]
    assert "tests: skipped" in res["text"]  # owed (no verification yet), but the plan has no test command


def test_a_failing_check_refuses_with_its_output_unless_the_worker_disputed_it(project):
    script(project, "REQ-1", "echo 'regression: add is broken'; exit 3")
    res = finish_gate.check(project, "TKT-1")
    assert not res["passed"] and "REQ-1 check: FAIL (exit 3)" in res["text"]
    assert "regression: add is broken" in res["text"]
    msg = finish_gate.refusal(res["text"])
    assert msg.startswith("error: finish refused") and "dispute_check" in msg
    res = finish_gate.check(project, "TKT-1", {"REQ-1"})
    assert res["passed"] and "REQ-1 check: disputed by you" in res["text"]


def test_the_unit_tests_block_only_when_the_ticket_owes_them(project):
    def change(p):
        p["plan"]["test"] = {"command": "echo '1 failed'; exit 1"}
        return p
    store.mutate(project, change)
    res = finish_gate.check(project, "TKT-1")
    assert not res["passed"] and "tests: FAIL" in res["text"] and "1 failed" in res["text"]

    def failing_before(p):
        tickets.get(p, "TKT-1")["gate_baseline"] = {"tests": False, "run": None}
        return p
    store.mutate(project, failing_before)  # the feature's to fix, not this ticket's
    res = finish_gate.check(project, "TKT-1")
    assert res["passed"] and "tests:" not in res["text"]


def test_a_ticket_waiting_on_the_user_is_not_checked(project):
    script(project, "REQ-2", "exit 1")

    def wait(p):
        tickets.get(p, "TKT-1")["waiting_on"] = ["CL-1"]
        return p
    store.mutate(project, wait)
    assert finish_gate.check(project, "TKT-1") == {"passed": True, "text": ""}


def test_missing_modules_in_test_output():
    out = ("E   ModuleNotFoundError: No module named 'sqlalchemy'\n"
           "ERROR tests/unit/x.py - ModuleNotFoundError: No module named 'sqlalchemy'\n"
           "Error: Cannot find module 'express'\nError: Cannot find module './local'\n"
           "ModuleNotFoundError: No module named 'app.services.x'")
    assert finish_gate.missing_modules(out) == ["sqlalchemy", "app.services.x", "express"]
    assert finish_gate.missing_modules("") == []


def test_a_missing_module_goes_to_devops_once_and_the_tests_run_again(project, monkeypatch):
    from app.agents import devops
    from app.loop import environment
    from app.workspace import phases
    monkeypatch.setattr(environment, "mode_on", lambda: True)
    monkeypatch.setattr(finish_gate, "_asked", set())
    runs = []

    def run_tests(ws, plan, timeout=900, **kw):
        runs.append(1)
        if len(runs) == 1:
            return {"skipped": False, "passed": False, "exit": 2, "command": "pytest -q tests",
                    "output": "E   ModuleNotFoundError: No module named 'sqlalchemy'"}
        return {"skipped": False, "passed": True, "exit": 0, "command": "pytest -q tests", "output": "1 passed"}

    asked = []
    monkeypatch.setattr(phases, "run_tests", run_tests)
    monkeypatch.setattr(devops, "fix_dev", lambda pid, failure, **kw: (asked.append(failure) or
                                                                       ({"result": "added sqlalchemy"}, ["dev"])))
    res = finish_gate.check(project, "TKT-1")
    assert res["passed"] and len(runs) == 2 and len(asked) == 1 and "No module named 'sqlalchemy'" in asked[0]
    assert "DevOps added the missing module(s) sqlalchemy to the playbooks (dev)" in res["text"]
    runs.clear()
    res = finish_gate.check(project, "TKT-1")  # asked once per module and workspace: not again
    assert len(asked) == 1 and len(runs) == 1 and not res["passed"]  # still missing: the worker sees it


def test_without_the_environment_agent_a_missing_module_just_fails(project, monkeypatch):
    from app.agents import devops
    from app.loop import environment
    from app.workspace import phases
    monkeypatch.setattr(environment, "mode_on", lambda: False)
    monkeypatch.setattr(phases, "run_tests", lambda *a, **k: {
        "skipped": False, "passed": False, "exit": 2, "command": "pytest", "output": "No module named 'x'"})
    monkeypatch.setattr(devops, "fix_dev", lambda *a, **k: pytest.fail("DevOps is off"))
    assert not finish_gate.check(project, "TKT-1")["passed"]
