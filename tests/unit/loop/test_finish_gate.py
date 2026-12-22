import pytest

from app.core import store
from app.agents import builder
from app.loop import finish_gate
from app.project import feature_plan, ticket_failures, tickets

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
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [],
                 "features": [{"id": "F1", "goal": "a", "requirements": ["REQ-1"]},
                              {"id": "F2", "goal": "b", "requirements": ["REQ-2", "REQ-3"]}]}
    feature_plan.normalize(p["plan"], REQS)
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


@pytest.mark.parametrize("test, command", [
    ("tests/test_pdf.py::test_parses_title", "python3 -m pytest -q -rA tests/test_pdf.py::test_parses_title"),
    ("tests/test_pdf.py", "python3 -m pytest -q -rA tests/test_pdf.py"),
    ("test/pdf.test.js::parses a title", "node --test --test-name-pattern='parses a title' test/pdf.test.js"),
    ("test/pdf.test.mjs::parse(x)", "node --test --test-name-pattern='parse\\(x\\)' test/pdf.test.mjs"),
    ("test/pdf.test.ts", "node --test test/pdf.test.ts")])
def test_a_done_when_test_runs_on_its_own(test, command):
    assert finish_gate.done_when_command(test) == command


def leaf(pid, done_when):
    def change(p):
        tickets.get(p, "TKT-1").update(files=["calc.py"], criteria=["REQ-2.1"], done_when=done_when)
        return p
    store.mutate(pid, change)


def test_a_leaf_owes_its_done_when_tests(project, monkeypatch):
    ran = []
    monkeypatch.setattr(finish_gate, "run_shell", lambda cmd, ws, timeout: ran.append(cmd) or
                        ((0, "PASSED") if "test_ok" in cmd else (1, "FAILED tests/test_calc.py::test_bad")))
    ws = store.workspace(project)
    (ws / "tests").mkdir()
    (ws / "tests/test_calc.py").write_text("def test_ok(): pass\n")
    leaf(project, ["tests/test_calc.py::test_ok", "tests/test_calc.py::test_bad", "tests/test_div.py::test_div"])
    res = finish_gate.check(project, "TKT-1")
    assert not res["passed"]
    assert "done_when tests/test_calc.py::test_ok: PASS" in res["text"]
    assert "done_when tests/test_calc.py::test_bad: FAIL (exit 1)" in res["text"]
    assert finish_gate.LEAF_OWN in res["text"]
    assert "done_when tests/test_div.py::test_div: FAIL (missing)" in res["text"]
    assert "write this test first" in res["text"]
    assert len(ran) == 2  # a missing file is not run
    listing = finish_gate.listing(project, "TKT-1")
    assert "- done_when tests/test_calc.py::test_bad: `python3 -m pytest -q -rA tests/test_calc.py::test_bad`" \
        in listing


def test_a_refusal_names_first_the_later_feature_a_test_of_the_ticket_asks_for(project, monkeypatch):
    """The architecture of a small library got a ticket "integration tests for complete functionality": its own test
    called a function a later feature builds, and the worker's run ended on the same refusal twice."""
    said = ["E   NotImplementedError: not implemented yet (F2)"]
    monkeypatch.setattr(finish_gate, "run_shell", lambda cmd, ws, timeout: (1, said[0]))
    ws = store.workspace(project)
    (ws / "tests").mkdir()
    (ws / "tests/test_all.py").write_text("def test_workflow():\n    scale()\n")

    leaf(project, ["tests/test_all.py::test_workflow"])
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
    monkeypatch.setattr(finish_gate, "run_shell", lambda cmd, ws, timeout: (1, "E   assert 500 == 200"))
    ws = store.workspace(project)
    (ws / "tests").mkdir()
    (ws / "tests/test_view.py").write_text('def test_page(client):\n    assert client.get("/recipes/import")\n')
    main = ('@app.get("/recipes/{recipe_id}")\ndef read(recipe_id): ...\n\n\n'
            '@app.get("/recipes/search")\ndef search(): ...\n\n\n@app.get("/recipes/import")\ndef page(): ...\n')
    (ws / "main.py").write_text(main)
    leaf(project, ["tests/test_view.py::test_page"])
    res = finish_gate.check(project, "TKT-1")
    assert not res["passed"]
    assert res["text"].startswith("FIRST: a route this ticket's checks call is never reached")
    assert "- main.py:9: GET /recipes/import is never reached." in res["text"] and "above line 1" in res["text"]
    assert "/recipes/search is never" not in res["text"]  # not what this ticket is about
    (ws / "main.py").write_text(main.replace("@app.get(\"/recipes/import\")\ndef page(): ...\n", ""))
    assert "never reached" not in finish_gate.check(project, "TKT-1")["text"]  # nothing to say: only the failure
    (ws / "main.py").write_text(main)
    monkeypatch.setattr(finish_gate, "run_shell", lambda cmd, ws, timeout: (0, "PASSED"))
    res = finish_gate.check(project, "TKT-1")
    assert res["passed"] and "never reached" not in res["text"]  # said with a refusal, never a reason for one


