import json

import pytest

from app.agents import base
from app.agents.qa import TicketQA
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


def test_no_verdict_is_a_fail(project, monkeypatch):
    monkeypatch.setattr(base, "run_agent", lambda *a, **k: {"tool": None, "result": "step limit"})
    v = TicketQA(project, "TKT-1", []).verdict()
    assert v["passed"] is False and "did not reach a verdict" in v["evidence"]
    with pytest.raises(KeyError):
        TicketQA(project, "TKT-9", []).verdict()
