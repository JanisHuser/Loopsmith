import json

import pytest

from app.agents import base
from app.agents.qa import TicketQA
from app.agents.reviewer import Reviewer
from app.core import store
from app.project import tickets


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("calc", "a calculator")
    p["plan"] = {"stack": "py", "contract": "calc.py", "tasks": []}
    tickets.add(p, "F1", "Add", "story", "a+b", ["2+3 is 5"])
    store.save(p)
    return p["id"]


def test_the_ticket_qa_agent_judges_one_ticket_read_only(project, monkeypatch):
    seen = {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(role=role, system=system, task=task, tools=set(tb.names), terminal=kw["terminal"])
        assert tb.execute("read_task", {})[0].startswith("TICKET TKT-1")
        assert tb.execute("write_file", {"path": "x.py", "content": "x"})[0].startswith("error: unknown tool")
        return {"tool": "submit_verdict", "result": json.dumps({"passed": False, "evidence": "sub adds",
                                                                "fix_instructions": "use a - b"})}

    monkeypatch.setattr(base, "run_agent", agent)
    verdict = TicketQA(project, "TKT-1", ["calc.py"], "tests: PASS").verdict()
    assert verdict == {"passed": False, "evidence": "sub adds", "fix_instructions": "use a - b"}
    assert seen["role"] == "qa:TKT-1" and seen["terminal"] == "submit_verdict"
    assert "ticket QA engineer" in seen["system"] and "independent QA engineer" not in seen["system"]
    assert "- calc.py" in seen["task"] and "tests: PASS" in seen["task"]
    assert {"read_task", "read_comments"} <= seen["tools"] and "write_comment" not in seen["tools"]


def test_without_a_verdict_it_runs_once_more_and_then_the_user_decides(project, monkeypatch):
    boxes = []
    monkeypatch.setattr(base, "run_agent", lambda *a, **k: boxes.append(a[4]) or {"tool": None, "result": "step limit"})
    v = TicketQA(project, "TKT-1", []).verdict()
    assert v["passed"] is False and "did not reach a verdict" in v["evidence"]
    assert v["no_verdict"] and v["outcome"] == "NEEDS_REVIEW" and "no verdict in 2 runs" in v["missing"]
    assert len(boxes) == 2 and boxes[0] is not boxes[1]
    with pytest.raises(KeyError):
        TicketQA(project, "TKT-9", []).verdict()


def test_the_second_run_may_still_decide(project, monkeypatch):
    ends = [{"tool": None, "result": "step limit"}, {"tool": "submit_verdict", "result": '{"passed": true}'}]
    monkeypatch.setattr(base, "run_agent", lambda *a, **k: ends.pop(0))
    assert TicketQA(project, "TKT-1", []).verdict() == {"passed": True} and ends == []


def test_other_features_are_out_of_scope_for_the_judges(project):
    def features(p):
        p["plan"]["features"] = [
            {"id": "F0", "goal": "skeleton", "requirements": [], "status": "done"},
            {"id": "F1", "goal": "recipes", "requirements": ["REQ-1"], "status": "active"},
            {"id": "F4", "goal": "vendors", "requirements": ["REQ-4"], "status": "todo"}]
    store.mutate(project, features)
    req = {"id": "REQ-1", "title": "recipes", "description": "", "acceptance_criteria": [], "priority": "must"}
    for task in (TicketQA(project, "TKT-1", []).task(), Reviewer(project, req, "").task()):
        assert "- F4: vendors (REQ-4)" in task and "- F1:" not in task and "- F0:" not in task


def test_the_reviewer_is_told_which_finished_tickets_built_the_requirement(project):
    req = {"id": "REQ-1", "title": "recipes", "description": "", "acceptance_criteria": [], "priority": "must",
           "verification": "review"}

    def built(p):
        p["requirements"] = [req]
        p["plan"]["features"] = [{"id": "F1", "goal": "g", "requirements": ["REQ-1"], "status": "active"}]
        done = tickets.add(p, "F1", "Search", requirements=["REQ-1"])
        tickets.set_status(p, done["id"], "done", "qa")
        tickets.add(p, "F1", "Not built yet", requirements=["REQ-1"])
    store.mutate(project, built)
    reviewer = Reviewer(project, req, "")
    assert "TICKETS THAT BUILT IT:\n- TKT-2: Search" in reviewer.task() and "Not built yet" not in reviewer.task()
    verdict = json.loads(reviewer.toolbox.t_submit_verdict(False, "e", tickets="TKT-2, tkt, TKT-2"))
    assert verdict["tickets"] == ["TKT-2"]


def test_a_judge_that_types_an_acceptance_check_gets_qas_run_of_it(project, monkeypatch):
    """The recipe manager's vendor bug passed its gate with all 14 criteria of REQ-4. Its judge ran the test by hand
    in a sandbox with no app running, read "connection refused" and sent the ticket back."""
    from app.loop import finish_gate
    asked = []
    monkeypatch.setattr(finish_gate, "by_hand",
                        lambda pid, tid, cmd: (asked.append((tid, cmd)), "REQ-1 check: PASS")[1])
    cmd = "cd /workspace && python -m pytest .loopsmith/acceptance/test_req_1.py::test_REQ_1_1 -v"
    req = {"id": "REQ-1", "title": "recipes", "description": "", "acceptance_criteria": [], "priority": "must",
           "verification": "review"}
    for judge, tid in ((TicketQA(project, "TKT-1", []), "TKT-1"), (Reviewer(project, req, ""), "")):
        out = judge.toolbox.execute("run_command", {"command": cmd})[0]
        assert out.endswith("REQ-1 check: PASS") and "Not run as typed" in out and asked[-1] == (tid, cmd)
