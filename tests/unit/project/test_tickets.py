import json
import re
import pytest

from app.domain import budgets, ladder
from app.project import ticket_failures, ticket_thread, tickets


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


def test_set_parent_refuses_cycles_and_unknown_tickets(p):
    a, b = tickets.add(p, "S1", "a"), tickets.add(p, "S1", "b")
    c = tickets.add(p, "S1", "c", parent=b["id"])
    tickets.set_parent(p, b["id"], a["id"])
    assert [x["id"] for x in tickets.ancestors(p, c["id"])] == [b["id"], a["id"]]
    assert [x["id"] for x in tickets.descendants(p, a["id"])] == [b["id"], c["id"]]
    assert b["history"][-1]["note"] == f"moved under {a['id']}"
    for bad in (c["id"], a["id"]):
        with pytest.raises(ValueError):
            tickets.set_parent(p, a["id"], bad)
    with pytest.raises(ValueError):
        tickets.set_parent(p, a["id"], "TKT-99")
    tickets.set_parent(p, b["id"], "")
    assert b["parent"] == "" and tickets.depth(p, c["id"]) == 1
    assert tickets.add(p, "S1", "d", parent="TKT-99")["parent"] == ""


def test_links(p):
    a, b = tickets.add(p, "S1", "a"), tickets.add(p, "S1", "b")
    tickets.link(p, a["id"], "relates_to", b["id"])
    tickets.link(p, a["id"], "relates_to", b["id"])  # no duplicates
    assert a["links"] == [{"type": "relates_to", "ticket": b["id"]}]
    for kind, other in (("blocks", b["id"]), ("relates_to", a["id"]), ("relates_to", "TKT-9")):
        with pytest.raises(ValueError):
            tickets.link(p, a["id"], kind, other)
    tickets.unlink(p, a["id"], "relates_to", b["id"])
    assert a["links"] == []


def test_comments(p):
    a = tickets.add(p, "S1", "a")
    c = ticket_thread.comment(p, a["id"], "user", "  please use Decimal ")
    ticket_thread.comment(p, a["id"], "builder:TKT-1", "done, see calc.py")
    assert (c["id"], c["text"]) == (1, "please use Decimal") and len(a["comments"]) == 2
    with pytest.raises(ValueError):
        ticket_thread.comment(p, a["id"], "user", "  ")
    with pytest.raises(KeyError):
        ticket_thread.comment(p, "TKT-9", "user", "x")
    for i in range(22):
        ticket_thread.comment(p, a["id"], "user", f"n{i}")
    text = ticket_thread.thread_text(a)
    assert text.startswith("COMMENTS ON TKT-1 (oldest first; ") and text.splitlines()[1:3] == [
        "(4 earlier comment(s) not shown)", "[5] user: n2"]
    assert "Comments: 24 — read them with read_comments." in ticket_thread.brief(a)


def test_the_latest_checkpoint_of_a_ticket(p):
    a = tickets.add(p, "S1", "a")
    assert ticket_thread.latest_checkpoint(a) == ""
    ticket_thread.comment(p, a["id"], "builder:TKT-1", "Checkpoint:\nNext steps:\n1. old", kind="checkpoint")
    ticket_thread.comment(p, a["id"], "builder:TKT-1", "Checkpoint:\nNext steps:\n1. new", kind="checkpoint")
    ticket_thread.comment(p, a["id"], "qa", "QA: FAIL", kind="finding")
    assert ticket_thread.latest_checkpoint(a) == "Next steps:\n1. new"
    ticket_failures.diagnosed(p, a["id"], "supervisor", "Diagnosis (code): do something else")
    assert ticket_thread.latest_checkpoint(a) == ""  # its next steps did not work


def test_migrate_moves_old_reports_and_findings_into_the_thread(p):
    p["tickets"] = [{"id": "TKT-1", "status": "reopened", "assignee": "builder:TKT-1",
                     "report": {"summary": "built it", "files_changed": ["calc.py"]},
                     "findings": [{"t": 30.0, "round": 1, "key": "REQ-1", "text": "exit 1"}],
                     "comments": [{"id": 1, "t": 10.0, "by": "user", "text": "use Decimal"}],
                     "history": [{"t": 20.0, "status": "review", "by": "builder:TKT-1"}]}]
    tickets.migrate(p)
    t = p["tickets"][0]
    assert "report" not in t and "findings" not in t
    assert [(c["id"], c["by"], c.get("kind", "")) for c in t["comments"]] == [
        (1, "user", ""), (2, "builder:TKT-1", "report"), (3, "qa", "finding")]
    assert t["comments"][1]["text"] == "Report: built it\n\nFiles changed:\n- calc.py" and t["comments"][1]["t"] == 20.0
    assert t["comments"][2]["text"] == "QA round 1: REQ-1 FAILS.\nexit 1"
    tickets.migrate(p)  # nothing left to move
    assert len(t["comments"]) == 3


def test_set_status_rejects_unknown(p):
    a = tickets.add(p, "S1", "a")
    with pytest.raises(ValueError):
        tickets.set_status(p, a["id"], "nope", "x")
    with pytest.raises(KeyError):
        tickets.set_status(p, "TKT-9", "done", "x")


def test_ticket_story_must_exist(p):
    p["stories"] = [{"id": "US-1"}]
    assert tickets.add(p, "S1", "a", story="US-1")["story"] == "US-1"
    assert tickets.add(p, "S1", "b", story="US-9")["story"] == ""


def test_edit_changes_only_what_differs(p):
    a = tickets.add(p, "S1", "Parse", "task", "old", ["works"])
    tickets.edit(p, a["id"], "user", title=" Parse input ", description="old", acceptance=["works", " ", "fast"],
                 kind="story")
    assert (a["title"], a["type"], a["acceptance"]) == ("Parse input", "story", ["works", "fast"])
    assert a["history"][-1]["note"] == "edited: title, acceptance, type"
    n = len(a["history"])
    tickets.edit(p, a["id"], "user", title="Parse input")
    assert len(a["history"]) == n  # nothing changed, nothing noted
    for bad in ({"title": " "}, {"kind": "epic"}):
        with pytest.raises(ValueError):
            tickets.edit(p, a["id"], "user", **bad)


def test_lifecycle_backlog_to_done_through_qa(p):
    a = tickets.add(p, "S1", "a")
    b = tickets.add(p, "S1", "b", depends_on=[a["id"]])
    assert tickets.take(p, "S1", "worker-1")["id"] == a["id"]
    assert states(p) == {"TKT-1": "assigned", "TKT-2": "backlog"}
    assert tickets.take(p, "S1", "worker-2") is None  # b waits for a; a is being worked on
    tickets.set_status(p, a["id"], "in_progress", "worker-1")
    tickets.submit(p, a["id"], "worker-1", {"summary": "did a", "tests_run": ["pytest -q"]})
    assert "report" not in a and a["assignee"] == "worker-1"
    assert a["comments"][-1] == {"id": 1, "t": a["comments"][-1]["t"], "by": "worker-1",
                                 "text": "Report: did a\n\nTests run:\n- pytest -q", "kind": "report"}
    assert tickets.take(p, "S1", "worker-1") is None  # a waits for QA: the feature is locked, b is not met yet
    tickets.qa_start(p, a["id"])
    assert tickets.take(p, "S1", "worker-1") is None
    tickets.qa_pass(p, a["id"], "QA of TKT-1")
    assert tickets.take(p, "S1", "worker-1")["id"] == b["id"]  # a done -> b ready
    assert [h["status"] for h in a["history"]] == ["backlog", "ready", "assigned", "in_progress", "review", "qa",
                                                   "done"]


def test_a_ticket_is_never_started_before_its_dependencies_are_done(p):
    a = tickets.add(p, "S1", "a")
    b = tickets.add(p, "S1", "b", depends_on=[a["id"]])
    tickets.set_status(p, a["id"], "assigned", "w")
    tickets.set_status(p, a["id"], "review", "w")
    tickets.qa_start(p, a["id"])
    tickets.qa_fail(p, a["id"], ["broken"], "QA of TKT-1")
    a["depends_on"] = [b["id"]]  # a cycle the planner should not produce: nothing is taken
    assert tickets.take(p, "S1", "w") is None and states(p) == {"TKT-1": "blocked", "TKT-2": "blocked"}
    assert [t["id"] for t in tickets.waiting(p, "S1")] == ["TKT-1", "TKT-2"]


def test_a_sub_task_waits_for_what_its_parent_depends_on(p):
    first = tickets.add(p, "S1", "first")
    top = tickets.add(p, "S1", "top", depends_on=[first["id"]])
    kid = tickets.add(p, "S1", "kid", parent=top["id"])
    assert tickets.inherited_deps(p, kid) == [first["id"]]
    assert tickets.take(p, "S1", "w")["id"] == first["id"]
    tickets.submit(p, first["id"], "w")
    tickets.set_status(p, first["id"], "done", "qa")
    assert tickets.take(p, "S1", "w")["id"] == kid["id"]


def test_dependencies_keep_only_direct_ones_and_refuse_cycles(p):
    a = tickets.add(p, "S1", "a")
    b = tickets.add(p, "S1", "b", depends_on=[a["id"]])
    c = tickets.add(p, "S1", "c", depends_on=[a["id"], b["id"], b["id"]])
    assert c["depends_on"] == [b["id"]]  # a comes through b
    tickets.set_depends(p, c["id"], ["tkt-1", "TKT-2"])
    assert c["depends_on"] == [b["id"]] and c["history"][-1]["note"] != "no dependencies"
    with pytest.raises(ValueError, match="cycle"):
        tickets.set_depends(p, a["id"], [c["id"]])
    with pytest.raises(ValueError, match="unknown"):
        tickets.set_depends(p, a["id"], ["TKT-99"])
    tickets.set_depends(p, c["id"], [])
    assert c["depends_on"] == [] and c["history"][-1]["note"] == "no dependencies"


def test_qa_failure_comments_and_sends_the_ticket_back_with_priority_a(p):
    a = tickets.add(p, "S1", "a")
    b = tickets.add(p, "S1", "b")
    tickets.take(p, "S1", "w")
    tickets.submit(p, a["id"], "w")
    tickets.qa_start(p, a["id"])
    tickets.qa_fail(p, a["id"], ["REQ-1 FAILS: exit 1", "missing test"], "QA of TKT-1")
    assert (a["status"], a["priority"], a["reopens"]) == ("ready", "A", 1)
    assert [(c["by"], c["kind"]) for c in a["comments"] if c.get("kind") == "finding"] == [("qa", "finding")] * 2
    assert a["comments"][-1]["text"] == "QA (QA of TKT-1): FAIL.\nmissing test"
    assert a["history"][-2]["note"] == "FAIL (QA of TKT-1): back to the backlog with priority A"
    tickets.set_status(p, b["id"], "ready", "sm")
    assert tickets.take(p, "S1", "w")["id"] == a["id"]  # priority A first


