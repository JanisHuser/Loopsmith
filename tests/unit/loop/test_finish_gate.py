import pytest

from app.core import store
from app.agents import builder
from app.loop import finish_gate
from app.project import ticket_failures, tickets

from .. import plans

REQS = ["REQ-1", "REQ-2", "REQ-3"]


@pytest.fixture
def project(monkeypatch, tmp_path):
    """F1 is done (REQ-1 passed); TKT-2 completes REQ-2 of F2; REQ-3 belongs to another ticket."""
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    p = store.create_project("calc", "test")
    p["requirements"] = [{"id": r, "title": r, "description": "", "acceptance_criteria": [],
                          "verification": "automated", "priority": "must", "check": {"command": f"bash {r}.sh"}}
                         for r in REQS]
    p["plan"] = {"stack": "py", "contract": "c",
                 "features": [{"id": "F1", "goal": "a", "requirements": ["REQ-1"]},
                              {"id": "F2", "goal": "b", "requirements": ["REQ-2", "REQ-3"]}]}
    plans.fill(p["plan"], REQS)
    p["requirements"][0]["result"] = {"passed": True}
    next(f for f in p["plan"]["features"] if f["id"] == "F1")["status"] = "done"
    tickets.add(p, "F2", "api", requirements=["REQ-2"])
    tickets.add(p, "F2", "errors", requirements=["REQ-3"])
    store.save(p)
    for r in REQS:
        script(p["id"], r, "echo ok")
    return p["id"]


def script(pid, name, body):
    (store.workspace(pid) / f"{name}.sh").write_text(body + "\n")


def test_the_checks_qa_runs_on_the_ticket_pass(project):
    script(project, "REQ-3", "exit 1")  # not this ticket's: QA does not check it
    res = finish_gate.check(project, "TKT-1")
    assert res["passed"]
    assert "REQ-1 check: PASS (`bash REQ-1.sh`)" in res["text"] and "REQ-2 check: PASS" in res["text"]
    assert "REQ-3" not in res["text"]
    assert "tests: skipped" in res["text"]  # owed (no verification yet), but the plan has no test command


def test_a_failing_check_refuses_with_its_output_and_names_the_way_on(project):
    script(project, "REQ-1", "echo 'regression: add is broken'; exit 3")
    res = finish_gate.check(project, "TKT-1")
    assert not res["passed"] and "REQ-1 check: FAIL (exit 3)" in res["text"]
    assert "regression: add is broken" in res["text"]
    msg = finish_gate.refusal(res["text"])
    assert msg.startswith("error: finish refused") and "`disputed-check`" in msg
    assert "not locked" not in msg  # the unit tests did not fail: no word about updating them
    msg = finish_gate.refusal("tests: FAIL (`pytest -v` exit 1)\nFAILED tests/unit/test_x.py::test_not_implemented")
    assert "unit tests are not locked" in msg and "update that test" in msg and "fix the code instead" in msg
    assert "not yours to implement" in msg  # another feature's placeholder: adapt its test, not the feature


def test_the_unit_tests_block_only_when_the_ticket_owes_them(project):
    def change(p):
        p["plan"]["test"] = {"command": "echo '1 failed'; exit 1"}
        return p
    store.mutate(project, change)
    res = finish_gate.check(project, "TKT-1")
    assert not res["passed"] and "tests: FAIL" in res["text"] and "1 failed" in res["text"]

    def failing_before(p):
        tickets.get(p, "TKT-1")["gate_baseline"] = {"tests": False, "run": None}
        return p
    store.mutate(project, failing_before)  # the feature's to fix, not this ticket's
    res = finish_gate.check(project, "TKT-1")
    assert res["passed"] and "tests:" not in res["text"]


def test_a_ticket_waiting_on_the_user_is_not_checked(project):
    script(project, "REQ-2", "exit 1")

    def wait(p):
        tickets.get(p, "TKT-1")["waiting_on"] = ["CL-1"]
        return p
    store.mutate(project, wait)
    assert finish_gate.check(project, "TKT-1") == {"passed": True, "text": ""}


def test_a_missing_package_is_the_workers_to_add(project, monkeypatch):
    from app.agents import devops
    from app.workspace import phases
    monkeypatch.setattr(phases, "run_tests", lambda *a, **k: {
        "skipped": False, "passed": False, "exit": 2, "command": "pytest", "output": "No module named 'x'\n"
        "ModuleNotFoundError: No module named 'sqlalchemy'"})
    for on, what in ((True, "skill `environment`"), (False, "dependency file")):
        monkeypatch.setattr(devops, "on", lambda on=on: on)
        res = finish_gate.check(project, "TKT-1")
        assert not res["passed"] and "NOT INSTALLED: sqlalchemy" in res["text"] and what in res["text"]
        assert res["text"].startswith("FIRST: NOT INSTALLED: sqlalchemy")  # above the test output, where it is read


