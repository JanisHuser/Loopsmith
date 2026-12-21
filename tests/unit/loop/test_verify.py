import threading

import pytest

from app.core import store
from app.loop import features, verify

REQ = {"id": "REQ-1", "title": "r", "description": "", "acceptance_criteria": [], "verification": "review",
       "priority": "must", "check": None}


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("judged", "test")
    p["requirements"] = [dict(REQ)]
    store.save(p)
    return p["id"]


@pytest.fixture
def reviews(monkeypatch):
    """A reviewer that passes the requirement the first time and fails it ever after."""
    asked = []

    class Fickle:
        def __init__(self, pid, req, *a, **kw):
            asked.append(req["id"])

        def verdict(self):
            ok = len(asked) == 1
            return {"passed": ok, "outcome": "PASS" if ok else "FAIL", "evidence": f"review {len(asked)}"}

    monkeypatch.setattr(verify, "Reviewer", Fickle)
    return asked


def judge(pid, code, check=None):
    p = store.load(pid)
    return verify._judge(pid, threading.Event(), p, p["requirements"][0], check, "", code)


def test_a_pass_without_a_check_holds_while_the_code_is_the_same(project, reviews):
    assert judge(project, "c1")["passed"]
    for _ in range(2):
        kept = judge(project, "c1")
        assert kept["passed"] and kept["verdict"]["evidence"] == "review 1"
    assert reviews == ["REQ-1"]


def test_changed_or_unknown_code_is_reviewed_again(project, reviews):
    judge(project, "c1")
    assert not judge(project, "c2")["passed"] and len(reviews) == 2
    assert not judge(project, "c2")["passed"] and len(reviews) == 3  # only a pass is kept


def test_an_unknown_code_state_keeps_nothing(project, reviews):
    judge(project, "")
    assert not judge(project, "")["passed"] and len(reviews) == 2


def test_a_failing_check_beats_a_kept_pass(project, reviews):
    judge(project, "c1")
    assert not judge(project, "c1", {"exit": 1, "passed": False, "output": "boom"})["passed"]


def test_a_pass_on_a_check_that_passed_before_its_tickets_were_built_holds_only_for_the_code_it_saw(project, reviews):
    """Such a check says little (acceptance.passes_unbuilt): a verdict is not kept on its word once the code changes."""
    green = {"exit": 0, "passed": True, "output": "ok"}

    def with_check(**mark):
        store.mutate(project, lambda p: p["requirements"][0].update(check={"command": "bash c.sh", **mark}))
    with_check()
    assert judge(project, "c1", green)["passed"] and reviews == ["REQ-1"]
    assert judge(project, "c2", green)["passed"] and reviews == ["REQ-1"]  # a sound check: its pass is the proof
    with_check(early=True)
    store.mutate(project, lambda p: p["requirements"][0]["result"].update(code="c2"))
    assert judge(project, "c2", green)["passed"] and reviews == ["REQ-1"]  # the code it saw
    assert not judge(project, "c3", green)["passed"] and len(reviews) == 2  # changed code: the reviewer looks


def test_send_back_hands_on_the_tickets_the_reviewer_named(project, monkeypatch):
    seen = {}
    monkeypatch.setattr(features.tickets, "feature_findings", lambda *a, **kw: seen.update(kw) or [])
    failed = {"id": "REQ-1", "passed": False, "outcome": "FAIL", "check": None,
              "verdict": {"evidence": "no PDF", "fix_instructions": "add it", "tickets": ["TKT-3"]}}
    features.send_back(project, threading.Event(), "F1", [failed], [], {}, "F1 QA round 1")
    assert seen["concerned"] == {"REQ-1": ["TKT-3"]}


