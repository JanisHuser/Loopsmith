import threading

import pytest

from app.agents import builder
from app.core import store
from app.loop import build
from app.project import tickets

from ..gitrepo import git


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("calc", "test")
    t = tickets.add(p, "F1", "Add subtraction", "story")
    store.save(p)
    return p["id"], t["id"]


def fake_builder(monkeypatch, report, gates=None):
    class Box:
        pass

    def run(self):
        if gates is not None:
            gates.append(self.finish_gate)
            gates.append((self.checks, self.gate_listing))
        ws = store.workspace(self.pid)
        (ws / "calc.py").write_text("def sub(a, b):\n    return a - b\n")
        store.git_commit(self.pid, "wip")  # an agent's own commit is folded into the one commit of the run
        (ws / "README.md").write_text("calc\n")
        tb = Box()
        tb.report = report
        return {"ok": True, "result": "done"}, tb

    monkeypatch.setattr(builder.Builder, "build", run)


def test_a_ticket_run_is_one_commit_named_after_the_ticket_with_the_summary_as_body(project, monkeypatch):
    pid, tid = project
    fake_builder(monkeypatch, {"summary": "Adds sub() to calc.py.\nREADME mentions it.", "test_results": "3 passed"})
    ws = store.workspace(pid)
    before = git(ws, "rev-parse", "HEAD")
    res = build.run_builder(pid, threading.Event(), f"builder:{tid}", f"TICKET {tid}: Add subtraction", squash=True,
                            ref=("ticket", tid))
    assert git(ws, "rev-list", "--count", f"{before}..HEAD") == "1"
    assert git(ws, "log", "-1", "--format=%B") == (f"{tid}: Add subtraction\n\nAdds sub() to calc.py.\n"
                                                   f"README mentions it.\n\nTests: 3 passed\nAgent: builder:{tid}")
    assert set(res["report"]["files_changed"]) >= {"calc.py", "README.md"}


def test_plan_tasks_and_fixes_get_readable_subjects_too(project):
    pid, _ = project
    assert build.work_title(pid, "builder:T2", "T2: Parse the input\ndetails", None) == "T2: Parse the input"
    assert build.work_title(pid, "fixer:REQ-4", "Requirement REQ-4 FAILS verification", ("story", "REQ-4")) == \
        "Fix REQ-4"
    assert build.work_title(pid, "builder:TKT-9", "", ("ticket", "TKT-9")) == "builder:TKT-9"  # unknown ticket


def test_only_a_ticket_run_gets_the_finish_gate(project, monkeypatch):
    pid, tid = project
    gates = []
    fake_builder(monkeypatch, {"summary": "ok"}, gates)
    build.run_builder(pid, threading.Event(), f"builder:{tid}", f"TICKET {tid}: x", ref=("ticket", tid))
    build.run_builder(pid, threading.Event(), "fixer:REQ-1", "Requirement REQ-1 FAILS verification",
                      focus=["REQ-1"])
    assert callable(gates[0]) and gates[2] is None and gates[3] == (None, "")
    run_checks, listing = gates[1]
    assert "backup copies" in listing  # what the finish will check, for the worker's task
    monkeypatch.setattr(build.finish_gate, "check", lambda p, t, asked: {"passed": False, "text": t})
    passed, text = gates[0]()
    assert not passed and text.startswith("error: finish refused") and tid in text
    assert run_checks() == (False, tid)  # the same checks, without the refusal


def test_a_run_whose_finish_was_refused_says_what_still_failed(project, monkeypatch):
    pid, tid = project

    box = type("Box", (), {})()
    box.report, box.refused = {}, "error: finish refused: REQ-1 check: FAIL"
    monkeypatch.setattr(builder.Builder, "build", lambda self: (
        {"ok": False, "result": "step limit (60) reached"}, box))
    res = build.run_builder(pid, threading.Event(), f"builder:{tid}", f"TICKET {tid}: x", ref=("ticket", tid))
    assert res["refused"] == "error: finish refused: REQ-1 check: FAIL"