def test_too_many_qa_failures_fail_the_ticket(p):
    a = tickets.add(p, "S1", "a")
    for _ in range(3):
        tickets.qa_fail(p, a["id"], ["x"], "QA", max_fails=2)
    assert a["status"] == "failed" and a["qa_fails"] == 3
    b = tickets.add(p, "S1", "b")
    tickets.qa_fail(p, b["id"], ["x"], "QA")
    tickets.qa_pass(p, b["id"], "QA")
    assert b["qa_fails"] == 0 and b["status"] == "done"


def test_containers_follow_their_children_through_qa(p):
    top = tickets.add(p, "S1", "top", "story")
    a = tickets.add(p, "S1", "a", parent=top["id"])
    b = tickets.add(p, "S1", "b", "bug", parent=a["id"])  # any type can be a parent, at any depth
    assert tickets.take(p, "S1", "w")["id"] == b["id"]
    tickets.set_status(p, b["id"], "in_progress", "w")
    tickets.refresh(p, "S1")
    assert (top["status"], a["status"]) == ("in_progress", "in_progress")
    tickets.submit(p, b["id"], "w")
    tickets.refresh(p, "S1")
    assert (top["status"], a["status"]) == ("review", "review")
    tickets.qa_pass(p, b["id"], "QA")
    assert (top["status"], a["status"]) == ("done", "done")
    tickets.qa_fail(p, b["id"], ["regressed"], "F1 QA round 1")
    assert (top["status"], a["status"], b["status"]) == ("in_progress", "in_progress", "ready")


def test_feature_findings_send_done_owners_back_and_file_bugs_for_the_rest(p):
    old = tickets.add(p, "S1", "story 1", "story", requirements=["REQ-1"])
    tickets.set_status(p, old["id"], "done", "qa")
    parent = tickets.add(p, "S2", "story 2", "story", requirements=["REQ-2"])
    leaf = tickets.add(p, "S2", "api", parent=parent["id"])
    tickets.set_status(p, leaf["id"], "done", "qa")
    tickets.refresh(p, "S2")
    assert [t["id"] for t in tickets.owners(p, "S2", "REQ-2")] == [leaf["id"]]  # the leaf does the work
    out = tickets.feature_findings(p, "S2", {"REQ-2": "exit 1", "REQ-1": "regressed", "gate:tests": "2 fail"},
                                   {"REQ-1": ["REQ-1"], "REQ-2": ["REQ-2"]}, "S2 QA round 1")
    bugs = [t for t in p["tickets"] if t["type"] == "bug"]
    assert out == [bugs[0]["id"], leaf["id"], bugs[1]["id"]]
    assert (leaf["status"], leaf["priority"]) == ("ready", "A") and parent["status"] == "in_progress"
    assert [(b["key"], b["priority"], b["status"]) for b in bugs] == [("REQ-1", "A", "ready"),
                                                                      ("gate:tests", "A", "ready")]
    assert bugs[0]["links"] == [{"type": "regression_of", "ticket": old["id"]}]
    assert bugs[1]["comments"][0]["text"] == "QA (S2 QA round 1): FAIL.\n2 fail"
    tickets.set_status(p, bugs[1]["id"], "done", "qa")  # fixed, then fails again: the same bug comes back
    again = tickets.file_bug(p, "S2", "gate:tests", "tests fail", "still", [], "S2 QA round 2")
    assert again is bugs[1] and (again["status"], again["reopens"]) == ("ready", 1)


def test_a_failure_of_a_ticket_still_being_built_waits(p):
    tickets.add(p, "S1", "a", requirements=["REQ-1"])
    assert tickets.feature_findings(p, "S1", {"REQ-1": "x"}, {}, "r1") == [] and len(p["tickets"]) == 1


def test_migrate_old_tickets(p):
    p["tickets"] = [{"id": "TKT-1", "status": "rework"}]
    tickets.migrate(p)
    assert p["tickets"][0] == {"id": "TKT-1", "status": "backlog", "parent": "", "links": [],
                               "reopens": 0, "comments": [], "priority": "A", "story": ""}


def test_close_feature_fails_what_is_not_done(p):
    a, b = tickets.add(p, "S1", "a"), tickets.add(p, "S1", "b")
    tickets.set_status(p, a["id"], "done", "qa")
    assert tickets.close_feature(p, "S1") == [b["id"]]
    assert b["status"] == "failed" and b["history"][-1]["note"] == "feature ended in backlog"


def test_brief_and_listing(p):
    a = tickets.add(p, "S1", "Parse", "story", "Write parse()", ["parses 1+2"], ["REQ-1"])
    b = tickets.add(p, "S1", "CLI", depends_on=[a["id"]], priority="A")
    assert ticket_thread.brief(a) == ("TICKET TKT-1 (story, priority B): Parse\n\nWrite parse()\n\nDone when:\n"
                                "- parses 1+2\n\nRequirements: REQ-1\n\nComments: none yet.")
    assert "Depends on: TKT-1 [backlog]" in ticket_thread.brief(b, p)
    assert tickets.listing(p, "S1").splitlines() == ["TKT-1 [backlog] story: Parse (REQ-1)",
                                                     "TKT-2 [backlog prio A] task: CLI after TKT-1"]
    assert tickets.listing(p, "S9") == "(none)"


def test_a_leaf_keeps_its_spec_and_brief_shows_it(p):
    old = tickets.add(p, "S1", "Old")
    assert (old["criteria"], old["files"], old["interface"], old["done_when"]) == ([], [], "", [])
    assert "Criteria" not in ticket_thread.brief(old) and "Files" not in ticket_thread.brief(old)
    del old["criteria"], old["files"], old["interface"], old["done_when"]  # a ticket from before the spec
    assert ticket_thread.brief(old).startswith("TICKET TKT-1")
    t = tickets.add(p, "S1", "Add", criteria=["REQ-1.1", " ", "REQ-1.1"], files=["calc.py"],
                    interface=" add(a: int, b: int) -> int ", done_when=["tests/test_calc.py::test_add"])
    assert t["criteria"] == ["REQ-1.1"] and t["files"] == ["calc.py"] and t["interface"] == "add(a: int, b: int) -> int"
    assert ("Criteria: REQ-1.1\nFiles: calc.py\nInterface:\nadd(a: int, b: int) -> int\n"
            "Done when tests (write them first):\n- tests/test_calc.py::test_add") in ticket_thread.brief(t)


def test_brief_shows_the_tree_and_the_thread_holds_the_finding(p):
    top = tickets.add(p, "S1", "Calculator", "story")
    a = tickets.add(p, "S1", "Parse", requirements=["REQ-1"], parent=top["id"])
    b = tickets.add(p, "S1", "Tokens", parent=a["id"])
    tickets.qa_fail(p, a["id"], ["exit 1"], "S1 QA round 2")
    ticket_thread.comment(p, a["id"], "user", "keep it small")
    text = ticket_thread.brief(a, p)
    assert text.startswith("TICKET TKT-2 (task, priority A, failed QA 1x): Parse\nPart of: TKT-1 Calculator\n")
    assert f"Sub-tasks:\n- {b['id']} [ready] Tokens" in text
    assert "exit 1" not in text and text.endswith("Comments: 2 — read them with read_comments.")
    assert ticket_thread.thread_text(a).splitlines()[1:] == ["[1] qa (finding): QA (S1 QA round 2): FAIL.", "exit 1",
                                                       "[2] user: keep it small"]
    assert ticket_thread.pointer(a).startswith("TICKET TKT-2 (task): Parse\nStart by reading the ticket with read_task")


def test_orphaned_tickets_go_back_to_the_backlog(p):
    a, b, c = tickets.add(p, "S1", "a"), tickets.add(p, "S1", "b"), tickets.add(p, "S1", "c")
    d = tickets.add(p, "S1", "d")
    tickets.take(p, "S1", "w")                       # a: assigned
    tickets.set_status(p, b["id"], "assigned", "w")
    tickets.set_status(p, b["id"], "in_progress", "w")
    tickets.set_status(p, c["id"], "done", "qa")
    tickets.set_status(p, d["id"], "assigned", "w")
    tickets.submit(p, d["id"], "w")
    tickets.qa_start(p, d["id"])                     # stopped during its QA
    assert tickets.requeue_orphans(p, "S1") == [a["id"], b["id"], d["id"]]
    assert (a["status"], b["status"], c["status"], d["status"]) == ("ready", "ready", "done", "ready")
    assert b["history"][-2]["note"] == "run stopped; taken again"
    assert d["qa_due"] and d["history"][-2]["note"] == tickets.QA_DUE and "qa_due" not in a and "qa_due" not in b
    assert tickets.qa_resume(p, a["id"]) is None  # no worker had finished it
    tickets.take(p, "S1", "w", first=lambda t: t["id"] == d["id"])
    assert tickets.qa_resume(p, d["id"])["status"] == "review" and "qa_due" not in d
    d["qa_due"] = True
    tickets.qa_not_due(p, d["id"])
    assert "qa_due" not in d


def test_hand_over_needs_a_leaf_with_done_dependencies_and_an_unlocked_feature(p):
    a = tickets.add(p, "S1", "a")
    b = tickets.add(p, "S1", "b", parent=a["id"])
    c = tickets.add(p, "S1", "c", depends_on=[a["id"]])
    tickets.set_status(p, b["id"], "done", "qa")
    b["waiting_on"] = "CLR-1"
    with pytest.raises(ValueError, match="has sub-tasks"):
        tickets.hand_over(p, a["id"], "worker-1")
    with pytest.raises(ValueError, match="depends on TKT-1"):
        tickets.hand_over(p, c["id"], "worker-1")
    t = tickets.hand_over(p, b["id"], "worker-1")
    assert (t["status"], t["assignee"], t["waiting_on"]) == ("assigned", "worker-1", "")
    assert t["history"][-1]["note"] == "given to the worker by the user"
    tickets.set_status(p, b["id"], "review", "worker-1")
    d = tickets.add(p, "S1", "d")
    with pytest.raises(ValueError, match="waits for QA"):
        tickets.hand_over(p, d["id"], "worker-1")
    with pytest.raises(KeyError):
        tickets.hand_over(p, "TKT-9", "w")


def test_priority(p):
    a = tickets.add(p, "S1", "a", priority="Z")
    assert a["priority"] == "B"
    tickets.set_priority(p, a["id"], "C")
    assert a["priority"] == "C" and a["history"][-1]["note"] == "priority C"
    with pytest.raises(ValueError):
        tickets.set_priority(p, a["id"], "D")