def test_send_back_says_what_the_check_found_for_a_tickets_own_criteria(project, monkeypatch):
    seen = {}
    monkeypatch.setattr(features.tickets, "feature_findings", lambda *a, **kw: seen.update(kw) or [])
    store.mutate(project, lambda p: p["requirements"][0].update(check={"command": "pytest acc"}))
    check = {"command": "pytest acc", "exit": 1, "passed": False, "app": "",
             "output": "FAILED acc/test_req_1.py::test_REQ_1_1_adds - assert 500 == 201\n"
                       "FAILED acc/test_req_1.py::test_REQ_1_2_lists - assert 404 == 200",
             "criteria": {"passed": False, "by": "criteria", "later": [],
                          "criteria": {"REQ-1.1": False, "REQ-1.2": False, "REQ-1.3": True}}}
    failed = {"id": "REQ-1", "passed": False, "outcome": "FAIL", "check": check, "verdict": None}
    features.send_back(project, threading.Event(), "F1", [failed], [], {}, "F1 QA round 1")
    own = seen["own"]
    mine = own("REQ-1", {"id": "TKT-1", "files": ["a.py"], "criteria": ["REQ-1.1"]})
    assert "this ticket's criteria REQ-1.1 FAIL" in mine and "test_REQ_1_1_adds" in mine
    assert "test_REQ_1_2_lists" not in mine  # another ticket's
    assert own("REQ-1", {"id": "TKT-2", "files": ["b.py"], "criteria": ["REQ-1.3"]}) == ""  # its criteria pass
    assert own("REQ-1", {"id": "TKT-3", "files": [], "criteria": []}) is None  # no leaf with criteria: as before
    assert own("REQ-1", {"id": "TKT-4", "files": ["c.py"], "criteria": []}) is None


def test_a_requirements_code_is_what_its_tickets_changed(project, tmp_path):
    from app.project import tickets
    from tests.unit.gitrepo import commit, init
    p = store.load(project)
    p["plan"] = {"features": [{"id": "F2", "title": "Meal plans"}]}
    t = tickets.add(p, "F2", "meal plans", requirements=["REQ-1"])
    (tmp_path / "repo").mkdir()
    ws = init(tmp_path / "repo")
    commit(ws, {"recipe.py": "r = 1\n"}, "the skeleton")
    commit(ws, {"meal.py": "m = 1\n"}, f"{t['id']}: meal plans")
    whole = verify.treeguard.code_state(ws)
    mine = verify.req_code(ws, p, "REQ-1", whole)
    assert mine and mine != whole
    commit(ws, {"recipe.py": "r = 2\n"}, "Merge development: another feature's code")
    assert verify.req_code(ws, p, "REQ-1", verify.treeguard.code_state(ws)) == mine
    commit(ws, {"meal.py": "m = 2\n"}, "a fix")
    assert verify.req_code(ws, p, "REQ-1", verify.treeguard.code_state(ws)) != mine
    assert verify.req_code(ws, p, "REQ-9", whole) == whole  # no ticket of it changed a file


@pytest.fixture
def unsure(monkeypatch):
    """A reviewer that cannot verify the story (NEEDS REVIEW) while `answers` holds verdicts to come."""
    answers: list[dict] = []
    asked = []

    class Unsure:
        def __init__(self, pid, req, *a, **kw):
            asked.append(req["id"])

        def verdict(self):
            return answers.pop(0) if answers else {"passed": False, "outcome": "NEEDS_REVIEW", "evidence": "?",
                                                   "missing": "the app cannot be started"}

    monkeypatch.setattr(verify, "Reviewer", Unsure)
    return answers, asked


def judged(pid, code, broken=False):
    p = store.load(pid)
    return verify._judge(pid, threading.Event(), p, p["requirements"][0], None, "", code, broken=broken)


def test_qa_asks_nobody_while_the_app_is_broken_it_sends_the_story_back(project, unsure):
    """RecipeManager REQ-4 (CLR-2): a merge broke the app, QA asked the user instead of the workers."""
    r = judged(project, "c1", broken=True)
    assert (r["passed"], r["outcome"]) == (False, "FAIL")
    assert "tests or its start fail" in r["verdict"]["fix_instructions"]
    assert store.load(project).get("clarifications", []) == []


