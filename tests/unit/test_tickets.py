import pytest

from app import tickets


@pytest.fixture
def p():
    return {"requirements": [{"id": "REQ-1"}, {"id": "REQ-2"}], "tickets": []}


def states(p):
    return {t["id"]: t["status"] for t in p["tickets"]}


def test_add_numbers_and_cleans_tickets(p):
    a = tickets.add(p, "S1", " Parse input ", "story", "d", ["works", " "], ["REQ-1", "REQ-9"])
    b = tickets.add(p, "S1", "Wire CLI", "weird", depends_on=[a["id"], "TKT-99"])
    assert (a["id"], b["id"]) == ("TKT-1", "TKT-2")
    assert a["title"] == "Parse input" and a["acceptance"] == ["works"] and a["requirements"] == ["REQ-1"]
    assert b["type"] == "task" and b["depends_on"] == ["TKT-1"] and b["status"] == "backlog"


def test_lifecycle_backlog_to_review(p):
    a = tickets.add(p, "S1", "a")
    b = tickets.add(p, "S1", "b", depends_on=[a["id"]])
    assert tickets.take(p, "S1", "worker-1")["id"] == a["id"]
    assert states(p) == {"TKT-1": "assigned", "TKT-2": "backlog"}
    assert tickets.take(p, "S1", "worker-2") is None  # b waits for a; a is being worked on
    tickets.set_status(p, a["id"], "in_progress", "worker-1")
    tickets.submit(p, a["id"], "worker-1", {"summary": "did a"})
    assert a["report"] == {"summary": "did a"} and a["assignee"] == "worker-1"
    assert tickets.take(p, "S1", "worker-1")["id"] == b["id"]  # a delivered -> b ready
    assert [h["status"] for h in a["history"]] == ["backlog", "ready", "assigned", "in_progress", "review"]


def test_bugs_are_taken_first(p):
    tickets.add(p, "S1", "a")
    bug = tickets.file_bug(p, "S1", "REQ-1", "REQ-1 fails", "x", ["REQ-1"], 1)
    assert bug["status"] == "ready" and tickets.take(p, "S1", "w")["id"] == bug["id"]


def test_waiting_dependencies_never_deadlock(p):
    a = tickets.add(p, "S1", "a")
    b = tickets.add(p, "S1", "b", depends_on=[a["id"]])
    a["depends_on"] = [b["id"]]  # a cycle the planner should not produce
    assert tickets.take(p, "S1", "w")["id"] == a["id"]
    assert a["history"][-2]["note"] == "dependencies not delivered; taken anyway"


def test_failed_dependency_blocks(p):
    a = tickets.add(p, "S1", "a")
    b = tickets.add(p, "S1", "b", depends_on=[a["id"]])
    tickets.set_status(p, a["id"], "failed", "sm")
    assert tickets.take(p, "S1", "w") is None and b["status"] == "blocked"


def test_retry_then_fail(p):
    a = tickets.add(p, "S1", "a")
    tickets.take(p, "S1", "w")
    assert tickets.retry(p, a["id"], "w", "step limit", 1)["status"] == "ready"
    tickets.take(p, "S1", "w")
    assert tickets.retry(p, a["id"], "w", "step limit", 1)["status"] == "failed"
    assert a["attempts"] == 2 and "gave up after 2 attempts" in a["history"][-1]["note"]