def test_a_leafs_worker_is_told_where_its_tests_stand_before_its_first_step(project, monkeypatch):
    """A run on the 8B waited 17 minutes for the GPU, then read the same lines 19 times in 26 seconds and ended
    without having run a test."""
    ran = []
    monkeypatch.setattr(finish_gate.deps, "install", lambda ws: ran.append("deps") or None)
    monkeypatch.setattr(finish_gate, "run_shell", lambda cmd, ws, timeout: ran.append(cmd) or (
        (0, "PASSED") if "test_ok" in cmd else (1, "E   assert add(2, 3) == 5\ntests/test_calc.py:4: AssertionError")))
    ws = store.workspace(project)
    (ws / "tests").mkdir()
    (ws / "tests/test_calc.py").write_text("def test_ok(): pass\n")
    leaf(project, ["tests/test_calc.py::test_ok", "tests/test_calc.py::test_bad", "tests/test_div.py::test_div"])
    said = finish_gate.standing(project, "TKT-1")
    assert said.startswith(finish_gate.STANDS + "\ndone_when tests/test_calc.py::test_ok: PASS")
    assert "done_when tests/test_calc.py::test_bad: FAIL (exit 1)" in said and "E   assert add(2, 3) == 5" in said
    assert "done_when tests/test_div.py::test_div: FAIL (missing)" in said and "write this test first" in said
    assert said.endswith(finish_gate.STANDS_RED) and "edit_file" in said
    assert ran[0] == "deps" and len(ran) == 3  # the dependencies first, as run_tests does; a missing file is not run
    leaf(project, ["tests/test_calc.py::test_ok"])
    said = finish_gate.standing(project, "TKT-1")
    assert said.endswith(finish_gate.STANDS_GREEN) and "do not write it again" in said and "FAIL" not in said


def test_a_ticket_without_tests_of_its_own_is_told_nothing_about_them(project, monkeypatch):
    monkeypatch.setattr(finish_gate, "run_shell", lambda *a, **k: pytest.fail("nothing to run"))
    assert finish_gate.standing(project, "TKT-1") == "" and finish_gate.standing(project, "TKT-404") == ""


def test_a_node_test_name_that_matches_nothing_fails(project, monkeypatch):
    monkeypatch.setattr(finish_gate, "run_shell", lambda cmd, ws, timeout: (0, "ℹ tests 0\nℹ pass 0\n"))
    (store.workspace(project) / "calc.test.js").write_text("")
    ok, line = finish_gate.done_when(store.workspace(project), "calc.test.js::adds")
    assert not ok and "FAIL (not found)" in line and "with exactly that name" in line


def test_a_ticket_that_is_no_leaf_owes_no_done_when_tests(project):
    store.mutate(project, lambda p: tickets.get(p, "TKT-1").update(done_when=["tests/x.py::test_x"]) or p)
    assert "done_when" not in finish_gate.check(project, "TKT-1")["text"]
    assert "done_when" not in finish_gate.listing(project, "TKT-1")