def test_qa_asks_the_user_once_and_looks_again_when_the_code_changed(project, unsure):
    answers, asked = unsure
    assert judged(project, "c1")["outcome"] == "NEEDS_REVIEW"
    (c,) = store.load(project)["clarifications"]
    assert (c["status"], c["code"]) == ("open", "c1")
    assert judged(project, "c1")["outcome"] == "NEEDS_REVIEW" and asked == ["REQ-1"]  # waits for the answer

    answers.append({"passed": True, "outcome": "PASS", "evidence": "fixed"})
    assert judged(project, "c2")["passed"] and asked == ["REQ-1", "REQ-1"]
    (c,) = store.load(project)["clarifications"]
    assert c["status"] == "withdrawn"


def test_a_question_asked_before_its_code_was_noted_is_looked_at_again(project, unsure):
    answers, asked = unsure
    p = store.load(project)
    p["clarifications"] = [{"id": "CLR-2", "kind": "story", "ref": "REQ-1", "question": "app broken", "by":
                            "reviewer:REQ-1", "status": "open", "answer": "", "assumption": "", "asked": 1,
                            "answered": None}]
    store.save(p)
    answers.append({"passed": False, "outcome": "FAIL", "evidence": "still wrong", "fix_instructions": "fix it"})
    assert judged(project, "c1")["outcome"] == "FAIL" and asked == ["REQ-1"]
    assert store.load(project)["clarifications"][0]["status"] == "withdrawn"


def test_an_open_question_does_not_wait_for_the_user_while_the_app_is_broken(project, unsure):
    """RecipeManager REQ-4: asked about the same code, the question waited although the app could not start."""
    _, asked = unsure
    assert judged(project, "c1")["outcome"] == "NEEDS_REVIEW"  # asked while the app looked fine
    r = judged(project, "c1", broken=True)  # same code, but now the app's start fails
    assert (r["outcome"], asked) == ("FAIL", ["REQ-1", "REQ-1"])
    assert store.load(project)["clarifications"][0]["status"] == "withdrawn"


def test_a_failing_check_withdraws_qas_open_question(project, unsure):
    _, asked = unsure
    assert judged(project, "c1")["outcome"] == "NEEDS_REVIEW"
    p = store.load(project)
    failing = {"exit": 1, "passed": False, "output": "ImportError: recipe_service"}
    r = verify._judge(project, threading.Event(), p, p["requirements"][0], failing, "", "c1")
    assert r["outcome"] == "FAIL" and asked == ["REQ-1"]  # no review spent on a deterministic failure
    assert store.load(project)["clarifications"][0]["status"] == "withdrawn"


TAP = "ok 1 - REQ-1.1 adds\nnot ok 2 - REQ-1.2 imports from the web\n"