def test_tests_the_ticket_broke_are_not_an_old_problem(project):
    ws = store.workspace(project)
    (ws / "vendor.py").write_text("stub\n")
    store.git_commit(project, "TKT-9: before")
    (ws / "vendor.py").write_text("built\n")
    store.git_commit(project, "TKT-1: an earlier run")

    def change(p, was):
        p["plan"]["test"] = {"command": "echo 'FAILED tests/test_v.py::test_x'; exit 1"}
        tickets.get(p, "TKT-1")["gate_baseline"] = {"tests": was, "run": None}
        return p
    store.mutate(project, lambda p: change(p, True))
    text = finish_gate.check(project, "TKT-1")["text"]
    assert "failures are NOT old" in text and "M vendor.py (+1 -1)" in text and "undo_changes" in text
    assert set(ticket_failures.failure_keys(text)) == {"gate:tests", "tests/test_v.py::test_x"}
    store.mutate(project, lambda p: change(p, None))  # never verified before: nobody knows who broke them
    assert "NOT old" not in finish_gate.check(project, "TKT-1")["text"]


def test_backup_copies_the_ticket_added_refuse_the_finish(project):
    ws = store.workspace(project)
    (ws / "recipe.py").write_text("a\n")
    store.git_commit(project, "TKT-9: before")
    (ws / "recipe.py").write_text("b\n")
    (ws / "recipe.py.backup").write_text("a\n")
    (ws / "notes.txt").write_text("fine\n")
    store.git_commit(project, "TKT-1: an earlier run")
    res = finish_gate.check(project, "TKT-1")
    assert not res["passed"] and "backup copies: FAIL" in res["text"] and "recipe.py.backup" in res["text"]
    assert "notes.txt" not in res["text"] and "undo_changes" in res["text"]
    (ws / "recipe.py.backup").unlink()
    store.git_commit(project, "TKT-1: removed it")
    assert finish_gate.check(project, "TKT-1")["passed"]


def test_a_failing_check_says_whose_it_is(project):
    # TKT-60: a worker took REQ-1's failing check for its own job and edited around it for three runs
    script(project, "REQ-1", "exit 1")
    script(project, "REQ-2", "exit 1")
    text = finish_gate.check(project, "TKT-1")["text"]
    assert f"REQ-1 check: FAIL (exit 1) (`bash REQ-1.sh`) {builder.REGRESSION}" in text
    assert f"REQ-2 check: FAIL (exit 1) (`bash REQ-2.sh`) {finish_gate.OWN}" in text
    assert builder.REGRESSED.findall(text) == ["REQ-1"]
    assert set(ticket_failures.failure_keys(text)) >= {"REQ-1", "REQ-2"}


def test_the_worker_is_told_up_front_what_its_finish_checks(project):
    text = finish_gate.listing(project, "TKT-1")
    assert "- REQ-1 check: `bash REQ-1.sh` (passed before this ticket: must keep passing)" in text
    assert "- REQ-2 check: `bash REQ-2.sh` (this ticket completes it)" in text
    assert "REQ-3" not in text and "the unit tests (no test command yet)" in text and "backup copies" in text
    assert finish_gate.listing(project, "TKT-99") == ""


def unit_tests(monkeypatch, said):
    """The unit tests of the project fail with said[0], and pass when there is none."""
    from app.workspace import phases
    monkeypatch.setattr(phases, "run_tests", lambda *a, **k: {
        "skipped": False, "passed": not said, "exit": int(bool(said)), "command": "pytest", "output": "".join(said)})


def test_a_refusal_names_first_the_later_feature_a_test_of_the_ticket_asks_for(project, monkeypatch):
    """The architecture of a small library got a ticket "integration tests for complete functionality": its own test
    called a function a later feature builds, and the worker's run ended on the same refusal twice."""
    said = ["E   NotImplementedError: not implemented yet (F2)"]
    unit_tests(monkeypatch, said)
    store.mutate(project, lambda p: tickets.get(p, "TKT-1").update(feature="F0"))  # a ticket of the architecture
    text = finish_gate.check(project, "TKT-1")["text"]
    assert text.startswith("FIRST: a test ran into the placeholder of F2 (\"not implemented yet (F2)\")")
    assert "checks only what this ticket delivers" in text and "`disputed-check`" in text
    for own_or_done in ("F0", "F1"):  # the ticket's own feature, and one that is finished: a gap, not later work
        said[0] = f"E   NotImplementedError: not implemented yet ({own_or_done})"
        assert "FIRST" not in finish_gate.check(project, "TKT-1")["text"]