@pytest.fixture
def sp():
    """A project with two features: F1 holds US-1 (REQ-1) and US-2 (REQ-2), F2 holds US-3 (REQ-3)."""
    return {"requirements": [{"id": f"REQ-{i}"} for i in (1, 2, 3)], "tickets": [],
            "stories": [{"id": f"US-{i}", "title": f"story {i}", "requirements": [f"REQ-{i}"]} for i in (1, 2, 3)],
            "plan": {"features": [{"id": "F0", "stories": []}, {"id": "F1", "stories": ["US-1", "US-2"]},
                                  {"id": "F2", "stories": ["US-3"]}]}}


def test_every_ticket_gets_its_user_story(sp):
    given = tickets.add(sp, "F1", "given", story="US-2")
    by_req = tickets.add(sp, "F1", "serves REQ-2", requirements=["REQ-2"])
    sub = tickets.add(sp, "F1", "sub", parent=given["id"])
    technical = tickets.add(sp, "F1", "wiring")
    regression = tickets.add(sp, "F2", "bug", "bug", requirements=["REQ-1"])  # an earlier feature's story
    unknown = tickets.add(sp, "F2", "unknown story", story="US-9")
    arch = tickets.add(sp, "F0", "skeleton")
    assert [t["story"] for t in (given, by_req, sub, technical, regression, unknown, arch)] == \
        ["US-2", "US-2", "US-2", "US-1", "US-1", "US-3", ""]
    assert tickets.feature_stories(sp, "F1") == ["US-1", "US-2"] and tickets.feature_stories(sp, "F9") == []


def test_migrate_repairs_stories_and_missing_dependencies(sp):
    sp["tickets"] = [{"id": "TKT-1", "feature": "F2", "status": "backlog", "requirements": [], "depends_on": []},
                     {"id": "TKT-2", "feature": "F1", "status": "backlog", "requirements": ["REQ-2"],
                      "depends_on": ["TKT-1", "TKT-7"], "parent": "", "history": []},
                     {"id": "TKT-3", "feature": "F1", "status": "backlog", "requirements": [], "parent": "TKT-2",
                      "depends_on": []}]
    tickets.migrate(sp)
    assert [t["story"] for t in sp["tickets"]] == ["US-3", "US-2", "US-2"]
    assert sp["tickets"][1]["depends_on"] == ["TKT-1"] and "TKT-7" in sp["tickets"][1]["history"][-1]["note"]


def test_edit_changes_the_story_but_never_to_an_unknown_one(sp):
    t = tickets.add(sp, "F1", "a")
    tickets.edit(sp, t["id"], "user", story="us-2")
    assert t["story"] == "US-2" and t["history"][-1]["note"] == "edited: story"
    with pytest.raises(ValueError, match="unknown user story"):
        tickets.edit(sp, t["id"], "user", story="US-9")


def test_brief_and_listing_name_the_story(sp):
    t = tickets.add(sp, "F1", "Add", requirements=["REQ-1"])
    assert "User story: US-1 story 1\nRequirements: REQ-1" in ticket_thread.brief(t, sp)
    assert tickets.listing(sp) == "TKT-1 [backlog] task: Add [US-1] (REQ-1)"


def test_only_tickets_whose_dependencies_are_all_done_start(p):
    a, b = tickets.add(p, "F1", "a"), tickets.add(p, "F1", "b")
    c = tickets.add(p, "F1", "c", depends_on=[a["id"], b["id"]])
    assert [x["id"] for x in tickets.ready(p, "F1")] == ["TKT-1", "TKT-2"] and c["status"] == "backlog"
    assert [x["id"] for x in tickets.waiting(p, "F1")] == ["TKT-3"]
    for x in (a, b):
        assert tickets.take(p, "F1", "w")["id"] == x["id"]
        tickets.submit(p, x["id"], "w")
        if x is a:
            assert tickets.take(p, "F1", "w") is None  # a's QA verdict comes first
        tickets.qa_pass(p, x["id"], "qa")
        if x is a:
            assert c["status"] == "backlog" and [r["id"] for r in tickets.ready(p, "F1")] == ["TKT-2"]
    assert tickets.take(p, "F1", "w")["id"] == c["id"]


def test_a_dependency_cycle_blocks_its_tickets_until_it_is_broken(p):
    a, b = tickets.add(p, "F1", "a"), tickets.add(p, "F1", "b")
    c = tickets.add(p, "F1", "c", depends_on=[b["id"]])
    a["depends_on"], b["depends_on"] = [b["id"]], [a["id"]]  # data written by hand: set_depends refuses this
    assert tickets.take(p, "F1", "w") is None
    assert states(p) == {"TKT-1": "blocked", "TKT-2": "blocked", "TKT-3": "blocked"}
    assert a["history"][-1]["note"] == "dependency cycle: TKT-1 → TKT-2 → TKT-1"
    assert c["history"][-1]["note"] == "waits for a dependency cycle (TKT-1, TKT-2)"
    with pytest.raises(ValueError, match="can never start: dependency cycle"):
        tickets.hand_over(p, a["id"], "w")
    tickets.set_depends(p, a["id"], [], "user")
    tickets.refresh(p, "F1")
    assert states(p) == {"TKT-1": "ready", "TKT-2": "backlog", "TKT-3": "backlog"}


def test_set_depends_refuses_missing_tickets_and_cycles(p):
    a, b = tickets.add(p, "F1", "a"), tickets.add(p, "F1", "b")
    tickets.set_depends(p, b["id"], [a["id"]])
    with pytest.raises(ValueError, match="unknown ticket TKT-9"):
        tickets.set_depends(p, a["id"], ["TKT-9"])
    with pytest.raises(ValueError, match="cycle"):
        tickets.set_depends(p, a["id"], [b["id"]])


GATE_TESTS = ("The project's own unit tests FAIL verification (the test gate).\ntests: FAIL (`pytest` exit 1)\n"
              "FAILED tests/unit/test_v.py::TestV::test_get - TypeError: x\n"
              "ERROR tests/unit/test_v_fixed.py - ModuleNotFoundError: No module named 'sqlalchemy'")


def test_failure_keys_say_what_a_failure_is_about():
    assert ticket_failures.failure_keys(GATE_TESTS) == ["gate:tests", "missing:sqlalchemy",
                                                "tests/unit/test_v.py::TestV::test_get", "tests/unit/test_v_fixed.py"]
    assert ticket_failures.failure_keys("Requirement REQ-4 FAILS verification.") == ["REQ-4"]
    assert ticket_failures.failure_keys("error: finish refused: ...\nREQ-2 check: FAIL (exit 1)\nrun: FAIL: no answer") == \
        ["REQ-2", "gate:run"]
    assert ticket_failures.failure_keys("step limit (180) reached") == ["step limit"]
    assert ticket_failures.failure_keys("the agent stopped calling tools") == []


def test_qa_failures_and_unfinished_runs_are_recorded_and_a_stuck_ticket_is_found(p):
    a = tickets.add(p, "S1", "a")
    tickets.set_status(p, a["id"], "assigned", "w")
    tickets.submit(p, a["id"], "w")
    tickets.qa_start(p, a["id"])
    tickets.qa_fail(p, a["id"], [GATE_TESTS], "QA")
    tickets.retry(p, a["id"], "builder:TKT-1", "error: finish refused\n" + GATE_TESTS, 9)
    assert ticket_failures.stuck(a, 3) == []  # two so far
    tickets.retry(p, a["id"], "builder:TKT-1", "tests: FAIL\nFAILED tests/unit/test_v.py::TestV::test_get - x", 9)
    assert [f["kind"] for f in a["failures"]] == ["qa", "run", "run"]
    assert ticket_failures.stuck(a, 3) == ["gate:tests", "tests/unit/test_v.py::TestV::test_get"]
    assert ticket_failures.stuck(a, 0) == []
    assert a["history"][-1]["note"] == "retry 2/9: tests: FAIL"  # the note keeps the first line only
    c = ticket_failures.diagnosed(p, a["id"], "supervisor:TKT-1", "Diagnosis (tests): two files contradict")
    assert c["kind"] == "diagnosis" and ticket_thread.latest_diagnosis(a) == "Diagnosis (tests): two files contradict"
    assert ticket_failures.stuck(a, 3) == []  # counting starts again after a diagnosis
    for _ in range(2):
        tickets.retry(p, a["id"], "builder:TKT-1", "step limit (180) reached", 9)
    tickets.retry(p, a["id"], "builder:TKT-1", "the agent stopped calling tools", 9)
    assert ticket_failures.stuck(a, 3) == []  # different reasons: progress, not stuck


def test_a_retry_without_a_reason(p):
    a = tickets.add(p, "S1", "a")
    tickets.retry(p, a["id"], "w", "  ", 3)
    assert a["failures"][0]["keys"] == [] and a["history"][-1]["note"] == "retry 1/3: no result"


def test_a_failed_ticket_handed_over_gets_its_retries_and_qa_failures_back(p):
    a = tickets.add(p, "S1", "a")
    for _ in range(4):
        tickets.retry(p, a["id"], "w", "step limit (60) reached", 3)
    a["qa_fails"] = 4
    assert a["status"] == "failed"
    tickets.hand_over(p, a["id"], "worker-1")
    assert a["status"] == "assigned" and a["attempts"] == 0 and a["qa_fails"] == 0
    tickets.retry(p, a["id"], "w", "step limit (60) reached", 3)
    assert a["status"] == "ready"  # one stumble does not fail it again


def test_unfinished_lists_every_leaf_that_is_not_done(p):
    ts = [tickets.add(p, "S1", s) for s in ("done", "cancelled", "failed", "blocked", "backlog")]
    for t in ts:
        tickets.set_status(p, t["id"], t["title"], "x")
    assert tickets.unfinished(p, "S1") == [t["id"] for t in ts[2:]]


def test_needing_rework_lists_the_failed_leaves(p):
    a, b = tickets.add(p, "S1", "a"), tickets.add(p, "S1", "b")
    tickets.set_status(p, a["id"], "failed", "x")
    tickets.set_status(p, b["id"], "done", "x")
    assert tickets.needing_rework(p, "S1") == [a["id"]]


def test_a_stuck_ticket_out_of_retries_is_diagnosed_before_it_fails(p):
    a = tickets.add(p, "S1", "a")

    def fail(text=GATE_TESTS):
        return tickets.retry(p, a["id"], "w", text, 1, supervise=True)["status"]
    assert fail() == "ready" and ticket_failures.stuck(a, 3) == []
    assert fail() == "ready" and "gate:tests" in ticket_failures.stuck(a, 3)  # two are enough now
    assert ticket_failures.stuck(a, 0) == []
    ticket_failures.diagnosed(p, a["id"], "supervisor", "Diagnosis")
    assert ticket_failures.stuck(a, 3) == []
    assert [fail("step limit (9) reached"), fail(), fail("No module named 'x'")] == ["ready", "ready", "failed"]