def test_a_check_is_held_to_the_criteria_of_its_feature(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(verify, "run_shell", lambda cmd, ws, t: ran.append(cmd) or (1, TAP))
    req = {**REQ, "acceptance_criteria": ["adds", "imports from the web"], "check": {"command": "pytest t.py"}}
    early = verify.run_check(tmp_path, req, {"REQ-1.2", "REQ-7.1"})
    assert early["passed"] and "not held now: REQ-1.2" in early["summary"] and ran == ["pytest t.py -rA"]
    whole = verify.run_check(tmp_path, req)
    assert not whole["passed"] and whole["summary"].startswith("criteria failing: REQ-1.2")


def test_a_criterion_taken_on_since_the_review_is_reviewed(project, reviews):
    def check(*held):
        v = {"passed": True, "by": "criteria", "criteria": dict.fromkeys(held, True), "later": []}
        return {"exit": 0, "passed": True, "output": "", "criteria": v, "summary": ""}
    p = store.load(project)
    p["requirements"][0].update(acceptance_criteria=["a", "b"], check={"command": "t"})
    store.save(p)
    assert judge(project, "c1", check("REQ-1.1"))["passed"] and len(reviews) == 1
    assert judge(project, "c1", check("REQ-1.1"))["passed"] and len(reviews) == 1  # kept: nothing new is held
    judge(project, "c1", check("REQ-1.1", "REQ-1.2"))
    assert len(reviews) == 2  # REQ-1.2 is held now: reviewed, not taken as passed


def test_a_check_that_finds_no_app_is_run_again_with_the_app_started(monkeypatch, tmp_path):
    """The recipe manager's REQ-5 check fetched http://localhost:8000: "fetch failed" for every criterion."""
    refused = "not ok 1 - REQ-1.1 adds\n  error: 'fetch failed'\nnot ok 2 - REQ-1.2 imports from the web\n"
    monkeypatch.setattr(verify, "run_shell", lambda cmd, ws, t: (1, refused))
    started = []

    def run_app(ws, run, after_ready="", setup="", **kw):
        started.append((run, after_ready, setup, kw))
        return {"passed": True, "after_ready": f"ok 1 - REQ-1.1 adds\nok 2 - REQ-1.2 imports from the web\n"
                                               f"{verify._CHECK_EXIT}0\n"}
    monkeypatch.setattr(verify.phases, "run_app", run_app)
    req = {**REQ, "acceptance_criteria": ["adds", "imports from the web"], "check": {"command": "node --test t.mjs"}}
    plan = {"run": {"start": "uvicorn app:app", "smoke": "curl x"}, "setup_command": "pip install -r requirements.txt"}
    assert not verify.run_check(tmp_path, req)["passed"] and not started  # no plan: as it failed
    assert not verify.run_check(tmp_path, req, plan={"run": {"smoke": "curl x"}})["passed"] and not started
    r = verify.run_check(tmp_path, req, plan=plan)
    assert r["passed"] and r["exit"] == 0 and r["output"].startswith(verify.WITH_APP)
    run, after, setup, kw = started[0]
    assert run == {"start": "uvicorn app:app", "smoke": ""}  # the smoke command is the run gate's
    assert after == f"( node --test t.mjs ) 2>&1; echo {verify._CHECK_EXIT}$?" and setup == plan["setup_command"]
    assert kw["smoke_timeout"] == verify.config.COMMAND_TIMEOUT  # the time the check may take
    monkeypatch.setattr(verify.phases, "run_app", lambda *a, **k: {"passed": False, "after_ready": "",
                                                                    "detail": "not ready within 60s"})
    r = verify.run_check(tmp_path, req, plan=plan)  # the app did not get ready: the check's own failure stands
    assert not r["passed"] and "fetch failed" in r["output"] and "did not start" in r["output"]
    assert "not ready within 60s" in r["output"] and verify.WITH_APP not in r["output"]
    monkeypatch.setattr(verify, "run_shell", lambda cmd, ws, t: (1, "not ok 1 - REQ-1.1 adds\nAssertionError"))
    monkeypatch.setattr(verify.phases, "run_app", lambda *a, **k: 1 / 0)
    assert not verify.run_check(tmp_path, req, plan=plan)["passed"]  # another failure: the app is not started


def test_a_check_that_names_localhost_is_run_with_the_app_from_the_start(monkeypatch, tmp_path):
    """Decided by the check's text, not by what a failed run printed: REQ-1's check skipped when nobody answered."""
    acc = tmp_path / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True)
    (acc / "test_req_1.py").write_text("BASE = 'http://localhost:8000/api/v1'\n")
    plain = []
    monkeypatch.setattr(verify, "run_shell", lambda cmd, ws, t: plain.append(cmd) or (1, "SKIPPED API not running"))
    monkeypatch.setattr(verify.phases, "run_app", lambda ws, run, **kw: {
        "after_ready": f"PASSED test_REQ_1_1_adds\nPASSED test_REQ_1_2_imports\n{verify._CHECK_EXIT}0\n"})
    req = {**REQ, "acceptance_criteria": ["adds", "imports from the web"],
           "check": {"command": "python -m pytest -q .loopsmith/acceptance/test_req_1.py"}}
    plan = {"run": {"start": "uvicorn src.app.main:app --port 8000"}}
    r = verify.run_check(tmp_path, req, plan=plan)
    assert r["passed"] and plain == [] and r["output"].startswith(verify.WITH_APP)
    monkeypatch.setattr(verify.phases, "run_app", lambda ws, run, **kw: {"detail": "the app exited during start-up"})
    r = verify.run_check(tmp_path, req, plan=plan)
    assert not r["passed"] and len(plain) == 1 and "the app exited during start-up" in r["output"]


