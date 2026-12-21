from app.project import shared_failures, tickets


def _project(n=3):
    p = {"tickets": []}
    for i in range(n):
        tickets.add(p, "F1", f"repo {i}")
    tickets.add(p, "F2", "other feature")
    return p


def _fail(t, text, at):
    tickets.record_failure(t, "run", text)
    t["failures"][-1]["t"] = at


def test_two_tickets_missing_the_same_module_share_a_failure():
    p = _project()
    a, b, c, other = p["tickets"]
    _fail(a, "ModuleNotFoundError: No module named 'sqlalchemy'", 10)
    _fail(b, "no progress: finish was refused twice (gate:tests, missing:sqlalchemy, tests/test_db.py)", 11)
    _fail(c, "FAILED tests/test_c.py::test_one", 12)
    _fail(other, "No module named 'sqlalchemy'", 13)  # another feature's lane
    assert shared_failures.shared(p, "F1") == (["missing:sqlalchemy"], [a["id"], b["id"]])


def test_different_own_tests_failing_are_no_shared_cause():
    p = _project()
    a, b, *_ = p["tickets"]
    _fail(a, "tests: FAIL\nFAILED tests/test_a.py::test_x", 10)
    _fail(b, "tests: FAIL\nFAILED tests/test_b.py::test_y\nstep limit (60) reached", 11)
    assert shared_failures.shared(p, "F1") == ([], [])


def test_the_same_failing_test_or_a_broken_app_is_shared():
    p = _project()
    a, b, c, _ = p["tickets"]
    _fail(a, "FAILED tests/test_db.py::test_connect", 10)
    _fail(b, "FAILED tests/test_db.py::test_connect", 11)
    _fail(c, "run: FAIL", 12)
    _fail(a, "run: FAIL", 13)
    keys, tids = shared_failures.shared(p, "F1")
    assert keys == ["gate:run", "tests/test_db.py::test_connect"] and tids == [a["id"], b["id"], c["id"]]


def test_failures_before_the_last_halt_and_closed_tickets_do_not_count():
    p = _project()
    a, b, c, _ = p["tickets"]
    _fail(a, "No module named 'yaml'", 10)
    _fail(b, "No module named 'yaml'", 11)
    assert shared_failures.shared(p, "F1", since=11) == ([], [])
    _fail(c, "No module named 'yaml'", 12)
    assert shared_failures.shared(p, "F1", since=11) == ([], [])  # one ticket since the halt
    a["status"] = "done"
    assert shared_failures.shared(p, "F1") == (["missing:yaml"], [b["id"], c["id"]])
    b["status"] = "failed"  # it gave up on the same wall: still counts
    assert shared_failures.shared(p, "F1") == (["missing:yaml"], [b["id"], c["id"]])


def test_halting_off_or_a_higher_threshold():
    p = _project()
    a, b, c, _ = p["tickets"]
    for i, t in enumerate((a, b)):
        _fail(t, "No module named 'yaml'", 10 + i)
    assert shared_failures.shared(p, "F1", at_least=0) == ([], [])
    assert shared_failures.shared(p, "F1", at_least=3) == ([], [])
    _fail(c, "No module named 'yaml'", 20)
    assert shared_failures.shared(p, "F1", at_least=3)[1] == [a["id"], b["id"], c["id"]]


def test_a_reason_names_its_file_and_only_reasons_that_count_are_shared():
    assert shared_failures.file_of("tests/test_db.py::test_connect") == "tests/test_db.py"
    assert shared_failures.file_of("test_db.py") == "test_db.py"
    no_file = ("missing:sqlalchemy", "gate:run", "REQ-3", "env:playbooks")
    assert [shared_failures.file_of(k) for k in no_file] == [""] * 4
    p = _project()
    a, b, _, _ = p["tickets"]
    _fail(a, "FAILED tests/test_db.py::test_connect\nNo module named 'sqlalchemy'", 10)
    _fail(b, "FAILED tests/test_db.py::test_connect\nNo module named 'sqlalchemy'", 11)
    keys, tids = shared_failures.shared(p, "F1", counts=lambda k: not shared_failures.file_of(k))
    assert keys == ["missing:sqlalchemy"] and tids == [a["id"], b["id"]]


def test_the_id_of_a_requirement_is_no_shared_cause():
    """A feature's QA round sends a failing requirement back to its tickets, each for its own criteria: what they
    share is the requirement, not what is broken."""
    p = _project()
    a, b, _, _ = p["tickets"]
    _fail(a, "REQ-2: this ticket's criteria REQ-2.1 FAIL the acceptance check\nFAILED acc/test_req_2.py::test_2_1", 10)
    _fail(b, "REQ-2: this ticket's criteria REQ-2.4 FAIL the acceptance check\nFAILED acc/test_req_2.py::test_2_4", 11)
    assert "REQ-2" in a["failures"][-1]["keys"]
    assert shared_failures.shared(p, "F1") == ([], [])
    _fail(b, "FAILED acc/test_req_2.py::test_2_1", 12)
    assert shared_failures.shared(p, "F1") == (["acc/test_req_2.py::test_2_1"], [a["id"], b["id"]])