def test_a_ticket_failing_for_different_reasons_is_not_diagnosed_first(p):
    a = tickets.add(p, "S1", "a")
    tickets.retry(p, a["id"], "w", GATE_TESTS, 1, supervise=True)
    assert tickets.retry(p, a["id"], "w", "step limit (180) reached", 1, supervise=True)["status"] == "failed"


def test_a_stuck_ticket_out_of_qa_failures_is_diagnosed_before_it_fails(p):
    a = tickets.add(p, "S1", "a")
    for _ in range(2):
        tickets.qa_fail(p, a["id"], [GATE_TESTS], "QA", max_fails=1, supervise=True)
    assert a["status"] == "ready" and ticket_failures.stuck(a, 3)
    ticket_failures.diagnosed(p, a["id"], "supervisor", "Diagnosis")
    for text, status in ((GATE_TESTS, "ready"), ("other", "ready"), ("another", "failed")):
        tickets.qa_fail(p, a["id"], [text], "QA", max_fails=1, supervise=True)
        assert a["status"] == status


def test_splitting_a_ticket_loses_nothing(p):
    p["requirements"] = [{"id": "REQ-1"}]
    a = tickets.add(p, "S1", "vendors", "story", "all of it", ["everything"], ["REQ-1"], priority="A")
    after = tickets.add(p, "S1", "uses vendors", depends_on=[a["id"]])
    tickets.set_status(p, a["id"], "assigned", "w")
    tickets.set_status(p, a["id"], "in_progress", "w")
    one, two = tickets.split(p, a["id"], ["models exist"], ["API: add the routes", "UI"], "w")
    assert (one["title"], two["title"]) == ("API", "UI") and one["description"].startswith("add the routes")
    assert one["depends_on"] == [a["id"]] and two["depends_on"] == [one["id"]]  # built in order, after the first part
    assert after["depends_on"] == [two["id"]]  # waits for all of it
    assert one["requirements"] == two["requirements"] == ["REQ-1"] and one["priority"] == "A"
    assert a["acceptance"] == ["models exist"] and "only its" in a["description"] and a["status"] == "in_progress"
    for tid in (a["id"], one["id"]):  # once: splitting is no way to put work off for ever
        with pytest.raises(ValueError, match="split already"):
            tickets.split(p, tid, ["x"], ["y"], "w")


def test_what_cannot_be_split(p):
    a, gate = tickets.add(p, "S1", "a"), tickets.add(p, "S1", "g", "bug", key="gate:tests")
    for tid, keep, rest, why in ((a["id"], [], ["x"], "keeps"), (a["id"], ["x"], [" "], "at least one"),
                                 (a["id"], ["x"], ["y"] * 5, "at most"), (gate["id"], ["x"], ["y"], "gate")):
        with pytest.raises(ValueError, match=why):
            tickets.split(p, tid, keep, rest, "w")
    assert len(p["tickets"]) == 2


# --------------------------------------------------------------------------- failure budget: no endless loops
def test_qa_failures_cannot_reset_the_retries_forever(p):
    """run fails, QA fails, run fails, ...: qa_fail resets the retries, the failure budget still runs out."""
    a = tickets.add(p, "S1", "a")
    for _ in range(10):
        if a["status"] == "failed":
            break
        tickets.retry(p, a["id"], "w", "step limit (60) reached", 1, max_failures=5)
        if a["status"] != "failed":
            tickets.qa_fail(p, a["id"], ["x"], "QA", max_fails=99, max_failures=5)
    assert a["status"] == "failed" and len(a["failures"]) == 5
    assert "Waits for you" in a["history"][-1]["note"]


def test_feature_qa_cannot_ping_pong_a_ticket_forever(p):
    """ticket QA passes it (qa_fails back to 0), feature QA sends it back: the failure budget still runs out."""
    a = tickets.add(p, "S1", "a", requirements=["REQ-1"])
    sent = 0
    for _ in range(10):
        tickets.qa_pass(p, a["id"], "QA")
        if not tickets.feature_findings(p, "S1", {"REQ-1": "exit 1"}, {}, "S1 QA", max_fails=3, max_failures=4):
            break
        sent += 1
    assert a["status"] == "failed" and sent == 3


def test_a_failed_bug_stays_failed_when_its_gate_keeps_failing(p):
    tickets.feature_findings(p, "S1", {"gate:tests": "2 fail"}, {}, "S1 QA round 1")
    bug = p["tickets"][0]
    tickets.set_status(p, bug["id"], "failed", "qa")
    assert tickets.feature_findings(p, "S1", {"gate:tests": "still 2 fail"}, {}, "S1 QA round 2") == []
    assert bug["status"] == "failed" and bug["comments"][-1]["text"].endswith("still 2 fail")


def test_a_bug_has_the_same_limits_as_any_ticket(p):
    bug = tickets.file_bug(p, "S1", "gate:run", "the run gate fails QA", "x", [], "r1")
    for n in range(5):
        if bug["status"] == "failed":
            break
        tickets.set_status(p, bug["id"], "done", "qa")
        tickets.file_bug(p, "S1", "gate:run", "the run gate fails QA", "x", [], f"r{n + 2}", max_failures=3)
    assert bug["status"] == "failed" and ticket_failures.failures_counted(bug) == 3


def test_handing_over_grants_a_new_budget_and_keeps_the_record(p):
    a = tickets.add(p, "S1", "a")
    for _ in range(3):
        tickets.retry(p, a["id"], "w", "step limit (60) reached", 9, max_failures=3)
    assert a["status"] == "failed"
    tickets.hand_over(p, a["id"], "worker-1")
    assert ticket_failures.failures_counted(a) == 0 and len(a["failures"]) == 3
    assert a["history"][-1]["note"].endswith("a new failure budget")
    tickets.retry(p, a["id"], "w", "step limit (60) reached", 9, max_failures=3)
    assert a["status"] == "ready"


def test_no_budget_means_no_limit(p):
    a = tickets.add(p, "S1", "a")
    for _ in range(20):
        tickets.qa_fail(p, a["id"], ["x"], "QA")
    assert a["status"] == "ready" and not ticket_failures.out_of_budget(a, 0)


def test_a_diagnosis_does_not_reset_the_budget_and_remembers_its_reason(p):
    a = tickets.add(p, "S1", "a")
    for _ in range(3):
        tickets.retry(p, a["id"], "w", "FAILED tests/t.py::test_x - E", 9)
    ticket_failures.diagnosed(p, a["id"], "supervisor:TKT-1", "plan", ["tests/t.py::test_x"])
    assert ticket_failures.failures_counted(a) == 3 and ticket_failures.stuck(a, 3) == []
    assert ticket_failures.diagnosed_before(a, ["tests/t.py::test_x", "gate:run"]) == ["tests/t.py::test_x"]


def test_a_diagnosis_is_followed_even_when_the_budget_runs_out(p):
    """TKT-15: diagnosed after failure 7 of 8, FAILED after a single run with the diagnosis."""
    a = tickets.add(p, "S1", "a")

    def fail():
        return tickets.retry(p, a["id"], "w", GATE_TESTS, 4, max_failures=8, supervise=True)["status"]
    for _ in range(7):
        a["attempts"] = min(a["attempts"], 3)
        assert fail() == "ready"
    ticket_failures.diagnosed(p, a["id"], "supervisor:TKT-1", "plan", ticket_failures.stuck(a, 3))
    assert [fail(), fail(), fail()] == ["ready", "ready", "failed"]  # bounded: it never loops
    assert ticket_failures.failures_counted(a) == 7 + tickets.DIAGNOSED_RUNS
    tickets.hand_over(p, a["id"], "worker-1")
    assert not ticket_failures.following_diagnosis(a)


def test_other_tests_failing_in_a_diagnosed_gate_are_progress(p):
    a = tickets.add(p, "S1", "a")
    ticket_failures.diagnosed(p, a["id"], "supervisor", "plan", ["gate:tests", "t.py::test_x"])
    assert ticket_failures.diagnosed_before(a, ["gate:tests", "t.py::test_y"]) == []
    assert ticket_failures.diagnosed_before(a, ["gate:tests", "t.py::test_x"]) == ["t.py::test_x"]
    assert ticket_failures.diagnosed_before(a, ["gate:tests"]) == ["gate:tests"]


def test_the_failure_budget_is_final_for_an_undiagnosed_ticket(p):
    """Being stuck buys a diagnosis past the retries, never one past the budget."""
    a, b = tickets.add(p, "S1", "a"), tickets.add(p, "S1", "b")
    for _ in range(3):
        tickets.retry(p, a["id"], "w", GATE_TESTS, 1, max_failures=3, supervise=True)
        tickets.qa_fail(p, b["id"], [GATE_TESTS], "QA", max_fails=1, max_failures=3, supervise=True)
    assert a["status"] == b["status"] == "failed"


def test_a_stuck_bug_is_diagnosed_before_it_fails(p):
    for n in range(3):
        bug = tickets.file_bug(p, "S1", "gate:tests", "tests fail", GATE_TESTS, [], f"r{n}", 1, 9, True)
        if n < 2:
            tickets.set_status(p, bug["id"], "done", "qa")
    assert bug["status"] == "ready" and ticket_failures.stuck(bug, 3)


def test_only_the_tickets_the_reviewer_named_go_back(p):
    service, search, imports = (tickets.add(p, "S1", x, requirements=["REQ-1"]) for x in ("crud", "search", "pdf"))
    for t in (service, search, imports):
        tickets.set_status(p, t["id"], "done", "qa")
    out = tickets.feature_findings(p, "S1", {"REQ-1": "no PDF"}, {}, "r1",
                                   concerned={"REQ-1": [imports["id"], "TKT-99"]})
    assert out == [imports["id"]] and [service["status"], search["status"]] == ["done", "done"]
    assert service["comments"] == [] and search["reopens"] == 0


def test_all_owners_go_back_when_the_reviewer_names_none_of_them(p):
    both = [tickets.add(p, "S1", x, requirements=["REQ-1"])["id"] for x in ("a", "b")]
    for tid in both:
        tickets.set_status(p, tid, "done", "qa")
    assert tickets.feature_findings(p, "S1", {"REQ-1": "x"}, {}, "r1", concerned={"REQ-1": ["TKT-99"]}) == both