def test_a_check_that_cannot_pass_is_not_run(project, monkeypatch, tmp_path):
    """The recipe manager's REQ-4 check started the app itself with a command that cannot work: three QA rounds sent
    tickets back over it. Such a check is void: not run, and the requirement is judged like one without a check."""
    acc = tmp_path / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True)
    (acc / "req_4.test.mjs").write_text("import { execSync } from 'node:child_process'\n"
                                        "execSync('python3 src/app/main.py')\n"
                                        "test('REQ-1.1 adds', async () => { await fetch('http://localhost:8000') })\n")
    (acc / "test_req_1.py").write_text("BASE = 'http://localhost:8000/api/v1'\n")
    ran = []
    monkeypatch.setattr(verify, "run_shell", lambda cmd, ws, t: ran.append(cmd) or (0, "ok 1 - REQ-1.1 adds"))
    monkeypatch.setattr(verify.phases, "run_app", lambda ws, run, **kw: ran.append("app") or {})
    req = {**REQ, "acceptance_criteria": ["adds"],
           "check": {"command": "node --test .loopsmith/acceptance/req_4.test.mjs"}}
    plan = {"test": {"command": "python -m pytest -v"}, "run": {"start": "uvicorn src.app.main:app --port 8000"}}
    r = verify.run_check(tmp_path, req, plan=plan)
    assert not r["passed"] and r["exit"] == -1 and ran == [] and r["output"].startswith("NOT RUN")
    assert any("it starts the app itself" in why for why in r["void"]) and "not run" in r["summary"]
    nobody = {**req, "check": {"command": "python -m pytest -q .loopsmith/acceptance/test_req_1.py"}}
    assert verify.run_check(tmp_path, nobody, plan={})["void"] and ran == []  # names localhost, nothing starts an app
    said = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text, **k: said.append((kind, text)))
    monkeypatch.setattr(store, "workspace", lambda pid: tmp_path)
    p = {"iteration": 1, "plan": plan}
    good = {**REQ, "id": "REQ-2", "check": {"command": "bash check.sh"}}
    checks = verify._run_checks(project, threading.Event(), p, [req, good], set())
    assert list(checks) == ["REQ-2"] and ran == ["bash check.sh"]  # REQ-1 has no check result: the reviewer judges
    assert ("warn", said[0][1]) == said[0] and said[0][1].startswith("REQ-1 check not run, it says nothing about")
    counts = {**req, "check": {"command": 'echo "verified" && [ -f .loopsmith/acceptance/req_4.test.mjs ] && grep -c '
                                          '"REQ-1\\." .loopsmith/acceptance/req_4.test.mjs | grep -q "1"'}}
    r = verify.run_check(tmp_path, counts, plan=plan)  # the check the Verifier registered next: it cannot fail
    assert r["void"] and "only reads the test files" in r["void"][0] and not r["passed"] and ran == ["bash check.sh"]
    lost = {**req, "check": {"command": "python -m pytest -q .loopsmith/acceptance/test_req_9.py"}}
    r = verify.run_check(tmp_path, lost, plan=plan)  # its file is gone: pytest would only say "not found"
    assert r["void"] and "test_req_9.py does not exist" in r["void"][0] and ran == ["bash check.sh"]


