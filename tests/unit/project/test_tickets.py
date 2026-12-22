import pytest

from app.domain.tickets import IllegalTransition
from app.project import board, ticket_failures, ticket_thread, tickets
from app.core import store


def project(**kw):
    return {"requirements": [{"id": "REQ-1", "title": "Add"}], "plan": {"features": [{"id": "F1", "status": "active"}]},
            **kw}


def statuses(p):
    return [t["status"] for t in p["tickets"]]


def test_a_ticket_goes_from_ready_over_a_worker_and_qa_to_done():
    p = project()
    t = tickets.add(p, "F1", " Add numbers ", "story", "sum", ["2 + 3 is 5", ""], ["REQ-1", "REQ-9"])
    assert (t["id"], t["status"], t["title"], t["acceptance"], t["requirements"]) == (
        "TKT-1", "ready", "Add numbers", ["2 + 3 is 5"], ["REQ-1"])
    assert tickets.take(p, "F1", "worker-F1")["assignee"] == "worker-F1" and tickets.take(p, "F1", "w") is None
    tickets.submit(p, "TKT-1", "builder:TKT-1", {"summary": "done", "files_changed": ["calc.py"]})
    tickets.qa_start(p, "TKT-1")
    assert tickets.qa_pass(p, "TKT-1", "QA")["status"] == "done" and tickets.unfinished(p, "F1") == []
    assert t["comments"][0]["text"].startswith("Report: done") and "calc.py" in t["comments"][0]["text"]


def test_a_change_the_table_does_not_hold_raises_and_leaves_the_ticket():
    p = project()
    tickets.add(p, "F1", "a")
    with pytest.raises(IllegalTransition, match="cannot go from ready to review"):
        tickets.submit(p, "TKT-1", "w")
    assert statuses(p) == ["ready"]


def test_priority_then_bugs_then_age_decide_and_a_failing_one_lets_the_others_go_first():
    p = project()
    for title, kind, prio in (("a", "task", "B"), ("b", "bug", "B"), ("c", "task", "A"), ("d", "task", "A")):
        tickets.add(p, "F1", title, kind, priority=prio)
    for _ in range(tickets.KEEPS_FAILING):
        ticket_failures.record_failure(p["tickets"][2], "run", "tests: FAIL")
    assert [t["title"] for t in tickets.ready(p, "F1")] == ["d", "b", "a", "c"]


def test_nothing_starts_while_a_ticket_waits_for_qa():
    p = project()
    tickets.add(p, "F1", "a"), tickets.add(p, "F1", "b")
    tickets.take(p, "F1", "w")
    tickets.submit(p, "TKT-1", "w")
    assert tickets.take(p, "F1", "w") is None
    with pytest.raises(ValueError, match="TKT-1 of the same story waits for QA"):
        tickets.hand_over(p, "TKT-2", "w")


def test_qa_sends_a_ticket_back_first_until_its_failures_in_a_row_are_used_up():
    p = project()
    t = tickets.add(p, "F1", "a")
    for n in range(1, 4):
        tickets.take(p, "F1", "w")
        tickets.submit(p, "TKT-1", "w")
        tickets.qa_start(p, "TKT-1")
        tickets.qa_fail(p, "TKT-1", ["wrong sum"], f"QA {n}", max_fails=2)
        assert t["status"] == ("ready" if n < 3 else "failed") and t["priority"] == "A"
    assert [c["kind"] for c in t["comments"]] == ["finding"] * 3 and t["reopens"] == 3


def test_a_ticket_out_of_its_budget_waits_for_the_user_who_gives_it_a_new_one():
    p = project()
    t = tickets.add(p, "F1", "a")
    for _ in range(3):
        tickets.take(p, "F1", "w")
        tickets.retry(p, "TKT-1", "w", "no result", max_retries=9, max_failures=3)
    assert t["status"] == "failed" and ticket_failures.failures_counted(t) == 3
    tickets.hand_over(p, "TKT-1", "w")
    assert t["status"] == "in_progress" and ticket_failures.failures_counted(t) == 0 and len(t["failures"]) == 3


def test_retries_end_in_failed_or_in_a_diagnosis_when_the_reason_repeats():
    p = project()
    t = tickets.add(p, "F1", "a")
    for _ in range(2):
        tickets.take(p, "F1", "w")
        tickets.retry(p, "TKT-1", "w", "FAILED tests/test_a.py::test_x", 1, supervise=True)
    assert t["status"] == "ready" and ticket_failures.stuck(t, 9) == ["tests/test_a.py::test_x"]
    ticket_failures.diagnosed(p, "TKT-1", "supervisor", "Diagnosis: the fixture", ["tests/test_a.py::test_x"])
    assert ticket_thread.latest_diagnosis(t) and ticket_failures.following_diagnosis(t)
    assert ticket_failures.diagnosed_before(t, ["tests/test_a.py::test_x"])
    for _ in range(ticket_failures.DIAGNOSED_RUNS):
        tickets.take(p, "F1", "w")
        tickets.retry(p, "TKT-1", "w", "something else", 1)
    assert t["status"] == "failed"


