import json

import pytest

from app.workspace import branches
from app.project import clarify, tickets
from app.agents.tools import ToolBox
from app.agents import briefs
from app.loop import verify

from ..gitrepo import commit, init


@pytest.fixture
def p():
    return {"name": "x", "requirements": [{"id": "REQ-1", "title": "Add", "acceptance_criteria": ["c"]}],
            "tickets": []}


def test_blocking_question_blocks_the_ticket_until_answered(p):
    t = tickets.add(p, "S1", "parse")
    tickets.take(p, "S1", "w")
    c = clarify.ask(p, "ticket", t["id"], "Which date format?", "builder:TKT-1")
    assert c["status"] == "open" and t["status"] == "blocked" and t["waiting_on"] == c["id"]
    assert clarify.ask(p, "ticket", t["id"], "again?", "w") is c  # one open question per ticket
    clarify.answer(p, c["id"], "ISO 8601")
    assert t["status"] == "ready" and not t["waiting_on"] and "A: ISO 8601" in t["description"]
    assert [d["kind"] for d in p["decisions"]] == ["clarification", "clarification"]
    with pytest.raises(RuntimeError):
        clarify.answer(p, c["id"], "again")


def test_assumption_does_not_block(p):
    t = tickets.add(p, "S1", "parse")
    c = clarify.ask(p, "ticket", t["id"], "Locale?", "w", assumption="en-US")
    assert c["status"] == "assumed" and t["status"] == "ready"
    assert clarify.pending(p) == [c] and p["decisions"][-1]["kind"] == "assumption"


def test_story_answer_is_added_to_the_story_and_reopens_review(p):
    p["requirements"][0]["passed_review"] = True
    c = clarify.ask(p, "story", "REQ-1", "Is 0 positive?", "reviewer:REQ-1")
    assert clarify.open_for(p, "story", "REQ-1") is c
    clarify.answer(p, c["id"], "no")
    r = p["requirements"][0]
    assert r["clarifications"] == [{"q": "Is 0 positive?", "a": "no"}] and r["passed_review"] is False
    assert "A: no" in clarify.story_lines(r) and "A: no" in briefs.req_brief(r)
    with pytest.raises(ValueError):
        clarify.answer(p, clarify.ask(p, "story", "REQ-1", "x?", "r")["id"], "  ")


def test_finish_report_and_verdict_outcomes(tmp_path):
    tb = ToolBox(tmp_path, "builder", ["finish", "submit_verdict"])
    tb.t_finish("did it", tests_run="pytest -q", known_limitations=["no floats", ""])
    assert tb.report == {"summary": "did it", "tests_run": ["pytest -q"], "test_results": "",
                         "known_limitations": ["no floats"], "open_issues": []}
    v = json.loads(tb.t_submit_verdict(False, "cannot run GUI", needs_review=True, missing="a display"))
    assert (v["outcome"], v["passed"], v["missing"]) == ("NEEDS_REVIEW", False, "a display")
    assert json.loads(tb.t_submit_verdict(True, "ok", needs_review=True))["outcome"] == "PASS"
    v = json.loads(tb.t_submit_verdict(False, "wrong", repro_steps=["run add 2 3", "prints 6"]))
    assert v["outcome"] == "FAIL" and v["repro_steps"] == ["run add 2 3", "prints 6"]


def test_what_nobody_can_check_needs_the_user_and_is_no_defect():
    nr = {"outcome": "NEEDS_REVIEW"}
    assert verify.outcome(False, None, nr) == "NEEDS_REVIEW"
    assert verify.outcome(False, {"passed": False}, nr) == "FAIL"  # a failing check is a defect
    assert verify.outcome(True, None, None) == "PASS"


def test_changed_files(tmp_path):
    init(tmp_path)
    base = commit(tmp_path, {"a.py": "1"}, "a")
    commit(tmp_path, {"b.py": "2", "a.py": "3"}, "b")
    assert sorted(branches.changed_files(tmp_path, base)) == ["a.py", "b.py"]
    assert branches.changed_files(tmp_path, "") == []


def test_withdraw_takes_an_open_request_off_the_users_list():
    p = {"requirements": [{"id": "REQ-1"}], "tickets": []}
    c = clarify.ask(p, "story", "REQ-1", "can't verify", "reviewer:REQ-1")
    clarify.withdraw(p, c["id"], "QA judged the story again")
    assert c["status"] == "withdrawn" and clarify.pending(p) == [] and clarify.open_for(p, "story", "REQ-1") is None
    assert clarify.withdraw(p, c["id"], "again")["answer"] == "QA judged the story again"


def test_a_corrected_assumption_opens_what_was_built_on_it_again():
    p = {"requirements": [], "plan": {"features": [{"id": "F1", "status": "done"}]}}
    t = tickets.add(p, "F1", "scale")
    c = clarify.ask(p, "ticket", t["id"], "Round up?", "builder", assumption="no")
    for status in ("in_progress", "review", "done"):
        tickets.set_status(p, t["id"], status, "builder")
    clarify.answer(p, c["id"], "yes, to whole grams")
    assert (t["status"], t["priority"], p["plan"]["features"][0]["status"]) == ("ready", "A", "active")
    assert "yes, to whole grams" in t["description"]
    assert clarify.decided(p) == "\n\nDecided by the user (holds everywhere):\n- Round up? → yes, to whole grams"