def test_what_the_app_logged_while_a_check_failed():
    """The recipe manager's REQ-4: seven criteria failed with "expected 201, got 500", all on one route."""
    log = "\n".join(['INFO: 127.0.0.1:1 - "POST /api/v1/vendors HTTP/1.1" 307 Temporary Redirect',
                     'INFO: 127.0.0.1:1 - "POST /api/v1/vendors/ HTTP/1.1" 500 Internal Server Error'] * 3
                    + ['INFO: 127.0.0.1:1 - "GET /health HTTP/1.1" 200 OK', "INFO: something unrelated",
                       'INFO: 127.0.0.1:1 - "GET /health HTTP/1.1" 200 OK',
                       "Error creating vendor: 'contact_email' is an invalid keyword argument for Vendor",
                       'INFO: 127.0.0.1:1 - "POST /api/v1/vendors/ HTTP/1.1" 500 Internal Server Error',
                       'INFO: 127.0.0.1:1 - "GET /api/v1/vendors/7/notes?x=1 HTTP/1.1" 404 Not Found',
                       "Traceback (most recent call last):", '  File "/workspace/src/app/api/vendors.py", line 3',
                       "sqlalchemy.exc.OperationalError: no such table: vendors"])
    said = verify.app_said(log).splitlines()
    assert said[0] == verify.APP_SAID and said[1] == "  POST /api/v1/vendors/ -> 500 (4 times)"
    assert said[2] == "      Error creating vendor: 'contact_email' is an invalid keyword argument for Vendor"
    assert not any("unrelated" in x for x in said)  # logged before a request that was answered
    assert "  POST /api/v1/vendors -> 307 (3 times)" in said and "  GET /api/v1/vendors/<id>/notes -> 404" in said
    assert said[-2] == "  raised: sqlalchemy.exc.OperationalError: no such table: vendors"
    assert said[-1].startswith("  -> The app has no table `vendors`.")  # what that means on a fresh database
    assert not any("/health" in x for x in said)
    assert verify.app_said('INFO: "GET /health HTTP/1.1" 200 OK') == "" and verify.app_said("") == ""


def test_a_failing_check_run_with_the_app_says_what_the_app_logged(tmp_path, monkeypatch):
    req = {"id": "REQ-1", "acceptance_criteria": ["a"], "check": {"command": "pytest t.py"}}
    monkeypatch.setattr(verify.checkrules, "hollow", lambda cmd, ws: "")
    monkeypatch.setattr(verify.checkrules, "flaws", lambda *a, **k: [])
    monkeypatch.setattr(verify.checkrules, "needs_app", lambda sources, plan: True)
    log = 'INFO: "POST /api/v1/vendors/ HTTP/1.1" 500 Internal Server Error'
    out = "FAILED t.py::test_REQ_1_1_adds - assert 500 == 201\n1 failed"
    monkeypatch.setattr(verify.phases, "run_app", lambda ws, run, **k: {
        "after_ready": f"{out}\n{verify._CHECK_EXIT}1", "log": log})
    c = verify.run_check(tmp_path, req, None, {"run": {"start": "uvicorn app:app"}})
    assert not c["passed"] and c["app"].endswith("  POST /api/v1/vendors/ -> 500")
    assert c["output"].startswith(verify.WITH_APP) and c["output"].endswith(c["app"])
    monkeypatch.setattr(verify.phases, "run_app", lambda ws, run, **k: {
        "after_ready": f"PASSED t.py::test_REQ_1_1_adds\n1 passed\n{verify._CHECK_EXIT}0", "log": log})
    c = verify.run_check(tmp_path, req, None, {"run": {"start": "uvicorn app:app"}})
    assert c["passed"] and c["app"] == "" and "vendors" not in c["output"]  # a passing check needs no log