def test_a_failed_ticket_is_done_once_what_it_was_for_passes_the_features_verification(p):
    """RecipeManager F2: three tickets ran out of attempts, then their requirements passed all the same."""
    covered = tickets.add(p, "F2", "meal plans", requirements=["REQ-1"])
    half = tickets.add(p, "F2", "search", requirements=["REQ-1", "REQ-2"])
    gate = tickets.add(p, "F2", "the tests gate fails QA", "bug", key="gate:tests")
    loose = tickets.add(p, "F2", "no requirement")
    after = tickets.add(p, "F2", "uses meal plans", depends_on=[covered["id"]])
    for t in (covered, half, gate, loose):
        tickets.give_up(p, t["id"], "scrum-master", "failed 10 times in all")
    tickets.refresh(p, "F2")
    assert after["status"] == "blocked"

    closed = tickets.settle_verified(p, "F2", {"REQ-1", "gate:tests"}, "F2 QA round 7")
    assert closed == [covered["id"], gate["id"]]
    assert states(p) == {covered["id"]: "done", half["id"]: "failed", gate["id"]: "done",
                         loose["id"]: "failed", after["id"]: "ready"}
    assert "REQ-1 passes the feature's verification" in covered["comments"][-1]["text"]
    assert tickets.settle_verified(p, "F2", {"REQ-1", "gate:tests"}, "again") == []


def test_an_open_bug_for_a_requirement_is_done_once_the_requirement_passes(p):
    """TKT-21 "REQ-1 fails QA": its own QA failed it again just after REQ-1 passed the feature's verification."""
    bug = tickets.add(p, "F2", "REQ-1 fails QA", "bug", requirements=["REQ-1"], key="REQ-1")
    other = tickets.add(p, "F2", "REQ-2 fails QA", "bug", requirements=["REQ-2"], key="REQ-2")
    task = tickets.add(p, "F2", "more of REQ-1", requirements=["REQ-1"])
    busy = tickets.add(p, "F2", "the run gate fails QA", "bug", key="gate:run")
    tickets.set_status(p, busy["id"], "assigned", "builder")
    tickets.set_status(p, busy["id"], "in_progress", "builder")
    assert tickets.settle_verified(p, "F2", {"REQ-1", "gate:run"}, "F2 QA round 8") == [bug["id"]]
    assert states(p) == {bug["id"]: "done", other["id"]: "ready", task["id"]: "ready", busy["id"]: "in_progress"}
    assert "REQ-1 passes the feature's verification" in bug["comments"][-1]["text"]
    assert "although it was still open" in bug["comments"][-1]["text"]


def test_a_leaf_cannot_skip_ahead_but_a_container_follows_its_children(p):
    from app.domain.tickets import IllegalTransition
    a = tickets.add(p, "S1", "a")
    with pytest.raises(IllegalTransition, match="from backlog to review"):
        tickets.set_status(p, a["id"], "review", "worker")
    kid = tickets.add(p, "S1", "kid", parent=a["id"])
    tickets.set_status(p, a["id"], "done", "qa", "all sub-tasks passed QA")  # a container: derived, not checked
    tickets.set_status(p, a["id"], "in_progress", "scrum-master")
    assert tickets.get(p, kid["id"])["status"] == "backlog"


def test_failures_count_for_life_and_a_new_budget_is_a_recorded_grant(p):
    t = tickets.add(p, "S1", "a")
    tickets.refresh(p, "S1")
    tickets.take(p, "S1", "worker")
    tickets.retry(p, t["id"], "worker", "FAILED tests/test_a.py::test_x", max_retries=0)
    assert t["status"] == "failed" and t["budget"]["runs"] == 1 and t["budget"]["failures"] == 1
    tickets.hand_over(p, t["id"], "worker")
    grant = t["budget"]["grants"][-1]
    assert grant["by"] == "user" and grant["failures"] == 1 and t["attempts"] == 0
    assert t["budget"]["failures"] == 1  # nothing was reset


def spec(p, title, f, test, **kw):
    return tickets.add(p, "S1", title, files=[f], done_when=[f"{test}::test_{title}"], **kw)


def test_take_many_takes_disjoint_leaves_in_order_up_to_n(p):
    a = spec(p, "a", "a.py", "tests/test_a.py")
    b = spec(p, "b", "b.py", "tests/test_b.py")
    c = spec(p, "c", "c.py", "tests/test_a.py")  # shares a's test file
    d = spec(p, "d", "d.py", "tests/test_d.py", priority="A")
    e = spec(p, "e", "e.py", "tests/test_e.py")
    got = tickets.take_many(p, "S1", [], 3, lambda t: f"w-{t['id']}")
    assert [t["id"] for t in got] == [d["id"], a["id"], b["id"]]  # priority A first, then creation order; c clashes
    assert a["status"] == "assigned" and a["assignee"] == "w-TKT-1" and c["status"] == "ready"
    assert tickets.take_many(p, "S1", [], 0, "w") == []
    assert [t["id"] for t in tickets.take_many(p, "S1", [], 5, "w")] == [e["id"]]  # the assigned ones count
    tickets.set_status(p, a["id"], "in_progress", "w")
    tickets.submit(p, a["id"], "w")
    assert tickets.take_many(p, "S1", [], 5, "w") == []  # a waits for QA: c still shares its file
    tickets.qa_start(p, a["id"])
    tickets.qa_pass(p, a["id"], "QA")
    assert [t["id"] for t in tickets.take_many(p, "S1", [], 5, "w")] == [c["id"]]


def test_take_many_a_spec_leaf_waiting_for_qa_locks_only_its_files(p):
    a = spec(p, "a", "a.py", "tests/test_a.py")
    b = spec(p, "b", "b.py", "tests/test_b.py")
    tickets.take_many(p, "S1", [], 1, "w")
    tickets.set_status(p, a["id"], "in_progress", "w")
    tickets.submit(p, a["id"], "w")
    assert tickets.take(p, "S1", "w") is None  # take keeps today's lock
    assert [t["id"] for t in tickets.take_many(p, "S1", [], 2, "w")] == [b["id"]]


def test_take_many_old_style_tickets_and_shared_files_run_alone(p):
    old = tickets.add(p, "S1", "old")
    a = spec(p, "a", "a.py", "tests/test_a.py")
    assert [t["id"] for t in tickets.take_many(p, "S1", [], 3, "w")] == [old["id"]]  # alone: nothing beside it
    assert tickets.take_many(p, "S1", [], 3, "w") == []
    tickets.set_status(p, old["id"], "in_progress", "w")
    tickets.submit(p, old["id"], "w")
    assert tickets.take_many(p, "S1", [], 3, "w") == []  # an old-style ticket waiting for QA locks the feature
    tickets.qa_start(p, old["id"])
    tickets.qa_pass(p, old["id"], "QA")
    dep = spec(p, "dep", "requirements.txt", "tests/test_dep.py")
    b = spec(p, "b", "b.py", "tests/test_b.py")
    assert [t["id"] for t in tickets.take_many(p, "S1", [], 3, "w")] == [a["id"]]  # dep waits for a to end, so b too
    assert dep["status"] == b["status"] == "ready"
    tickets.set_status(p, a["id"], "in_progress", "w")
    tickets.submit(p, a["id"], "w")
    tickets.qa_start(p, a["id"])
    tickets.qa_pass(p, a["id"], "QA")
    assert [t["id"] for t in tickets.take_many(p, "S1", [], 3, "w")] == [dep["id"]]


def test_take_many_respects_the_running_leaves_passed_in(p):
    a = spec(p, "a", "a.py", "tests/test_a.py")
    b = spec(p, "b", "b.py", "tests/test_b.py")
    elsewhere = {"id": "TKT-99", "files": ["a.py"], "done_when": ["tests/test_x.py::t"]}
    assert [t["id"] for t in tickets.take_many(p, "S1", [elsewhere], 2, "w", first=lambda t: t is b)] == [b["id"]]
    assert a["status"] == "ready"


def test_revive_one_gives_a_failed_ticket_a_new_budget_and_leaves_others_alone():
    p = {"tickets": []}
    a = tickets.add(p, "F1", "a")
    b = tickets.add(p, "F1", "b")
    ticket_failures.record_failure(a, "run", "No module named 'x'")
    tickets.give_up(p, a["id"], "builder", "out of retries")
    tickets.revive_one(p, a["id"], "supervisor:TKT-1", "repaired")
    assert a["status"] == "ready" and a["granted"] == 1 and a["attempts"] == 0
    tickets.revive_one(p, b["id"], "supervisor:TKT-1", "repaired")
    assert "granted" not in b and b["status"] != "failed"  # not failed: no new budget


def test_a_summary_that_names_a_missing_module_keeps_it_as_a_key():
    text = "no progress: finish was refused twice in a row (gate:tests, missing:sqlalchemy, tests/test_db.py)"
    assert "missing:sqlalchemy" in ticket_failures.failure_keys(text)
    assert "missing:x" not in ticket_failures.failure_keys("not:missing:x")


def test_a_sandbox_whose_playbooks_failed_is_a_failure_key():
    assert ticket_failures.failure_keys("run: FAIL\nthe playbooks (base+dev) failed (exit 4):\nERROR! couldn't resolve 'npm'") \
        == ["env:playbooks", "gate:run"]
    assert ticket_failures.failure_keys("no progress (env:playbooks, tests/test_db.py)") == ["env:playbooks"]


def test_follow_ups_are_one_line_each_or_put_together_from_field_lines():
    assert tickets.follow_ups(["Vendor repository: CRUD for vendors", "- Vendor routes"]) == \
        [("Vendor repository", "CRUD for vendors"), ("Vendor routes", "")]
    # what the recipe manager's small model sent: field lines, each made into a ticket called "Title" or a path list
    assert tickets.follow_ups(["Title: Shopping list repository", "Files: src/repositories/shopping.py",
                               "Title: Shopping list tests", "src/app/db/models.py, tests/test_shopping.py",
                               "Description: CRUD tests"]) == [
        ("Shopping list repository", "Files: src/repositories/shopping.py"),
        ("Shopping list tests", "Files: src/app/db/models.py, tests/test_shopping.py\nDescription: CRUD tests")]


@pytest.mark.parametrize("rest", [["Files: src/a.py"], ["src/a.py, app/"], ["Title:"], ["Title: src/a.py"],
                                  ["Files"]])
def test_a_line_that_cannot_be_a_follow_up_is_refused_with_the_form_to_use(rest):
    with pytest.raises(ValueError, match="Title: what to do"):
        tickets.follow_ups(rest)


def test_a_split_with_field_lines_makes_real_tickets():
    p = {"tickets": []}
    t = tickets.add(p, "F1", "repositories")
    made = tickets.split(p, t["id"], ["recipe repository"],
                         ["Title: Vendor repository", "Files: src/vendor.py", "Title: Meal plan repository"], "w")
    assert [m["title"] for m in made] == ["Vendor repository", "Meal plan repository"]
    assert made[0]["description"].startswith("Files: src/vendor.py")



def _old_split(p, tid, titles_and_text):
    """What a split made before follow_ups: one ticket per line, called by its field name."""
    made = []
    for title, text in titles_and_text:
        new = tickets.add(p, "F1", title, "task", f"{text}\n\n(Split off {tid}: repositories)",
                          depends_on=[(made or [tickets.get(p, tid)])[-1]["id"]], by="w")
        new["split_from"] = tid
        made.append(new)
    tickets.get(p, tid)["split"] = [m["id"] for m in made]
    return made


