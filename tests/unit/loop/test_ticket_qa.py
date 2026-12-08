import threading

import pytest

from app.agents import qa
from app.core import store
from app.loop import acceptance, ticket_qa, verify
from app.project import feature_plan, tickets

REQS = ["REQ-1", "REQ-2", "REQ-3"]


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("calc", "test")
    p["requirements"] = [{"id": r, "title": r, "description": "", "acceptance_criteria": [],
                          "verification": "automated", "priority": "must", "check": {"command": f"bash {r}.sh"}}
                         for r in REQS]
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [],
                 "features": [{"id": "F1", "goal": "a", "requirements": ["REQ-1"]},
                             {"id": "F2", "goal": "b", "requirements": ["REQ-2", "REQ-3"]}]}
    feature_plan.normalize(p["plan"], REQS)
    p["requirements"][0]["result"] = {"passed": True}  # F1 is done
    a = tickets.add(p, "F2", "api", requirements=["REQ-2"])
    tickets.add(p, "F2", "ui", requirements=["REQ-2"])
    tickets.add(p, "F2", "errors", requirements=["REQ-3"])
    tickets.set_status(p, a["id"], "done", "qa")
    store.save(p)
    return p["id"]


def test_scope_is_what_the_ticket_completes_plus_what_passed_before(project):
    p = store.load(project)
    ui, errors = tickets.get(p, "TKT-2"), tickets.get(p, "TKT-3")
    assert ticket_qa.completes(p, ui) == {"REQ-2"}  # the other REQ-2 ticket is done
    assert ticket_qa.scope_for(p, ui) == {"REQ-1", "REQ-2"}
    tickets.set_status(p, "TKT-1", "backlog", "qa")
    assert ticket_qa.scope_for(p, ui) == {"REQ-1"}  # REQ-2 is not complete yet: only regressions
    assert ticket_qa.scope_for(p, errors) == {"REQ-1", "REQ-3"}


def fake_verify(monkeypatch, failing=(), gates=None, verdict=None):
    seen = {}

    def run(pid, stop_ev, scope=None, smoke_blocks=True, label=""):
        seen.update(scope=scope, label=label, smoke_blocks=smoke_blocks)
        return [{"id": r, "passed": r not in failing, "outcome": "FAIL" if r in failing else "PASS",
                 "check": {"command": f"bash {r}.sh", "exit": 1, "output": "boom"} if r in failing else None,
                 "verdict": verdict if r in failing else None} for r in sorted(scope)], gates or {}

    monkeypatch.setattr(verify, "verify", run)
    return seen


def test_a_failing_requirement_is_a_finding_and_the_agent_is_not_asked(project, monkeypatch):
    seen = fake_verify(monkeypatch, failing=["REQ-2"])
    monkeypatch.setattr(qa, "review_ticket", lambda *a, **k: pytest.fail("not needed"))
    passed, findings = ticket_qa.check(project, threading.Event(), "TKT-2", ["ui.py"])
    assert not passed and len(findings) == 1 and "Requirement REQ-2 FAILS verification" in findings[0]
    assert seen == {"scope": {"REQ-1", "REQ-2"}, "label": "TKT-2 QA", "smoke_blocks": False}


def test_a_failing_test_gate_is_a_finding(project, monkeypatch):
    fake_verify(monkeypatch, gates={"tests": {"passed": False, "skipped": False, "command": "pytest", "exit": 1,
                                              "output": "1 failed"}})
    passed, findings = ticket_qa.check(project, threading.Event(), "TKT-3", [])
    assert not passed and findings[0].startswith("The project's own unit tests FAIL verification")


def test_when_everything_passes_the_qa_agent_decides(project, monkeypatch):
    fake_verify(monkeypatch)
    verdicts = [{"passed": False, "evidence": "no error message", "fix_instructions": "print to stderr",
                 "repro_steps": ["calc add x 1"]}, {"passed": True, "evidence": "ok"}]
    monkeypatch.setattr(qa, "review_ticket", lambda pid, tid, changed, info, **k: verdicts.pop(0))
    passed, findings = ticket_qa.check(project, threading.Event(), "TKT-3", ["calc.py"])
    assert not passed and findings == ["no error message\nFix: print to stderr\n- calc add x 1"]
    assert ticket_qa.check(project, threading.Event(), "TKT-3", ["calc.py"]) == (True, [])


def test_an_invalid_check_goes_to_the_verifier_not_to_the_worker(project, monkeypatch):
    fake_verify(monkeypatch, failing=["REQ-3"], verdict={"check_is_wrong": True, "evidence": "set -e"})
    disputes = []
    monkeypatch.setattr(acceptance, "resolve_disputes", lambda pid, ev, d: disputes.extend(d))
    monkeypatch.setattr(qa, "review_ticket", lambda *a, **k: {"passed": True})
    assert ticket_qa.check(project, threading.Event(), "TKT-3", []) == (True, [])
    assert disputes == [{"req_id": "REQ-3", "reason": "Reviewer: set -e"}]