def test_a_check_that_imports_the_app_says_what_a_missing_table_means(tmp_path, monkeypatch):
    """The recipe manager's REQ-10 check calls the app through a test client: no app is started, so there is no log,
    and "no such table: recipes" stood in a traceback of the check. TKT-64 (a view) failed on it six times."""
    req = {"id": "REQ-1", "acceptance_criteria": ["a"], "check": {"command": "pytest t.py"}}
    monkeypatch.setattr(verify.checkrules, "hollow", lambda cmd, ws: "")
    monkeypatch.setattr(verify.checkrules, "flaws", lambda *a, **k: [])
    out = ("E   sqlalchemy.exc.OperationalError: (sqlite3.OperationalError) no such table: recipes\n"
           "FAILED t.py::test_REQ_1_1_lists - sqlalchemy.exc.OperationalError\n1 failed")
    monkeypatch.setattr(verify, "run_shell", lambda cmd, ws, limit: (1, out))
    c = verify.run_check(tmp_path, req, None, {"run": {}})
    assert c["app"].startswith("What the check's output says about the app:\n  -> The app has no table `recipes`")
    assert c["output"].endswith(c["app"])  # the gate keeps it whole when it shortens the rest (failing_output)
    monkeypatch.setattr(verify, "run_shell", lambda cmd, ws, limit: (1, "FAILED t.py::test_REQ_1_1_lists\n1 failed"))
    assert verify.run_check(tmp_path, req, None, {"run": {}})["app"] == ""
    monkeypatch.setattr(verify, "run_shell", lambda cmd, ws, limit: (0, "no such table: x\n1 passed"))
    assert verify.run_check(tmp_path, req, None, {"run": {}})["app"] == ""  # a passing check needs no hint


def test_the_line_that_names_the_error_is_kept_when_details_follow_it():
    """The vendor bug's worker read the parameters of an INSERT and a link to SQLAlchemy's help; the line that said
    "no such table: vendors" was two lines further up."""
    log = "\n".join([
        'INFO:     Application startup complete.',
        'INFO:     127.0.0.1:1 - "GET /health HTTP/1.1" 200 OK',
        "Error creating vendor: (sqlite3.OperationalError) no such table: vendors",
        "[SQL: INSERT INTO vendors (id, name) VALUES (?, ?)]",
        "[parameters: ('9e80', 'Vendor A')]",
        "(Background on this error at: https://sqlalche.me/e/20/e3q8)",
        'INFO:     127.0.0.1:1 - "POST /api/v1/vendors/ HTTP/1.1" 500 Internal Server Error',
    ])
    said = verify.app_said(log).splitlines()
    assert said[1] == "  POST /api/v1/vendors/ -> 500"
    assert [x.strip() for x in said[2:5]] == [
        "Error creating vendor: (sqlite3.OperationalError) no such table: vendors",
        "[parameters: ('9e80', 'Vendor A')]", "(Background on this error at: https://sqlalche.me/e/20/e3q8)"]
    assert verify._reason(["a", "b", "c"]) == ["b", "c"] and verify._reason(["ValueError: x"]) == ["ValueError: x"]
    # ... and what a missing table means where a check starts from a fresh database, said once, last
    assert said[-1].startswith("  -> The app has no table `vendors`.") and "base class" in said[-1]
    assert len([x for x in said if "The app has no table" in x]) == 1


def test_a_missing_table_is_named_for_the_databases_an_app_may_use():
    assert "`vendors`" in verify.no_table('psycopg2.errors.UndefinedTable: relation "vendors" does not exist')
    assert "`shop.vendors`" in verify.no_table("(1146, \"Table 'shop.vendors' doesn't exist\")")
    assert verify.no_table("sqlite3.IntegrityError: UNIQUE constraint failed: vendors.name") == ""
    assert verify.no_table("") == "" and "The app has no table" not in verify.app_said("no such table: vendors")
