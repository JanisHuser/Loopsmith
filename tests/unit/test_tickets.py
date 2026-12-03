import pytest

from app.project import tickets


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
    tickets.submit(p, a["id"], "worker-1", {"summary": "did a", "tests_run": ["pytest -q"]})
    assert "report" not in a and a["assignee"] == "worker-1"
    assert a["comments"][-1] == {"id": 1, "t": a["comments"][-1]["t"], "by": "worker-1",
                                 "text": "Report: did a\n\nTests run:\n- pytest -q", "kind": "report"}
    assert tickets.take(p, "S1", "worker-1")["id"] == b["id"]  # a delivered -> b ready
    assert [h["status"] for h in a["history"]] == ["backlog", "ready", "assigned", "in_progress", "review"]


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


def deliver(p, sid, *ts):
    for t in ts:
        tickets.set_status(p, t["id"], "review", "w")
    return tickets.to_qa(p, sid)


def test_qa_failure_reopens_the_same_ticket_with_the_finding(p):
    s1 = tickets.add(p, "S1", "story 1", "story", requirements=["REQ-1"])
    s2 = tickets.add(p, "S1", "story 2", "story", requirements=["REQ-2"])
    chore = tickets.add(p, "S1", "setup", "chore")
    assert deliver(p, "S1", s1, s2, chore) == [s1["id"], s2["id"], chore["id"]]
    tickets.apply_qa(p, "S1", passed={"REQ-1"}, failed={"REQ-2"}, gates_ok=True, round_no=1,
                     details={"REQ-2": "exit 1: boom"})
    assert states(p) == {s1["id"]: "done", s2["id"]: "reopened", chore["id"]: "done"}  # no new ticket
    assert s2["reopens"] == 1 and "findings" not in s2
    assert s2["comments"][0]["by"] == "qa" and s2["comments"][0]["kind"] == "finding"
    assert s2["comments"][0]["text"] == "QA round 1: REQ-2 FAILS.\nexit 1: boom"
    assert s2["history"][-1]["note"] == "FAIL in QA round 1: REQ-2"
    tickets.set_status(p, s2["id"], "qa", "fixer")  # fix delivered, still failing
    tickets.apply_qa(p, "S1", passed=set(), failed={"REQ-2"}, gates_ok=True, round_no=2)
    assert s2["status"] == "reopened" and s2["reopens"] == 2
    assert s2["comments"][-1]["text"] == "QA round 2: REQ-2 FAILS.\nREQ-2 fails QA"
    assert s1["status"] == "done"  # a done ticket whose story passed is left alone
    tickets.set_status(p, s2["id"], "qa", "fixer")
    tickets.apply_qa(p, "S1", passed={"REQ-1", "REQ-2"}, failed=set(), gates_ok=True, round_no=3)
    assert set(states(p).values()) == {"done"} and len(p["tickets"]) == 3


def test_a_done_ticket_whose_story_fails_later_is_reopened(p):
    s1 = tickets.add(p, "S1", "story 1", "story", requirements=["REQ-1"])
    deliver(p, "S1", s1)
    tickets.apply_qa(p, "S1", {"REQ-1"}, set(), True, 1)
    tickets.apply_qa(p, "S1", set(), {"REQ-1"}, True, 2)
    assert s1["status"] == "reopened"


def test_failure_reopens_the_topmost_owner_and_its_sub_tasks_wait(p):
    parent = tickets.add(p, "S1", "story", "story", requirements=["REQ-2"])
    a = tickets.add(p, "S1", "api", requirements=["REQ-2"], parent=parent["id"])
    b = tickets.add(p, "S1", "ui", parent=parent["id"])
    assert [t["id"] for t in tickets.owners(p, "S1", "REQ-2")] == [parent["id"]]
    deliver(p, "S1", a, b)
    assert parent["status"] == "qa"  # rolled up: all sub-tasks delivered, then forwarded with them
    tickets.apply_qa(p, "S1", set(), {"REQ-2"}, True, 1)
    assert (parent["status"], a["status"], b["status"]) == ("reopened", "qa", "done")
    tickets.set_status(p, parent["id"], "qa", "fixer")
    tickets.apply_qa(p, "S1", {"REQ-2"}, set(), True, 2)
    assert (parent["status"], a["status"]) == ("done", "done")


def test_a_container_is_done_only_when_all_its_children_are(p):
    top = tickets.add(p, "S1", "top")
    mid = tickets.add(p, "S1", "mid", parent=top["id"])
    leaf = tickets.add(p, "S1", "leaf", requirements=["REQ-1"], parent=mid["id"])
    deliver(p, "S1", leaf)
    assert (top["status"], mid["status"]) == ("qa", "qa")
    tickets.apply_qa(p, "S1", set(), set(), True, 1)  # REQ-1 not judged yet: the leaf waits, so do its parents
    assert (top["status"], mid["status"], leaf["status"]) == ("qa", "qa", "qa")
    tickets.apply_qa(p, "S1", {"REQ-1"}, set(), True, 2)
    assert (top["status"], mid["status"], leaf["status"]) == ("done", "done", "done")


def test_only_leaves_are_taken_and_containers_follow_their_children(p):
    top = tickets.add(p, "S1", "top", "story")
    a = tickets.add(p, "S1", "a", parent=top["id"])
    b = tickets.add(p, "S1", "b", "bug", parent=a["id"])  # any type can be a parent, at any depth
    assert tickets.take(p, "S1", "w")["id"] == b["id"]
    tickets.set_status(p, b["id"], "in_progress", "w")
    tickets.refresh(p, "S1")
    assert (top["status"], a["status"]) == ("in_progress", "in_progress")
    tickets.submit(p, b["id"], "w")
    assert tickets.take(p, "S1", "w") is None  # nothing left to build
    assert (top["status"], a["status"]) == ("review", "review")