def test_a_stop_brings_tickets_back_and_qa_follows_where_the_worker_had_finished():
    p = project()
    tickets.add(p, "F1", "a")
    tickets.take(p, "F1", "w")
    tickets.submit(p, "TKT-1", "w")
    tickets.add(p, "F1", "b")
    tickets.set_status(p, "TKT-2", "in_progress", "w")
    assert tickets.requeue_orphans(p, "F1") == ["TKT-1", "TKT-2"] and statuses(p) == ["ready", "ready"]
    tickets.take(p, "F1", "w")
    assert tickets.qa_resume(p, "TKT-1")["status"] == "review" and tickets.qa_resume(p, "TKT-2") is None


def test_what_the_gates_find_goes_back_to_its_tickets_or_becomes_one_bug():
    p = project()
    t = tickets.add(p, "F1", "add", "story", requirements=["REQ-1"])
    t["status"] = "done"
    found = {"REQ-1": "REQ-1 check: FAIL", "gate:run": "the app does not start"}
    assert tickets.feature_findings(p, "F1", found, {"REQ-1": ["REQ-1"]}, "round 1") == ["TKT-1", "TKT-2"]
    bug = p["tickets"][1]
    assert (bug["type"], bug["key"], bug["priority"], t["status"]) == ("bug", "gate:run", "A", "ready")
    assert tickets.feature_findings(p, "F1", {"gate:run": "still not"}, {}, "round 2") == ["TKT-2"]
    assert len(p["tickets"]) == 2 and bug["description"] == "still not"
    assert tickets.settle_verified(p, "F1", {"gate:run"}, "round 3") == ["TKT-2"] and bug["status"] == "done"


def test_a_story_that_ends_or_goes_on():
    p = project()
    tickets.add(p, "F1", "a"), tickets.add(p, "F1", "b")
    assert tickets.close_feature(p, "F1") == ["TKT-1", "TKT-2"] == tickets.needing_rework(p, "F1")
    assert tickets.reopen_failed(p, "F1", "continued") == ["TKT-1", "TKT-2"] and statuses(p) == ["ready"] * 2
    p["tickets"][0].update(status="failed", key="gate:run")
    assert tickets.revive(p, "gate:run", "the command was corrected") == ["TKT-1"]


def test_only_a_waiting_ticket_is_edited():
    p = project()
    t = tickets.add(p, "F1", "a")
    tickets.edit(p, "TKT-1", "user", title="b", priority="A")
    assert (t["title"], t["priority"]) == ("b", "A") and t["history"][-1]["note"] == "edited: title, priority"
    for bad, why in (({"title": " "}, "needs a title"), ({"priority": "Z"}, "unknown priority")):
        with pytest.raises(ValueError, match=why):
            tickets.edit(p, "TKT-1", "user", **bad)
    tickets.take(p, "F1", "w")
    with pytest.raises(ValueError, match="leave a remark"):
        tickets.edit(p, "TKT-1", "user", title="c")


def test_the_users_remark_leads_the_next_run_also_when_one_was_in_flight():
    p = project()
    t = tickets.add(p, "F1", "a")
    clock = iter(range(1, 50))

    def hist(status):
        t["history"].append({"t": next(clock), "status": status, "by": "w", "note": ""})
    t["history"] = []
    hist("in_progress")
    ticket_thread.comment(p, "TKT-1", "user", "use grams")["t"] = next(clock)
    ticket_thread.comment(p, "TKT-1", "w", "Checkpoint:\nnext: tests", kind="checkpoint")["t"] = next(clock)
    hist("ready")
    hist("in_progress")
    assert ticket_thread.latest_remark(t) == "use grams"
    hist("ready")
    hist("in_progress")
    assert ticket_thread.latest_remark(t) == "" and ticket_thread.latest_checkpoint(t) == "next: tests"


def test_what_agents_read():
    p = project()
    t = tickets.add(p, "F1", "Add", "story", "sum", ["2 + 3 is 5"], ["REQ-1"])
    text = ticket_thread.brief(t, p)
    assert "TICKET TKT-1 (story, priority B): Add" in text
    assert "Requirements: REQ-1 Add" in text and "- 2 + 3 is 5" in text
    for n in range(2):
        ticket_thread.comment(p, "TKT-1", "qa", f"finding {n} " + "x" * 300, kind="finding")
    shown = ticket_thread.thread_text(t)
    assert "(replaced by [2])" in shown and shown.count("x" * 300) == 1
    assert "read_task" in ticket_thread.pointer(t) and tickets.listing(p, "F1") == "TKT-1 [ready] story: Add (REQ-1)"
    with pytest.raises(ValueError, match="empty comment"):
        ticket_thread.comment(p, "TKT-1", "user", " ")


def test_the_user_edits_tickets_in_one_step(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("calc", "")["id"]
    with pytest.raises(ValueError, match="no story is in work"):
        board.add_ticket(pid, "a")
    store.update(pid, plan={"features": [{"id": "F1", "goal": "g", "status": "active"}], "stack": "", "contract": ""})
    assert board.add_ticket(pid, "a")["tickets"][0]["priority"] == "A"
    assert board.edit_ticket(pid, "TKT-1", title="b")["tickets"][0]["title"] == "b"
    assert board.comment(pid, "TKT-1", "use grams")["tickets"][0]["comments"][0]["by"] == "user"
    for bad in (lambda: board.add_ticket(pid, " "), lambda: board.add_ticket(pid, "x", feature="F9"),
                lambda: board.comment(pid, "TKT-7", "x")):
        with pytest.raises(ValueError):
            bad()