@pytest.mark.parametrize("plan_test, cmd", [
    ("", "python3 -m pytest -q -rA tests/test_a.py::test_x"),
    ("npm test", "python3 -m pytest -q -rA tests/test_a.py::test_x"),
    (".venv/bin/python -m pytest -q tests", ".venv/bin/python -m pytest -q -rA tests/test_a.py::test_x"),
    ("cd backend && uv run pytest -q", "cd backend && uv run pytest -q -rA tests/test_a.py::test_x"),
])
def test_a_done_when_test_runs_the_way_the_plan_runs_pytest(plan_test, cmd):
    assert finish_gate.done_when_command("tests/test_a.py::test_x", plan_test) == cmd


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


def test_a_done_when_that_names_the_code_file_is_found_by_the_tests_name(project, monkeypatch):
    """The recipe manager's TKT-46 owed src/app/db/vendor_repository.py::test_import_log_storage: pytest exit 4."""
    ran = []
    monkeypatch.setattr(finish_gate, "run_shell", lambda cmd, ws, timeout: ran.append(cmd) or (0, "PASSED"))
    ws = store.workspace(project)
    (ws / "src").mkdir()
    (ws / "src/repo.py").write_text("def store(): pass\n")
    ok, line = finish_gate.done_when(ws, "src/repo.py::test_log_storage")
    assert not ok and "FAIL (missing)" in line and "is the code, not a test file" in line and "under tests/" in line
    assert not ran
    (ws / "tests").mkdir(exist_ok=True)
    (ws / "tests/test_repo_logging.py").write_text("def test_log_storage():\n    assert True\n")
    ok, line = finish_gate.done_when(ws, "src/repo.py::test_log_storage")
    assert ok and "(in tests/test_repo_logging.py)" in line
    assert ran == ["python3 -m pytest -q -rA tests/test_repo_logging.py::test_log_storage"]
    (ws / "tests/test_other.py").write_text("def test_log_storage():\n    assert True\n")
    assert not finish_gate.done_when(ws, "src/repo.py::test_log_storage")[0]  # two of that name: nobody guesses


def test_a_done_when_test_written_as_a_method_of_a_test_class_is_the_same_test(project, monkeypatch):
    """The recipe manager's TKT-60: tests/test_mobile_ui.py::test_import_ui_responsive was in class
    TestMobileImportUI, pytest answered exit 4, and the ticket failed its whole ladder on it."""
    ran = []
    monkeypatch.setattr(finish_gate, "run_shell", lambda cmd, ws, timeout: ran.append(cmd) or
                        ((0, "PASSED") if "TestUI::test_fits" in cmd else (4, "ERROR: not found")))
    ws = store.workspace(project)
    (ws / "tests").mkdir(exist_ok=True)
    (ws / "tests/test_ui.py").write_text("class TestUI:\n    def test_fits(self):\n        assert True\n")
    ok, line = finish_gate.done_when(ws, "tests/test_ui.py::test_fits")
    assert ok and "PASS" in line and ran[-1].endswith("tests/test_ui.py::TestUI::test_fits")
    ok, line = finish_gate.done_when(ws, "tests/test_ui.py::test_missing")
    assert not ok and "FAIL (exit 4)" in line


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
            "criteria": {"passed": False, "by": "criteria", "later": [],
                         "criteria": {**{c: False for c in failing}, **{c: True for c in passing}}}}


GREEN = {"exit": 0, "passed": True, "output": "", "summary": "", "criteria": {}}


def own_leaf(project, monkeypatch, criteria, failing):
    store.mutate(project, lambda p: tickets.get(p, "TKT-1").update(files=["calc.py"], criteria=criteria) or p)
    monkeypatch.setattr(finish_gate.verify, "run_check", lambda ws, req, later=None, plan=None: (
        criteria_result(failing.get(req["id"]), ["REQ-9.9"]) if failing.get(req["id"]) else GREEN))