def test_a_failure_nobody_owns_becomes_a_bug_linked_to_the_earlier_ticket(p):
    old = tickets.add(p, "S1", "story 1", "story", requirements=["REQ-1"])
    tickets.set_status(p, old["id"], "done", "qa")
    bug = tickets.file_bug(p, "S2", "REQ-1", "REQ-1 fails QA", "regressed", ["REQ-1"], 1)
    assert bug["sprint"] == "S2" and bug["links"] == [{"type": "regression_of", "ticket": old["id"]}]
    assert tickets.incoming(p, old["id"]) == [{"type": "regression_of", "ticket": bug["id"]}]
    assert tickets.owners(p, "S2", "REQ-1") == [bug]  # serves REQ-1, but bugs are never reopened
    tickets.set_status(p, bug["id"], "qa", "fixer")
    tickets.apply_qa(p, "S2", set(), {"REQ-1"}, True, 2)
    assert bug["status"] == "qa" and bug["reopens"] == 0


def test_bugs_are_taken_first(p):
    tickets.add(p, "S1", "a")
    bug = tickets.file_bug(p, "S1", "REQ-1", "REQ-1 fails", "x", ["REQ-1"], 1)
    assert bug["status"] == "ready" and tickets.take(p, "S1", "w")["id"] == bug["id"]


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
    assert a["links"] == [] and tickets.incoming(p, b["id"]) == []


def test_comments(p):
    a = tickets.add(p, "S1", "a")
    c = tickets.comment(p, a["id"], "user", "  please use Decimal ")
    tickets.comment(p, a["id"], "builder:TKT-1", "done, see calc.py")
    assert (c["id"], c["text"]) == (1, "please use Decimal") and len(a["comments"]) == 2
    with pytest.raises(ValueError):
        tickets.comment(p, a["id"], "user", "  ")
    with pytest.raises(KeyError):
        tickets.comment(p, "TKT-9", "user", "x")
    for i in range(22):
        tickets.comment(p, a["id"], "user", f"n{i}")
    text = tickets.thread_text(a)
    assert text.startswith("COMMENTS ON TKT-1 (oldest first):\n(4 earlier comment(s) not shown)\n[5] user: n2")
    assert "Comments: 24 — read them with read_comments." in tickets.brief(a)


def test_migrate_old_tickets(p):
    p["tickets"] = [{"id": "TKT-1", "status": "rework"}]
    tickets.migrate(p)
    assert p["tickets"][0] == {"id": "TKT-1", "status": "reopened", "parent": "", "links": [],
                               "reopens": 0, "comments": []}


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
                                "User stories: REQ-1\n\nComments: none yet.")
    assert tickets.listing(p, "S1").splitlines() == ["TKT-1 [backlog] story: Parse (REQ-1)",
                                                     "TKT-2 [backlog] task: CLI after TKT-1"]
    assert tickets.listing(p, "S9") == "(none)"


def test_brief_shows_the_tree_and_the_thread_holds_the_finding(p):
    top = tickets.add(p, "S1", "Calculator", "story")
    a = tickets.add(p, "S1", "Parse", requirements=["REQ-1"], parent=top["id"])
    b = tickets.add(p, "S1", "Tokens", parent=a["id"])
    tickets.reopen(p, a["id"], "REQ-1", "exit 1", 2)
    tickets.comment(p, a["id"], "user", "keep it small")
    text = tickets.brief(a, p)
    assert text.startswith("TICKET TKT-2 (task, reopened 1x): Parse\nPart of: TKT-1 Calculator\n")
    assert f"Sub-tasks:\n- {b['id']} [backlog] Tokens" in text
    assert "exit 1" not in text and text.endswith("Comments: 2 — read them with read_comments.")
    assert tickets.thread_text(a).splitlines()[1:] == ["[1] qa (finding): QA round 2: REQ-1 FAILS.", "exit 1",
                                                       "[2] user: keep it small"]
    assert tickets.pointer(a).startswith("TICKET TKT-2 (task): Parse\nStart by reading the ticket with read_task")
    assert tickets.listing(p, "S1").splitlines() == ["TKT-1 [backlog] story: Calculator",
                                                     "  TKT-2 [reopened] task: Parse (REQ-1)",
                                                     "    TKT-3 [backlog] task: Tokens"]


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


def test_hand_over_takes_any_leaf_and_frees_it_from_a_question(p):
    a = tickets.add(p, "S1", "a")
    b = tickets.add(p, "S1", "b", parent=a["id"])
    tickets.set_status(p, b["id"], "done", "qa")
    b["waiting_on"] = "CLR-1"
    with pytest.raises(ValueError, match="has sub-tasks"):
        tickets.hand_over(p, a["id"], "worker-1")
    t = tickets.hand_over(p, b["id"], "worker-1")
    assert (t["status"], t["assignee"], t["waiting_on"]) == ("assigned", "worker-1", "")
    assert t["history"][-1]["note"] == "given to the worker by the user"
    tickets.set_status(p, b["id"], "cancelled", "user")
    assert tickets.hand_over(p, a["id"], "worker-1")["status"] == "assigned"  # only cancelled sub-tasks left
    with pytest.raises(KeyError):
        tickets.hand_over(p, "TKT-9", "w")