def test_a_refusal_names_first_the_route_the_tickets_test_never_reaches(project, monkeypatch):
    """Four leaves of the recipe manager were to serve GET /api/v1/recipes/import, declared below
    /api/v1/recipes/{recipe_id}: each test got that route's 500, three were FAILED for the user, and the supervisor
    called the database error unrelated."""
    said = ["GET /recipes/import: E   assert 500 == 200"]
    unit_tests(monkeypatch, said)
    ws = store.workspace(project)
    main = ('@app.get("/recipes/{recipe_id}")\ndef read(recipe_id): ...\n\n\n'
            '@app.get("/recipes/search")\ndef search(): ...\n\n\n@app.get("/recipes/import")\ndef page(): ...\n')
    (ws / "main.py").write_text(main)
    res = finish_gate.check(project, "TKT-1")
    assert not res["passed"]
    assert res["text"].startswith("FIRST: a route this ticket's checks call is never reached")
    assert "- main.py:9: GET /recipes/import is never reached." in res["text"] and "above line 1" in res["text"]
    assert "/recipes/search is never" not in res["text"]  # not what this ticket is about
    (ws / "main.py").write_text(main.replace("@app.get(\"/recipes/import\")\ndef page(): ...\n", ""))
    assert "never reached" not in finish_gate.check(project, "TKT-1")["text"]  # nothing to say: only the failure
    (ws / "main.py").write_text(main)
    said.clear()
    res = finish_gate.check(project, "TKT-1")
    assert res["passed"] and "never reached" not in res["text"]  # said with a refusal, never a reason for one


def test_a_ticket_whose_playbook_change_breaks_the_run_is_told_to_put_it_back(project, monkeypatch):
    """TKT-11: its code was done, its own base.yml (python3.12 from apt) failed, and nobody said so."""
    from app.workspace import phases
    ws = store.workspace(project)
    (ws / "ansible").mkdir()
    (ws / "ansible" / "base.yml").write_text("- hosts: localhost\n")
    store.git_commit(project, "TKT-9: before")
    (ws / "ansible" / "base.yml").write_text("- hosts: localhost\n  tasks: [{apt: {name: python3.12}}]\n")
    store.git_commit(project, "TKT-1: an earlier run")

    def owes_run(p):
        p["plan"]["run"] = {"start": "uvicorn app.main:app", "smoke": "true"}
        tickets.get(p, "TKT-1")["gate_baseline"] = {"tests": False, "run": True}
        return p
    store.mutate(project, owes_run)
    failed_run = {"skipped": False, "passed": False, "stage": "start", "output": "", "log": "Could not import",
                  "detail": "the app exited during start-up (exit 3); this sandbox's playbooks failed when it was "
                            "created, so what they install may be missing"}
    monkeypatch.setattr(phases, "run_app", lambda *a, **k: dict(failed_run))
    text = finish_gate.check(project, "TKT-1")["text"]
    assert "this ticket changed them: ansible/base.yml" in text and "undo_changes (paths: ansible/base.yml)" in text
    assert text.startswith("FIRST: The sandbox's playbooks failed")
    monkeypatch.setattr(phases, "run_app", lambda *a, **k: {**failed_run, "detail": "the app exited (exit 3)"})
    assert "this ticket changed them" not in finish_gate.check(project, "TKT-1")["text"]  # not the playbooks


def test_a_check_that_cannot_pass_is_not_held_against_the_ticket(project):
    """A worker cannot fix a check that cannot pass whatever the code does, and its finish is not refused over it."""
    acc = store.workspace(project) / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True, exist_ok=True)
    (acc / "test_req_2.py").write_text("URL = 'http://localhost:8000'\n\n\ndef test_REQ_2_1_lists():\n"
                                       "    import requests\n    assert requests.get(URL).ok\n")

    def change(p):
        p["requirements"][1]["check"] = {"command": "python -m pytest -q .loopsmith/acceptance/test_req_2.py"}
    store.mutate(project, change)  # the plan has no start command: nobody starts the app the test calls
    res = finish_gate.check(project, "TKT-1")
    assert res["passed"] and "REQ-1 check: PASS" in res["text"]
    assert "REQ-2 check: NOT RUN (`python -m pytest -q .loopsmith/acceptance/test_req_2.py`)" in res["text"]
    assert "not held against this ticket" in res["text"]