def test_an_older_splits_field_tickets_are_tidied_on_load():
    p = {"tickets": []}
    src = tickets.add(p, "F1", "repositories")
    named, files, paths = _old_split(p, src["id"], [("Title", "Vendor repository, in src/vendor.py"),
                                                    ("Files", "src/vendor.py, src/db.py"),
                                                    ("src/a.py, src/b.py", "src/a.py, src/b.py")])
    later = tickets.add(p, "F1", "uses the vendors", depends_on=[paths["id"]])
    tickets.migrate(p)
    assert named["title"] == "Vendor repository, in src/vendor.py"
    assert files["status"] == paths["status"] == "cancelled"
    assert named["description"].startswith("Vendor repository, in src/vendor.py\nFiles: src/vendor.py, src/db.py\n"
                                           "Files: src/a.py, src/b.py\n\n(Split off")
    assert later["depends_on"] == [named["id"]] and src["split"] == [named["id"]]
    before = json.dumps(p)
    tickets.migrate(p)
    assert json.dumps(p) == before  # once is enough


def test_a_started_follow_up_is_left_as_it_is():
    p = {"tickets": []}
    src = tickets.add(p, "F1", "repositories")
    named, files = _old_split(p, src["id"], [("Vendor repository", "in src/vendor.py"), ("Files", "src/vendor.py")])
    named["status"] = "in_progress"
    tickets.migrate(p)
    assert files["status"] == "backlog" and named["description"].startswith("in src/vendor.py\n\n")


def _skeleton():
    """The recipe manager: a walking skeleton (F0) that owns no requirement, F1/F2 that do."""
    p = {"tickets": [], "requirements": [{"id": "REQ-1", "title": "Recipe Storage and Management"},
                                         {"id": "REQ-2", "title": "Weekly Meal Planning"}],
         "plan": {"features": [{"id": "F0"}, {"id": "F1", "requirements": ["REQ-1"]},
                               {"id": "F2", "requirements": ["REQ-2"]}]}}
    recipes = tickets.add(p, "F0", "Create recipe repository", files=["src/repositories/recipe_repository.py"])
    meals = tickets.add(p, "F0", "Create meal plan repository", files=["src/repositories/meal_plan_repository.py"])
    return p, recipes, meals


def test_a_split_cannot_hand_off_another_features_or_tickets_work():
    p, recipes, meals = _skeleton()
    for rest, why in (("Recipes: implement REQ-1 in src/services/recipe_service.py", "REQ-1 is F1's"),
                      ("F2 - Weekly Meal Planning & Shopping List", "F2 is a feature of its own"),
                      ("Planner: Weekly meal planning, generate plans", "REQ-2, F2's"),
                      ("Recipes: storage, in src/repositories/recipe_repository.py", f"is {recipes['id']}'s")):
        with pytest.raises(ValueError, match=re.escape(why)):
            tickets.split(p, meals["id"], ["the repository class"], [rest], "w")
    made = tickets.split(p, meals["id"], ["the repository class"],
                         ["Queries: meal plans by week, in src/repositories/meal_plan_repository.py"], "w")
    assert len(made) == 1  # its own file, its own scope
    recipes["status"] = "done"
    assert not tickets.foreign_scope(p, meals, "Types: in src/repositories/recipe_repository.py")  # done: may change


def test_a_split_cannot_copy_another_features_goal():
    """F0's TKT-16 (unit conversion) split off "Purchase Tracking: Mark items as purchased in shopping lists", F5's
    goal word for word, and "Web Recipe Import: ...", F6's."""
    p, _, meals = _skeleton()
    p["plan"]["features"].append({"id": "F5", "goal": "Purchase Tracking: Mark items as purchased in shopping lists"})
    p["plan"]["features"].append({"id": "F6", "goal": "Import recipes from websites with robust error handling"})
    for rest, why in (("Purchase Tracking: Mark items as purchased, in src/app/services/purchase_service.py", "F5"),
                      ("Importer: import recipes from websites with robust error handling", "F6")):
        with pytest.raises(ValueError, match=f"is {why}, a feature of its own"):
            tickets.split(p, meals["id"], ["the repository class"], [rest], "w")
    assert not tickets.foreign_scope(p, meals, "Columns: a purchased flag the purchase tracking will use")  # a mention


def test_a_split_cannot_hand_off_what_the_gates_check():
    """TKT-13 split off "Fix structure, quality, lint, and ensure directories exist": it rewrote the app's modules."""
    p, _, meals = _skeleton()
    for rest in ("Fix structure, quality, lint, and ensure directories exist", "Types: fix the mypy errors",
                 "Cleanup: code quality of the repositories", "Gates: make the quality gate pass"):
        with pytest.raises(ValueError, match="gates' to check"):
            tickets.split(p, meals["id"], ["the repository class"], [rest], "w")
    for fine in ("Output: formatting of prices in the list", "Models: the data structure for meal plans",
                 "Linking: link recipes to meal plans"):
        assert not tickets.foreign_scope(p, meals, fine), fine


def test_older_follow_ups_of_other_features_work_are_cancelled_on_load():
    p, recipes, meals = _skeleton()
    own, f1, f2, file_ = _old_split(p, meals["id"], [
        ("Queries", "meal plans by week, in src/repositories/meal_plan_repository.py"),
        ("F1 - Recipe Management (REQ-1)", "Files: src/services/recipe_service.py"),
        ("Weekly Meal Planning: generate plans", "in src/services/weekly_meal_planner.py"),
        ("Recipe Management: storage", "in src/repositories/recipe_repository.py")])
    for t in (own, f1, f2, file_):
        t["feature"] = "F0"
    later = tickets.add(p, "F2", "planner UI", depends_on=[file_["id"]])
    tickets.migrate(p)
    assert own["status"] == "backlog" and [t["status"] for t in (f1, f2, file_)] == ["cancelled"] * 3
    assert "REQ-1 is F1's" in f1["history"][-1]["note"] and recipes["id"] in file_["history"][-1]["note"]
    assert later["depends_on"] == [own["id"]] and meals["split"] == [own["id"]]  # through the cancelled chain
    before = json.dumps(p)
    tickets.migrate(p)
    assert json.dumps(p) == before


def test_brief_names_the_other_tickets_that_serve_the_same_requirement(p):
    """The recipe manager's search ticket (F1) served REQ-1 like six import tickets of F6: QA failed it for the
    missing imports, the supervisor planned them into it and the worker built them there."""
    top = tickets.add(p, "F1", "Recipes", "story", requirements=["REQ-1"])
    crud = tickets.add(p, "F1", "CRUD", requirements=["REQ-1"], parent=top["id"])
    search = tickets.add(p, "F1", "Search", requirements=["REQ-1"], parent=top["id"])
    web = tickets.add(p, "F6", "Import from the web", requirements=["REQ-1", "REQ-2"])
    dropped = tickets.add(p, "F6", "Import from fax", requirements=["REQ-1"])
    dropped["status"] = "cancelled"
    tickets.add(p, "F2", "Meal plans", requirements=["REQ-2"])
    crud["status"] = "done"
    brief = ticket_thread.brief(search, p)
    assert "Other tickets build the rest of REQ-1." in brief and "no reason to fail this ticket" in brief
    rows = [line for line in brief.splitlines() if line.startswith("- TKT-")]
    assert rows == [f"- {crud['id']} [done] CRUD", f"- {web['id']} [backlog, F6] Import from the web"]
    assert "Other tickets" not in ticket_thread.brief(search)  # without the project there is nothing to name
    alone = tickets.add(p, "F3", "Alone", requirements=[])
    assert "Other tickets" not in ticket_thread.brief(alone, p)


def test_brief_names_at_most_a_dozen_other_tickets(p):
    mine = tickets.add(p, "F1", "Mine", requirements=["REQ-1"])
    for i in range(15):
        tickets.add(p, "F6", f"Import {i}", requirements=["REQ-1"])
    lines = ticket_thread.brief(mine, p).splitlines()
    assert len([line for line in lines if line.startswith("- TKT-")]) == 12 and "- and 3 more" in lines


def test_the_thread_shows_only_the_newest_finding_diagnosis_and_report_in_full(p):
    """A ticket that failed QA five times read five findings and a stale diagnosis again in every run."""
    t = tickets.add(p, "F1", "Search", requirements=["REQ-1"])
    ticket_thread.comment(p, t["id"], "qa", "FAIL. " + "imports are missing " * 30, kind="finding")
    ticket_thread.comment(p, t["id"], "builder", "Report: built", kind="report")
    ticket_thread.comment(p, t["id"], "user", "search only, please")
    ticket_thread.comment(p, t["id"], "supervisor", "Diagnosis: build the imports", kind="diagnosis")
    ticket_thread.comment(p, t["id"], "qa", "FAIL. the filter ignores tags", kind="finding")
    head, *rows = ticket_thread.thread_text(t).splitlines()
    assert "a later comment outranks an earlier one" in head and "the user outranks them all" in head
    assert rows[0].startswith("[1] qa (finding): FAIL. imports are missing") and rows[0].endswith("… (replaced by [5])")
    assert len(rows[0]) < 260
    assert rows[1:] == ["[2] builder (report): Report: built", "[3] user: search only, please",
                        "[4] supervisor (diagnosis): Diagnosis: build the imports",
                        "[5] qa (finding): FAIL. the filter ignores tags"]


def test_a_remark_of_the_user_outranks_the_diagnosis_and_checkpoint_before_it(p):
    """The search ticket's workers kept building another feature's imports: the diagnosis and their own checkpoints
    said so, and a correction in the thread was one comment among twelve."""
    t = tickets.add(p, "F1", "Search", requirements=["REQ-1"])
    assert ticket_thread.latest_remark(t) == ""
    ticket_failures.diagnosed(p, t["id"], "supervisor", "Diagnosis (code): build the imports")
    ticket_thread.comment(p, t["id"], "builder:TKT-1", "Checkpoint:\nNext steps:\n1. imports", kind="checkpoint")
    assert ticket_thread.latest_diagnosis(t).startswith("Diagnosis") and ticket_thread.latest_checkpoint(t)
    ticket_thread.comment(p, t["id"], "user", "search only: the imports are TKT-52's")
    assert ticket_thread.latest_remark(t) == "search only: the imports are TKT-52's"
    assert ticket_thread.latest_diagnosis(t) == "" and ticket_thread.latest_checkpoint(t) == ""
    ticket_thread.comment(p, t["id"], "builder:TKT-1", "a worker's remark")  # not the user's
    assert ticket_thread.latest_remark(t) == "search only: the imports are TKT-52's"
    ticket_thread.comment(p, t["id"], "builder:TKT-1", "Checkpoint:\nNext steps:\n1. filter by tag", kind="checkpoint")
    assert ticket_thread.latest_remark(t) == "" and ticket_thread.latest_checkpoint(t) == "Next steps:\n1. filter by tag"


