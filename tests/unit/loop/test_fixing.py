import threading

import pytest

from app.core import store
from app.loop import build, fixing
from app.workspace import branches

from ..gitrepo import git

FAIL = [{"id": "REQ-1", "passed": False, "check": {"exit": 1, "output": "boom"}, "verdict": None}]


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("fixy", "test")
    p["requirements"] = [{"id": "REQ-1", "title": "adds", "description": "", "acceptance_criteria": [],
                          "verification": "automated", "priority": "must", "check": {"command": "bash t.sh"}}]
    store.save(p)
    branches.ensure_dev(store.workspace(p["id"]))
    return p["id"]


@pytest.fixture
def fixes(monkeypatch):
    seen = []

    def builder(pid, stop_ev, role, instruction, focus=None, squash=None, ref=None):
        ws = store.workspace(pid)
        seen.append(branches.current_branch(ws))
        (ws / "fix.py").write_text(role)
        store.git_commit(pid, role)
        return {"ok": True, "result": "fixed"}

    monkeypatch.setattr(build, "run_builder", builder)
    return seen


def test_hardening_fixes_land_on_the_iteration_branch_and_merge_into_development(project, fixes):
    fixing.fix_iteration(project, threading.Event(), 1, FAIL, [], {}, False)
    ws = store.workspace(project)
    assert fixes == ["loopsmith-ai/iteration-1/fixes"]
    assert branches.current_branch(ws) == "development" and (ws / "fix.py").exists()
    assert "Merge loopsmith-ai/iteration-1/fixes into development" in git(ws, "log", "--format=%s", "-5")


def test_a_fix_on_a_ticket_goes_to_the_ticket_branch_off_the_feature(project, fixes):
    ws = store.workspace(project)
    feature = build.enter(project, branches.feature_branch(1, "adding"))
    ticket = "loopsmith-ai/ticket-1/adds"

    def on_item(item, phase, res=None):
        if phase == "start":
            item["branch"] = ticket
        return ""

    fixing.fix_iteration(project, threading.Event(), 2, FAIL, [], {}, False, on_item=on_item, base=feature)
    assert fixes == [ticket]
    assert branches.current_branch(ws) == feature and (ws / "fix.py").exists()
    assert f"Merge {ticket} into {feature}" in git(ws, "log", "--format=%s", "-5")
    assert "fix.py" not in git(ws, "ls-tree", "--name-only", "development").split()  # the feature is still open
    assert not branches.exists(ws, branches.iteration_branch(2))  # unused, so not left behind


READONLY_LOG = "OSError: [Errno 30] Read-only file system: '.loopsmith/budgets'"


def test_a_write_into_loopsmith_gets_a_root_cause_hint():
    req = {"id": "REQ-1", "title": "t", "acceptance_criteria": [], "check": {"command": "pytest"}}
    text = fixing.fix_instruction(req, {"check": {"exit": 1, "output": READONLY_LOG}}, stalled=False)
    assert fixing.PROTECTED_HINT in text


def test_the_run_gate_hint_shows_only_for_writes_into_loopsmith(monkeypatch):
    monkeypatch.setattr(fixing.phases, "summary", lambda kind, gate: gate)
    assert fixing.PROTECTED_HINT in fixing.gate_instruction("run", {"run": READONLY_LOG}, False, {"id": "p"})
    other = "OSError: [Errno 30] Read-only file system: '/usr/lib/x'"
    assert fixing.PROTECTED_HINT not in fixing.gate_instruction("run", {"run": other}, False, {"id": "p"})