def test_qa_per_story_pass_fail_rework_and_bugs(p):
    s1 = tickets.add(p, "S1", "story 1", "story", requirements=["REQ-1"])
    s2 = tickets.add(p, "S1", "story 2", "story", requirements=["REQ-2"])
    chore = tickets.add(p, "S1", "setup", "chore")
    for t in (s1, s2, chore):
        tickets.take(p, "S1", "w")
        tickets.submit(p, t["id"], "w")
    assert tickets.to_qa(p, "S1") == [s1["id"], s2["id"], chore["id"]]
    tickets.apply_qa(p, "S1", passed={"REQ-1"}, failed={"REQ-2"}, gates_ok=True, round_no=1)
    bug = tickets.file_bug(p, "S1", "REQ-2", "REQ-2 fails QA", "defect", ["REQ-2"], 1)
    assert states(p) == {s1["id"]: "done", s2["id"]: "rework", chore["id"]: "done", bug["id"]: "ready"}
    tickets.set_status(p, bug["id"], "qa", "fixer")  # fix delivered
    tickets.apply_qa(p, "S1", passed=set(), failed={"REQ-2"}, gates_ok=True, round_no=2)
    again = tickets.file_bug(p, "S1", "REQ-2", "REQ-2 fails QA", "defect 2", ["REQ-2"], 2)
    assert again is bug and bug["status"] == "ready" and bug["description"] == "defect 2"
    tickets.set_status(p, bug["id"], "qa", "fixer")
    tickets.apply_qa(p, "S1", passed={"REQ-1", "REQ-2"}, failed=set(), gates_ok=True, round_no=3)
    assert set(states(p).values()) == {"done"}


def test_tickets_without_story_wait_for_the_gates(p):
    chore = tickets.add(p, "S0", "skeleton", "task")
    tickets.take(p, "S0", "w")
    tickets.submit(p, chore["id"], "w")
    tickets.to_qa(p, "S0")
    gate_bug = tickets.file_bug(p, "S0", "gate:tests", "tests fail", "x", [], 1)
    tickets.apply_qa(p, "S0", set(), {"gate:tests"}, gates_ok=False, round_no=1)
    assert (chore["status"], gate_bug["status"]) == ("qa", "ready")
    tickets.set_status(p, gate_bug["id"], "qa", "fixer")
    tickets.apply_qa(p, "S0", set(), set(), gates_ok=True, round_no=2)
    assert (chore["status"], gate_bug["status"]) == ("done", "done")


def test_close_sprint_fails_what_is_not_done(p):
    a, b = tickets.add(p, "S1", "a"), tickets.add(p, "S1", "b")
    tickets.set_status(p, a["id"], "done", "qa")
    assert tickets.close_sprint(p, "S1") == [b["id"]]
    assert b["status"] == "failed" and b["history"][-1]["note"] == "sprint ended in backlog"


def test_set_status_rejects_unknown(p):
    a = tickets.add(p, "S1", "a")
    with pytest.raises(ValueError):
        tickets.set_status(p, a["id"], "nope", "x")
    with pytest.raises(KeyError):
        tickets.set_status(p, "TKT-9", "done", "x")


def test_brief_and_listing(p):
    a = tickets.add(p, "S1", "Parse", "story", "Write parse()", ["parses 1+2"], ["REQ-1"])
    tickets.add(p, "S1", "CLI", depends_on=[a["id"]])
    assert tickets.brief(a) == ("TICKET TKT-1 (story): Parse\n\nWrite parse()\n\nDone when:\n- parses 1+2\n\n"
                                "User stories: REQ-1")
    assert tickets.listing(p, "S1").splitlines() == ["TKT-1 [backlog] story: Parse (REQ-1)",
                                                     "TKT-2 [backlog] task: CLI after TKT-1"]
    assert tickets.listing(p, "S9") == "(none)"


def test_ticket_story_must_exist(p):
    p["stories"] = [{"id": "US-1"}]
    assert tickets.add(p, "S1", "a", story="US-1")["story"] == "US-1"
    assert tickets.add(p, "S1", "b", story="US-9")["story"] == ""


def test_orphaned_tickets_go_back_to_ready(p):
    a, b, c = tickets.add(p, "S1", "a"), tickets.add(p, "S1", "b"), tickets.add(p, "S1", "c")
    tickets.take(p, "S1", "w")                       # a: assigned
    tickets.set_status(p, b["id"], "in_progress", "w")
    tickets.set_status(p, c["id"], "done", "qa")
    assert tickets.requeue_orphans(p, "S1") == [a["id"], b["id"]]
    assert (a["status"], b["status"], c["status"]) == ("ready", "ready", "done")
    assert b["history"][-1]["note"] == "worker stopped; taken again"