def test_a_remark_made_while_a_run_is_in_flight_stands_for_the_next_run(p):
    """The recipe manager's TKT-137: the note came five minutes into a run, and that run's checkpoint retired it."""
    t = tickets.add(p, "F1", "REQ-1 fails QA", "bug")
    t["history"] = [{"t": 50.0, "status": "backlog", "by": "qa"}, {"t": 100.0, "status": "in_progress", "by": "w"}]
    said = ticket_thread.comment(p, t["id"], "user", "three causes: the request model first")
    said["t"] = 200.0
    ticket_thread.comment(p, t["id"], "builder:TKT-1", "Checkpoint:\nNext steps:\n1. the repository", kind="checkpoint")
    ticket_thread.comment(p, t["id"], "qa", "QA: FAIL", kind="finding")
    t["history"].append({"t": 300.0, "status": "in_progress", "by": "builder:TKT-1"})  # the next run starts
    assert ticket_thread.latest_remark(t) == "three causes: the request model first"  # the first run to be given it
    ticket_thread.comment(p, t["id"], "builder:TKT-1", "Checkpoint:\nNext steps:\n1. the route", kind="checkpoint")
    t["history"].append({"t": 400.0, "status": "in_progress", "by": "builder:TKT-1"})
    assert ticket_thread.latest_remark(t) == ""  # it was given and worked on: what came after it counts again
    again = ticket_thread.comment(p, t["id"], "user", "the route, not the repository")
    assert ticket_thread.latest_remark(t) == "the route, not the repository" and again["t"] > 400.0


def test_open_tickets_of_a_feature_are_pointed_to_where_the_code_is(p):
    a = tickets.add(p, "F2", "Vendor notes, in app/models/vendor.py", description="Edit app/api/vendors.py.",
                    files=["app/models/vendor.py", "tests/unit/test_vendor.py"], interface="app/api/vendors.py: notes",
                    done_when=["tests/unit/test_vendor.py::test_notes covers app/models/vendor.py"])
    done = tickets.add(p, "F2", "done one", files=["app/x.py"])
    done["status"] = "done"
    other = tickets.add(p, "F3", "another feature", files=["app/y.py"])
    plain = tickets.add(p, "F2", "no paths")
    assert tickets.relocate(p, "F2", {"app": "src/app"}) == [a["id"]]
    assert a["files"] == ["src/app/models/vendor.py", "tests/unit/test_vendor.py"]
    assert a["title"] == "Vendor notes, in src/app/models/vendor.py"
    assert a["description"] == "Edit src/app/api/vendors.py." and a["interface"] == "src/app/api/vendors.py: notes"
    assert a["done_when"] == ["tests/unit/test_vendor.py::test_notes covers src/app/models/vendor.py"]
    assert done["files"] == ["app/x.py"] and other["files"] == ["app/y.py"]
    note = tickets.relocated_note(a)
    assert "the plan's `app/` is `src/app/`" in note and "Never create a top-level `app/`" in note
    assert tickets.relocated_note(plain) == "" and tickets.relocated_note(other) == ""
    assert tickets.relocate(p, "F2", {"app": "src/app"}) == []  # nothing left to change
    assert tickets.relocate(p, "F3", {}) == []


def test_follow_ups_a_leaf_model_run_split_off_are_cancelled_on_load_unless_started(p):
    src = tickets.add(p, "F4", "Vendor import logging", requirements=["REQ-1"])
    waits = tickets.add(p, "F4", "Vendor UI", depends_on=[src["id"]])
    a, b = tickets.split(p, src["id"], ["logs exist"], ["Re-run tests and verify", "Ensure PostgreSQL is running"],
                         "leaf:TKT-1")
    mine = tickets.add(p, "F4", "Notes", requirements=["REQ-2"])
    kept, started = tickets.split(p, mine["id"], ["notes stored"], ["API: notes route", "UI: notes field"],
                                  "builder:TKT-5")
    other = tickets.add(p, "F4", "Prices", requirements=["REQ-2"])
    worked, idle = tickets.split(p, other["id"], ["prices"], ["Compare", "Document"], "leaf:TKT-8")
    worked["history"].append({"t": 1, "status": "in_progress", "by": "builder:TKT-9"})
    tickets.migrate(p)
    assert a["status"] == b["status"] == idle["status"] == "cancelled" and "leaf model" in a["history"][-1]["note"]
    assert kept["status"] != "cancelled" and started["status"] != "cancelled" and worked["status"] != "cancelled"
    assert "split" not in src and "SPLIT:" not in src["description"] and waits["depends_on"] == [src["id"]]
    assert other["split"] == [worked["id"]] and mine["split"] == [kept["id"], started["id"]]
    before = json.dumps(p)
    tickets.migrate(p)
    assert json.dumps(p) == before


def test_a_sub_task_never_waits_for_its_parent(p):
    """The recipe manager's F4: TKT-40, 41 and 42 named their parent TKT-39 in depends_on. A parent is done when its
    sub-tasks are, so they never started, and the feature's QA rounds ran without five criteria built."""
    base = tickets.add(p, "S1", "endpoints")
    parent = tickets.add(p, "S1", "imports", depends_on=[base["id"]])
    child = tickets.add(p, "S1", "PDF import", depends_on=[parent["id"], base["id"]], parent=parent["id"])
    assert child["depends_on"] == [base["id"]]  # not its parent; what the parent waits for it inherits anyway
    with pytest.raises(ValueError, match="its own parent or sub-task"):
        tickets.set_depends(p, child["id"], [parent["id"]])
    with pytest.raises(ValueError, match="its own parent or sub-task"):
        tickets.set_depends(p, parent["id"], [child["id"]])
    tickets.set_status(p, base["id"], "done", "qa")
    assert tickets.take(p, "S1", "w")["id"] == child["id"]


def test_migrate_drops_a_dependency_on_the_own_parent_or_sub_task(p):
    base = tickets.add(p, "S1", "endpoints")
    parent = tickets.add(p, "S1", "imports", depends_on=[base["id"]])
    kids = [tickets.add(p, "S1", f"import {x}", parent=parent["id"]) for x in ("PDF", "HTML")]
    for k in kids:
        k["depends_on"] = [parent["id"]]  # as the planner wrote it before the rule
    tickets.set_status(p, base["id"], "done", "qa")
    tickets.refresh(p, "S1")
    assert tickets.ready(p, "S1") == [] and len(tickets.waiting(p, "S1")) == 2  # the deadlock
    tickets.migrate(p)
    assert all(k["depends_on"] == [] for k in kids) and parent["depends_on"] == [base["id"]]
    assert "its own parent or sub-task" in kids[0]["history"][-1]["note"]
    assert [t["id"] for t in tickets.ready(p, "S1")] == [k["id"] for k in kids]
    before = json.dumps(p["tickets"])
    tickets.migrate(p)
    assert json.dumps(p["tickets"]) == before  # nothing left to repair


def test_a_ticket_cannot_move_under_one_it_depends_on(p):
    """The same deadlock by another door: the board's "move under" (PUT .../parent)."""
    a = tickets.add(p, "S1", "a")
    b = tickets.add(p, "S1", "b", depends_on=[a["id"]])
    c = tickets.add(p, "S1", "c", parent=b["id"])
    with pytest.raises(ValueError, match=r"TKT-2 depends on TKT-1.*Remove that dependency first"):
        tickets.set_parent(p, b["id"], a["id"])  # b waits for a: it cannot become its sub-task
    d = tickets.add(p, "S1", "d", depends_on=[c["id"]])
    with pytest.raises(ValueError, match="TKT-4 depends on TKT-3"):
        tickets.set_parent(p, b["id"], d["id"])  # d waits for b's sub-task c: b cannot go under d
    tickets.set_depends(p, b["id"], [])
    assert tickets.set_parent(p, b["id"], a["id"])["parent"] == a["id"]


def test_a_circle_through_a_parent_is_refused_like_one_through_dependencies(p):
    """What a ticket waits for is more than its depends_on: a sub-task waits for what its parent waits for, a parent
    for its sub-tasks. A circle through them stops the tickets as surely as TKT-40's dependency on its parent did."""
    story = tickets.add(p, "S1", "import recipes")
    pdf = tickets.add(p, "S1", "PDF import", parent=story["id"])
    after = tickets.add(p, "S1", "import report", depends_on=[story["id"]])  # needs the whole story
    with pytest.raises(ValueError, match="TKT-2 → TKT-3 → TKT-1 → TKT-2 would wait for each other"):
        tickets.set_depends(p, pdf["id"], [after["id"]])  # the story's sub-task would wait for what waits for the story
    late = tickets.add(p, "S1", "HTML import", parent=story["id"], depends_on=[after["id"], pdf["id"]])
    assert late["depends_on"] == [pdf["id"]]  # created without the one that closes the circle
    other = tickets.add(p, "S1", "export")
    tickets.set_depends(p, other["id"], [after["id"]])
    with pytest.raises(ValueError, match=r"TKT-1 cannot move under TKT-5: .* would wait for each other"):
        tickets.set_parent(p, story["id"], other["id"])  # other waits for `after`, which waits for the story
    tickets.refresh(p, "S1")
    assert not [t["id"] for t in tickets.for_feature(p, "S1") if t["status"] == "blocked"]


def test_migrate_opens_a_circle_of_tickets_that_wait_for_each_other(p):
    story = tickets.add(p, "S1", "import recipes")
    pdf = tickets.add(p, "S1", "PDF import", parent=story["id"])
    after = tickets.add(p, "S1", "import report", depends_on=[story["id"]])
    pdf["depends_on"] = [after["id"]]  # written by hand, or before the rule
    story2 = tickets.add(p, "S1", "export")
    sub = tickets.add(p, "S1", "export PDF", parent=story2["id"])
    story2["depends_on"] = [sub["id"]]  # a parent that names its own sub-task: the sub-task waits for itself
    tickets.refresh(p, "S1")
    assert {t["id"] for t in tickets.for_feature(p, "S1") if t["status"] == "blocked"} >= {pdf["id"], sub["id"]}
    assert pdf["history"][-1]["note"] == "dependency cycle: TKT-2 → TKT-3 → TKT-1 → TKT-2"
    tickets.migrate(p)
    assert pdf["depends_on"] == [] and after["depends_on"] == [story["id"]]  # the one added afterwards is dropped
    assert "TKT-1 → TKT-2 → TKT-3 → TKT-1 waited for each other" in pdf["history"][-1]["note"]
    assert story2["depends_on"] == [] and "its own parent or sub-task" in story2["history"][-1]["note"]
    assert {t["id"] for t in tickets.ready(p, "S1")} == {pdf["id"], sub["id"]}
    before = json.dumps(p["tickets"])
    tickets.migrate(p)
    assert json.dumps(p["tickets"]) == before