def test_the_last_leaf_of_a_requirement_is_held_to_its_own_criteria_and_no_others(project, monkeypatch):
    """The recipe manager's TKT-42: its own three criteria passed, its done_when tests and the unit tests passed, and
    its finish was refused for eight criteria of tickets that were done."""
    own_leaf(project, monkeypatch, ["REQ-2.3"], {"REQ-2": ["REQ-2.1", "REQ-2.2"]})
    res = finish_gate.check(project, "TKT-1", set())
    assert res["passed"], res["text"]
    assert "REQ-2 check: PASS for this ticket's criteria" in res["text"]
    assert "REQ-2 check: FAIL for REQ-2.1, REQ-2.2" in res["text"] and "not held against it" in res["text"]
    assert not [t for t in tickets.for_feature(store.load(project), "F2") if t["type"] == "bug"]  # QA files it
    own_leaf(project, monkeypatch, ["REQ-2.3"], {"REQ-2": ["REQ-2.1", "REQ-2.3"]})
    for asked in (set(), {"REQ-2"}, None):  # it completes REQ-2: its own criterion is held every time
        res = finish_gate.check(project, "TKT-1", asked)
        assert not res["passed"] and "REQ-2 check: FAIL for REQ-2.3 (this ticket's own criteria" in res["text"]
        assert "got 500 for REQ-2.3" in res["text"] and "got 500 for REQ-2.1" not in res["text"]
        assert "FAIL for REQ-2.1 (`bash REQ-2.sh`). They are not criteria of this ticket" in res["text"]
        assert "call finish again" not in res["text"]


def test_a_leaf_is_asked_once_a_run_for_its_own_criteria_while_other_tickets_are_open(project, monkeypatch):
    """Of the 25 criteria of the recipe manager's REQ-2 and REQ-4, 19 failed the check, 17 of them criteria of
    tickets that were done on unit tests with a mocked database: one route that answered 500 took seven with it."""
    store.mutate(project, lambda p: tickets.add(p, "F2", "more", requirements=["REQ-2"]) and p)
    own_leaf(project, monkeypatch, ["REQ-2.3"], {"REQ-2": ["REQ-2.1", "REQ-2.3"]})
    assert "REQ-2 check, for REQ-2.3: `bash REQ-2.sh`" in finish_gate.listing(project, "TKT-1")
    asked: set[str] = set()
    res = finish_gate.check(project, "TKT-1", asked)
    assert not res["passed"] and "REQ-2 check: FAIL for REQ-2.3 (this ticket's own criteria" in res["text"]
    assert "(TKT-3 is still open), call finish again" in res["text"] and "REQ-2.1" not in res["text"].split("`:")[0]
    assert asked == {"REQ-2"}
    res = finish_gate.check(project, "TKT-1", asked)  # the same run's next finish
    assert res["passed"] and "REQ-2.3 of this ticket still FAIL" in res["text"] and "TKT-3 is" in res["text"]
    assert finish_gate.check(project, "TKT-1")["passed"]  # after the merge: said, not held
    assert not finish_gate.check(project, "TKT-1", set())["passed"]  # run_checks, and the next run
    own_leaf(project, monkeypatch, ["REQ-2.3"], {"REQ-2": ["REQ-2.1"]})  # the others' fail, its own passes
    res = finish_gate.check(project, "TKT-1", set())
    assert res["passed"] and "REQ-2 check: PASS for this ticket's criteria" in res["text"]
    assert "REQ-2.1" not in res["text"]