def criteria_result(failing, passing=()):
    out = "\n".join(f"FAILED t.py::test_{c.replace('-', '_').replace('.', '_')}_x - got 500 for {c}" for c in failing)
    return {"exit": 1, "passed": False, "output": out, "summary": "",
            "criteria": {"passed": False, "by": "criteria",
                         "criteria": {**{c: False for c in failing}, **{c: True for c in passing}}}}


GREEN = {"exit": 0, "passed": True, "output": "", "summary": "", "criteria": {}}


def test_an_acceptance_check_named_in_the_shell_is_run_as_qa_runs_it(project, monkeypatch):
    """The recipe manager's TKT-134 repaired what failed REQ-2's check and had no requirement of its own: it asked
    for REQ-2's test and was answered with its own gate, "All of it passes"."""
    ran = []

    def run_check(ws, req, plan=None):
        ran.append(req["id"])
        return {**criteria_result(["REQ-3.1"]), "summary": "1 of 2 criteria"} if req["id"] == "REQ-3" else GREEN
    monkeypatch.setattr(finish_gate.verify, "run_check", run_check)
    store.mutate(project, lambda p: [r["check"].update(command=f"pytest .loopsmith/acceptance/test_{r['id']}.py -q")
                                     for r in p["requirements"]] and p)
    out = finish_gate.by_hand(project, "TKT-1", "cd /ws && pytest -v .loopsmith/acceptance/test_REQ-3.py::test_x")
    assert ran == ["REQ-3"] and out.startswith("REQ-3 check: FAIL (exit 1)") and "[1 of 2 criteria]" in out
    assert "got 500 for REQ-3.1" in out and out.endswith(finish_gate.BY_HAND)
    told = finish_gate.by_hand(project, "TKT-1", "pytest .loopsmith/acceptance/test_REQ-3.py", finish_gate.HELD_TO)
    assert told.endswith("run_checks runs exactly that.")  # a worker; a judge has no finish
    assert finish_gate.by_hand(project, "TKT-1", "pytest .loopsmith/acceptance/test_REQ-1.py").startswith(
        "REQ-1 check: PASS")
    assert finish_gate.by_hand(project, "TKT-1", "pytest .loopsmith/acceptance/") == ""  # no check named: the gate
    assert finish_gate.by_hand(project, "", "pytest .loopsmith/acceptance/test_REQ-1.py").startswith(
        "REQ-1 check: PASS")  # the judge of a requirement: no ticket


def test_what_the_app_logged_is_kept_when_a_failing_check_is_shortened():
    """The vendor bug's worker read "expected 201, got 500" for seven criteria; the app's reason was cut off."""
    app = "What the app logged while the check ran:\nPOST /api/v1/vendors/ 500 (7x)\nno such table: vendors"
    tests = "\n".join(f"FAILED t.py::test_REQ_4_{i}_x - AssertionError: Expected 200/201, got 500 {'.' * 300}"
                      for i in range(1, 15))
    out = finish_gate.failing_output({"output": f"{tests}\n{app}", "app": app})
    assert out.endswith(app) and len(out) < len(tests) / 2 and "test_REQ_4_1_x" in out
    short = "FAILED t.py::test_x - boom"
    assert finish_gate.failing_output({"output": short, "app": ""}) == short
    assert finish_gate.failing_output({"output": short}) == short


def test_a_ticket_that_breaks_the_design_is_refused_with_the_way_on(project, monkeypatch):
    from app.loop import stubfill
    ws = store.workspace(project)
    (ws / "calc.py").write_text('def add(a: int, b: int) -> int:\n    """Return a + b."""\n    return a + b\n')
    from app.workspace import stubs
    stub = {"file": "calc.py", "state": "filled", "signature": stubs.read(ws)[0].signature, "check": "true",
            "system": "s", "story": "F2", "calls": []}
    store.mutate(project, lambda p: p.update(stub_plan={"stubs": {"calc.py:add": stub}, "links": {}, "calls": {},
                                                        "typecheck": ""}))
    assert finish_gate.check(project, "TKT-1")["passed"]
    monkeypatch.setattr(stubfill, "kept", lambda pid, changed: ["calc.py:add is gone. Put it back."])
    res = finish_gate.check(project, "TKT-1")
    assert not res["passed"] and "design: FAIL" in res["text"] and "- calc.py:add is gone" in res["text"]