def test_a_ticket_that_keeps_failing_lets_the_others_go_first(p):
    """The recipe manager's F6 gave its three places to TKT-55, TKT-64 and TKT-72 (priority A, 14 failures between
    them) for an afternoon, while 25 tickets that had never run stayed ready."""
    stuck, once, _, bug = (tickets.add(p, "S1", x, files=[f"src/{x}.py"]) for x in ("stuck", "once", "fresh", "bug"))
    bug["type"] = "bug"
    for t, n in ((stuck, 3), (once, 1)):
        t["priority"] = "A"
        for _ in range(n):
            ticket_failures.record_failure(t, "run", "FAILED tests/test_x.py::test_x")
    assert [t["title"] for t in tickets.ready(p, "S1")] == ["once", "bug", "fresh", "stuck"]
    took = tickets.take_many(p, "S1", [], 3, "builder")
    assert [t["title"] for t in took] == ["once", "bug", "fresh"]
    budgets.grant(stuck, "user", "try again")  # a new budget: it counts as fresh, and its priority puts it first
    assert [t["title"] for t in tickets.ready(p, "S1")] == ["stuck"]
    ticket_failures.record_failure(stuck, "run", "x")
    ticket_failures.record_failure(stuck, "run", "x")
    assert budgets.since_grant(stuck, "failures") == tickets.KEEPS_FAILING


def test_a_failing_requirement_goes_back_to_the_tickets_whose_own_criteria_fail(p):
    """The recipe manager's REQ-2 failed its QA round on eleven tests and went back to eight tickets with one text:
    the tests were then a failure all of them "shared", and the lane halted on it."""
    plans, filter_, details, old = (tickets.add(p, "S1", x, requirements=["REQ-1"]) for x in ("plans", "filter",
                                                                                              "details", "old"))
    for t in (plans, filter_, details, old):
        tickets.set_status(p, t["id"], "done", "qa")
    said = {plans["id"]: "FAILED test_req_1_1 - assert 422 == 201", filter_["id"]: "FAILED test_req_1_2 - 500",
            details["id"]: "", old["id"]: None}
    out = tickets.feature_findings(p, "S1", {"REQ-1": "REQ-1 FAILS verification: 2 failed"}, {}, "S1 QA round 1",
                                   own=lambda rid, t: said[t["id"]])
    assert out == [plans["id"], filter_["id"], old["id"]] and details["status"] == "done"  # its criteria pass
    assert plans["failures"][-1]["keys"] == ["test_req_1_1"] and filter_["failures"][-1]["keys"] == ["test_req_1_2"]
    assert "REQ-1 FAILS verification" in old["comments"][-1]["text"]  # no criteria of its own: the whole finding
    for t in (plans, filter_, old):
        t["status"] = "done"
    said.update({plans["id"]: "", filter_["id"]: "", old["id"]: ""})  # the check names no owner: all, as before
    assert len(tickets.feature_findings(p, "S1", {"REQ-1": "x"}, {}, "S1 QA round 2",
                                        own=lambda rid, t: said[t["id"]])) == 4


def _built_with_failures(p, runs=2):
    """A leaf that failed `runs` runs on its way to DONE."""
    a = tickets.add(p, "S1", "a", requirements=["REQ-1"], files=["a.py"])
    for _ in range(runs):
        a["status"] = "in_progress"
        tickets.retry(p, a["id"], "w", "step limit (80) reached", 9)
    for f in a.get("failures") or []:
        f["t"] -= 60  # well before it is done, whatever the clock's resolution
    tickets.qa_pass(p, a["id"], "QA")
    return a


def test_a_ticket_reopened_after_it_was_done_starts_its_ladder_again(p):
    """The recipe manager's TKT-21 failed two runs on its way to DONE. Feature QA sent it back a day later; its one
    run after that failed and it was FAILED for the user: "failed 4 times on the escalation ladder"."""
    a = _built_with_failures(p)
    tickets.qa_fail(p, a["id"], ["REQ-1 fails"], "S1 QA round 2")
    assert a["status"] == "ready" and budgets.since_grant(a, "failures") == 1 and a["qa_fails"] == 1
    assert ladder.step(a) == "leaf_again" and ticket_failures.failures_counted(a) == 1 and len(a["failures"]) == 3
    assert a["budget"]["grants"][0]["why"].startswith("reopened after it was done (S1 QA round 2)")
    tickets.qa_pass(p, a["id"], "QA")
    tickets.qa_fail(p, a["id"], ["REQ-1 fails"], "S1 QA round 3")  # once: sent back again it counts on
    assert budgets.since_grant(a, "failures") == 2 and len(a["budget"]["grants"]) == 1


def test_a_ticket_qa_sends_back_before_it_was_done_gets_no_new_budget(p):
    a = tickets.add(p, "S1", "a", files=["a.py"])
    tickets.retry(p, a["id"], "w", "step limit (80) reached", 9)
    tickets.set_status(p, a["id"], "assigned", "w")
    tickets.set_status(p, a["id"], "in_progress", "w")
    tickets.set_status(p, a["id"], "review", "w")
    tickets.set_status(p, a["id"], "qa", "qa")
    tickets.qa_fail(p, a["id"], ["sub adds"], "QA of TKT-1")
    assert budgets.since_grant(a, "failures") == 2 and a["budget"]["grants"] == []


def test_migrate_grants_tickets_reopened_before_the_rule_and_takes_back_the_ladders_give_up(p):
    a, b, c = _built_with_failures(p), _built_with_failures(p), _built_with_failures(p, runs=0)
    for t in (a, b, c):  # as the data was written before the rule: reopened without a grant
        t["status"] = "backlog"
        ticket_failures.record_failure(t, "qa", "REQ-1 fails")
        t["history"].append({"t": t["failures"][-1]["t"], "status": "backlog", "by": "qa", "note": "FAIL"})
    ticket_failures.record_failure(a, "run", "finish refused")
    tickets.give_up(p, a["id"], "scrum-master", ladder.why_user(a))
    assert a["status"] == "failed" and ladder.step(b) == "diagnose"
    tickets.migrate(p)
    assert a["status"] != "failed" and budgets.since_grant(a, "failures") == 2 and ladder.step(a) == "builder"
    assert "no longer count" in a["history"][-1]["note"] and a["granted"] == 2
    assert b["status"] != "failed" and ladder.step(b) == "leaf_again" and b["budget"]["grants"][0]["runs"] == 2
    assert c["budget"]["grants"] == []  # nothing before it was done
    before = [len(t["budget"]["grants"]) for t in (a, b, c)]
    tickets.migrate(p)
    assert [len(t["budget"]["grants"]) for t in (a, b, c)] == before


def test_an_open_repair_ticket_of_a_lane_halt_is_told_what_it_repairs_when_the_project_loads():
    """The recipe manager's TKT-135 was made before a repair recorded what the lane halted on."""
    p = {"plan": {"features": [{"id": "S1", "halts": []}]}, "tickets": []}
    a, b = tickets.add(p, "S1", "api"), tickets.add(p, "S1", "import")
    keys = [".loopsmith/acceptance/test_req_4.py::test_REQ_4_1_adds"]
    p["plan"]["features"][0]["halts"] = [{"keys": ["tests/test_x.py"], "tickets": [a["id"]], "settled": True},
                                         {"keys": keys, "tickets": [a["id"], b["id"]], "settled": True}]
    fix = tickets.add(p, "S1", "Repair: the id has no default", kind="bug", by="supervisor", priority="A")
    other = tickets.add(p, "S1", "Repair: something of its own", kind="bug", by="supervisor")
    for tid in (a["id"], b["id"]):
        tickets.link(p, fix["id"], "relates_to", tid)
    tickets.migrate(p)
    assert fix["repairs"] == keys and "repairs" not in other and "repairs" not in a
    fix["repairs"] = ["kept"]
    tickets.migrate(p)
    assert fix["repairs"] == ["kept"]


def test_the_planned_tickets_of_a_feature_nobody_started_are_cancelled_when_it_is_built_from_stubs(p):
    a, b, c = (tickets.add(p, "F1", name, "story")["id"] for name in ("a", "b", "c"))
    bug = tickets.add(p, "F1", "fails QA", "bug", by="qa")["id"]
    other = tickets.add(p, "F2", "other", "story")["id"]
    next(t for t in tickets.all_(p) if t["id"] == b)["status"] = "in_progress"
    assert tickets.supersede(p, "F1", "built from stubs") == [a, c]
    by = {t["id"]: t for t in tickets.all_(p)}
    assert [by[x]["status"] for x in (a, b, c, bug, other)] == \
        ["cancelled", "in_progress", "cancelled", "backlog", "backlog"]
    assert by[a]["history"][-1]["note"] == "built from stubs" and tickets.supersede(p, "F1", "again") == []


def test_a_container_whose_sub_tasks_are_all_superseded_goes_with_them(p):
    """The recipe manager's TKT-22: its six sub-tasks were cancelled, it became a leaf again and waited for a failed
    ticket. A container with a sub-task somebody works on stays, and so does one a worker tried as a leaf."""
    top = tickets.add(p, "F1", "dietary restrictions", "story")
    kids = [tickets.add(p, "F1", name, parent=top["id"])["id"] for name in ("filter", "mixed")]
    kept = tickets.add(p, "F1", "import", "story")
    work = tickets.add(p, "F1", "parse", parent=kept["id"])
    tickets.add(p, "F1", "store", parent=kept["id"])
    work["status"] = kept["status"] = top["status"] = "in_progress"
    assert tickets.supersede(p, "F1", "built from stubs") == [*kids, p["tickets"][-1]["id"], top["id"]]
    assert (top["status"], kept["status"], work["status"]) == ("cancelled", "in_progress", "in_progress")
    assert top["history"][-1] == {"t": top["history"][-1]["t"], "status": "cancelled", "by": "loopsmith",
                                  "note": "built from stubs"}
    assert tickets.hollow(p, "F1", "again") == []


def test_a_hollow_container_left_from_an_earlier_design_is_cancelled_later(p):
    top = tickets.add(p, "F1", "dietary restrictions", "story")
    kid = tickets.add(p, "F1", "filter", parent=top["id"])
    tried = tickets.add(p, "F1", "tried as a leaf", "story")
    gone = tickets.add(p, "F1", "its part", parent=tried["id"])
    kid["status"] = gone["status"] = "cancelled"
    top["status"], tried["attempts"] = "blocked", 1
    assert tickets.hollow(p, "F1", "built from stubs") == [top["id"]]
    assert (top["status"], tried["status"]) == ("cancelled", "backlog")