def test_a_lane_halts_repair_is_held_to_what_the_lane_halted_on(project, monkeypatch):
    """The recipe manager's vendor lane halted on six tests of REQ-4's check ("no such table: vendors"). Its repair
    ticket followed a diagnosis that named another defect, changed a column's default and passed its finish gate,
    which held a ticket without a requirement to no check."""
    acc = ".loopsmith/acceptance/test_req_3.py"

    def change(p):
        p["requirements"][2]["check"] = {"command": f"python -m pytest -q {acc}"}
        fix = tickets.add(p, "F2", "Repair: the id has no default", kind="bug", by="supervisor", priority="A")
        fix["repairs"] = [f"{acc}::test_REQ_3_1_adds", f"{acc}::test_REQ_3_4_lists", "tests/test_api.py::test_x"]
        return fix["id"]
    tid = store.mutate(project, change)
    assert finish_gate.repairs(store.load(project), tickets.get(store.load(project), tid)) == {
        "REQ-3": ["REQ-3.1", "REQ-3.4"]}
    assert finish_gate.repairs(store.load(project), tickets.get(store.load(project), "TKT-1")) == {}
    assert (f"- REQ-3 check, for REQ-3.1, REQ-3.4: `python -m pytest -q {acc}` (what the lane halted on"
            in finish_gate.listing(project, tid))
    now = {"REQ-3": ["REQ-3.1", "REQ-3.2"]}
    monkeypatch.setattr(finish_gate.verify, "run_check", lambda ws, req, later=None, plan=None: (
        criteria_result(now.get(req["id"]), ["REQ-3.4"]) if now.get(req["id"]) else GREEN))
    res = finish_gate.check(project, tid)
    assert not res["passed"] and "REQ-3 check: FAIL for REQ-3.1 (`" in res["text"], res["text"]
    assert "this ticket is the repair" in res["text"] and "got 500 for REQ-3.1" in res["text"]
    now["REQ-3"] = ["REQ-3.2"]  # what the lane halted on passes; the criterion that still fails is another ticket's
    res = finish_gate.check(project, tid)
    assert res["passed"] and "REQ-3 check: PASS for what this repair is for" in res["text"], res["text"]
    now["REQ-3"] = []
    assert finish_gate.check(project, tid)["passed"]
    monkeypatch.setattr(finish_gate.verify, "run_check", lambda ws, req, later=None, plan=None: (
        {"exit": 1, "passed": False, "output": "boom", "summary": "", "criteria": {"passed": False, "by": "exit"}}
        if req["id"] == "REQ-3" else GREEN))  # a check that does not say which criteria fail: all of it
    res = finish_gate.check(project, tid)
    assert not res["passed"] and "REQ-3 check: FAIL for the check (`" in res["text"]


def test_an_acceptance_check_named_in_the_shell_is_run_as_qa_runs_it(project, monkeypatch):
    """The recipe manager's TKT-134 repaired what failed REQ-2's check and had no requirement of its own: it asked
    for REQ-2's test and was answered with its own gate, "All of it passes"."""
    ran = []

    def run_check(ws, req, later=None, plan=None):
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


def test_a_check_run_by_hand_says_which_failing_criteria_are_the_leafs_own(project, monkeypatch):
    """The recipe manager's TKT-21 (REQ-2.1, .3, .5) had its three criteria passing after five minutes, went on with
    REQ-2.4, another ticket's, and lost its work on the way."""
    now = {"result": criteria_result(["REQ-3.1"], ["REQ-3.2"])}
    monkeypatch.setattr(finish_gate.verify, "run_check", lambda ws, req, later=None, plan=None: now["result"])
    store.mutate(project, lambda p: [r["check"].update(command=f"pytest .loopsmith/acceptance/test_{r['id']}.py -q")
                                     for r in p["requirements"]] and p)
    command = "pytest .loopsmith/acceptance/test_REQ-3.py"
    assert "YOUR criteria" not in finish_gate.by_hand(project, "TKT-1", command)  # no specified leaf: the whole check
    store.mutate(project, lambda p: tickets.get(p, "TKT-1").update(files=["a.py"], criteria=["REQ-3.2"]) or p)
    out = finish_gate.by_hand(project, "TKT-1", command)
    assert "YOUR criteria of REQ-3 (REQ-3.2) all PASS now" in out and "(REQ-3.1) is not this ticket's" in out
    assert "run_checks now, then finish" in out
    now["result"] = criteria_result(["REQ-3.1", "REQ-3.2"])
    out = finish_gate.by_hand(project, "TKT-1", command)
    assert "this ticket's own: REQ-3.2. Not this ticket's, leave them: REQ-3.1." in out and "all PASS" not in out
    now["result"] = criteria_result(["REQ-3.2"])
    assert "ticket's" not in finish_gate.by_hand(project, "TKT-1", command)  # only its own fail: nothing to tell apart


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
