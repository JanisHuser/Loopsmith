from app.project import headlines


def _req(rid, passed=None):
    return {"id": rid, "result": None if passed is None else {"passed": passed}}


def test_a_failing_requirement_and_a_blocking_question_come_first():
    p = {"status": "building", "lanes": {"F2": {}, "F5": {}},
         "requirements": [_req("REQ-1", True), _req("REQ-2", False)],
         "plan": {"features": [{"id": "F2", "requirements": ["REQ-2"]}]}, "tickets": [{"id": "TKT-9", "feature": "F5"}],
         "clarifications": [{"id": "CLR-1", "ref": "TKT-9", "by": "designer", "status": "open"}]}
    assert headlines.of(p) == {"lanes": 2, "lines": [
        {"tone": "bad", "by": "", "text": "REQ-2 failing in F2"},
        {"tone": "", "by": "designer", "text": "asks a question that blocks F5"}]}


def test_several_failures_are_one_line_and_the_reason_for_stopping_leads():
    p = {"status": "needs_attention", "phase_detail": "F2 stopped after 4 QA rounds",
         "requirements": [_req("REQ-1", False), _req("REQ-2", False), _req("REQ-3", False)]}
    assert [x["text"] for x in headlines.of(p)["lines"]] == ["F2 stopped after 4 QA rounds", "REQ-1 and 2 more failing"]


def test_a_quiet_project_says_what_comes_next():
    def line(**p):
        return headlines.of(p)["lines"][0]["text"]
    assert line(status="idle", requirements=[]) == "Describe the product in a chat"
    assert line(status="stopped", requirements=[_req("REQ-1")]) == "Start the loop when the stories are ready"
    assert line(status="done", requirements=[_req("REQ-1", True)]) == "Everything is verified"
    assert line(status="awaiting_approval", approval={"title": "Approve the plan"}) == "Approve the plan"
    assert headlines.of({"status": "planning"}) == {"lanes": 0, "lines": []}


def test_assumptions_do_not_count_as_questions():
    p = {"status": "building", "phase_detail": "Building F1",
         "clarifications": [{"id": "CLR-1", "ref": "US-1", "by": "builder", "status": "assumed"}]}
    assert headlines.of(p)["lines"] == [{"tone": "idle", "by": "", "text": "Building F1"}]
