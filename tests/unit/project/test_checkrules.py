from app.project import checkrules

REQ = {"id": "REQ-4", "title": "Vendors", "acceptance_criteria": ["adds a vendor", "lists discounts", "imports a PDF"]}
SERVICE = {"test": {"command": "python -m pytest -v"}, "run": {"start": "uvicorn src.app.main:app --port 8000"}}
PY = ".loopsmith/acceptance/test_req_4.py"
GOOD = ("from fastapi.testclient import TestClient\nfrom src.app.main import app\n\n"
        "def test_REQ_4_1_adds():\n    assert TestClient(app).post('/vendors', json={}).status_code == 201\n"
        "def test_REQ_4_2_lists():\n    assert TestClient(app).get('/vendors').json() == []\n"
        "def test_REQ_4_3_imports_pdf():\n    assert TestClient(app).post('/vendors/import').status_code == 200\n")


def flaws(command, text, plan=SERVICE, has=("pytest",), strict=True, req=REQ):
    return checkrules.flaws(req, command, {command.split()[-1]: text} if text else {}, plan, set(has), strict=strict)


def test_the_test_files_of_a_check_are_read_from_its_command(tmp_path):
    acc = tmp_path / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True)
    (acc / "test_req_4.py").write_text("x = 1\n")
    (acc / "req_4.test.mjs").write_text("// js\n")
    cmd = f"cd /workspace && python -m pytest -q -rA {PY}::test_REQ_4_1_adds"
    assert checkrules.sources(tmp_path, cmd) == {PY: "x = 1\n"}
    both = checkrules.sources(tmp_path, f"node --test .loopsmith/acceptance/req_4.test.mjs && pytest {PY}")
    assert list(both) == [".loopsmith/acceptance/req_4.test.mjs", PY]
    assert checkrules.sources(tmp_path, "pytest .loopsmith/acceptance/") == {}  # a directory: not read
    assert checkrules.sources(tmp_path, "pytest .loopsmith/acceptance/test_gone.py") == {} and \
        checkrules.sources(tmp_path, "npm test") == {}


def test_the_framework_of_a_command_and_what_a_workspace_is_set_up_for(tmp_path):
    assert checkrules.framework("python3 -m pytest -q x.py") == "pytest" and checkrules.framework("npm test") == "node"
    assert checkrules.framework("node --test a.mjs") == "node" and checkrules.framework("bash check.sh") == ""
    assert checkrules.stacks(tmp_path) == set()
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "package-lock.json").write_text("{}")  # a lock file alone is no node project
    assert checkrules.stacks(tmp_path) == {"pytest"}
    (tmp_path / "package.json").write_text("{}")
    assert checkrules.stacks(tmp_path) == {"pytest", "node"}


def test_a_check_that_meets_the_rules_has_no_flaw():
    assert flaws(f"python -m pytest -q -rA {PY}", GOOD) == []
    assert flaws("bash .loopsmith/acceptance/req_4.sh", "python3 cli.py add 2 3\n", plan={}) == []  # names no id
    assert flaws("npm test", "") == ["it runs with node, but this project's tests run with `python -m pytest -v`: "
                                     + flaws("npm test", "")[0].split(": ", 1)[1]]  # no file to read: only that


def test_a_check_for_another_framework_than_the_projects_is_a_flaw():
    """Seven of the recipe manager's eleven checks were node --test files for a FastAPI project."""
    found = flaws("cd /workspace && node --test .loopsmith/acceptance/req_4.test.mjs", "test('REQ-4.1 a', () => {})\n"
                  "test('REQ-4.2 b', () => {})\ntest('REQ-4.3 c', () => {})\n", strict=False)
    assert len(found) == 1 and "runs with node" in found[0] and "python -m pytest -q -rA" in found[0]
    assert flaws("node --test .loopsmith/acceptance/req_4.test.mjs", "test('REQ-4.1 a')\ntest('REQ-4.2 b')\n"
                 "test('REQ-4.3 c')\n", has=("pytest", "node")) == []  # the workspace has a package.json as well
    assert flaws("node --test .loopsmith/acceptance/req_4.test.mjs", "test('REQ-4.1')\ntest('REQ-4.2')\n"
                 "test('REQ-4.3')\n", plan={"test": {"command": "make test"}}) == []  # the plan names none


def test_every_criterion_needs_a_test_named_with_its_id():
    """REQ-4's check had no test for REQ-4.9: the requirement could not pass (a criterion not found fails it)."""
    two = GOOD.replace("test_REQ_4_3_imports_pdf", "test_imports_pdf")
    found = flaws(f"pytest {PY}", two, strict=False)
    assert len(found) == 1 and found[0].startswith("no test is named with REQ-4.3:") and "test_REQ_1_3" in found[0]
    none = GOOD.replace("REQ_4_", "case_")
    assert flaws(f"pytest {PY}", none, strict=False) == []  # a check from before the ids: its exit code decides
    assert "REQ-4.1, REQ-4.2, REQ-4.3" in flaws(f"pytest {PY}", none)[0]  # a new one names them
    assert flaws("bash .loopsmith/acceptance/r.sh", "echo ok\n", plan={}) == []  # a script names none: allowed
    assert "REQ-4.2, REQ-4.3" in flaws("bash .loopsmith/acceptance/r.sh", "echo 'ok 1 - REQ-4.1 a'\n", plan={})[0]


def test_a_criterion_a_later_feature_delivers_needs_no_test_yet():
    two = GOOD.replace("def test_REQ_4_3_imports_pdf", "def test_imports_pdf")
    assert "REQ-4.3" in flaws("python -m pytest -q .loopsmith/acceptance/test_req_4.py", two, strict=False)[0]
    assert checkrules.flaws(REQ, "python -m pytest -q .loopsmith/acceptance/test_req_4.py",
                            {"t.py": two}, SERVICE, {"pytest"}, later={"REQ-4.3"}) == []
    held = checkrules.flaws(REQ, "python -m pytest -q .loopsmith/acceptance/test_req_4.py",
                            {"t.py": two}, SERVICE, {"pytest"}, strict=True, later={"REQ-4.3"})
    assert "REQ-4.3" in held[0]  # a check being registered names every criterion


def test_a_check_may_not_start_the_app_it_talks_to():
    """REQ-4's check: execSync('python3 src/app/main.py'), then fetch('http://localhost:8000/...')."""
    js = ("import { execSync } from 'child_process';\nexecSync('python3 src/app/main.py');\n"
          "test('REQ-4.1 a', async () => { await fetch('http://localhost:8000/vendors') })\n"
          "test('REQ-4.2 b', () => {})\ntest('REQ-4.3 c', () => {})\n")
    found = flaws("node --test .loopsmith/acceptance/req_4.test.mjs", js, has=("node",), strict=False)
    assert len(found) == 1 and "starts the app itself (`child_process`)" in found[0]
    assert "`uvicorn src.app.main:app --port 8000`" in found[0] and "TestClient(app)" in found[0]
    py = GOOD + "import subprocess\nsubprocess.Popen(['uvicorn', 'src.app.main:app'])\nURL = 'http://127.0.0.1:8000'\n"
    assert "starts the app itself" in flaws(f"pytest {PY}", py, strict=False)[0]
    cli = GOOD + "import subprocess\nsubprocess.run(['python', 'cli.py'])\n"  # runs a command, talks to no server
    assert flaws(f"pytest {PY}", cli) == []
    http = GOOD + "import requests\nBASE = 'http://localhost:8000/api/v1'\n"
    assert flaws(f"pytest {PY}", http) == [] and checkrules.needs_app({PY: http}, SERVICE)
    assert not checkrules.needs_app({PY: GOOD}, SERVICE) and not checkrules.needs_app({PY: http}, {})
    nobody = flaws(f"pytest {PY}", http, plan={"test": {"command": "pytest"}})  # no start command in the plan
    assert len(nobody) == 1 and "no app runs when the check does" in nobody[0] and "in-process" in nobody[0]


def test_a_new_check_may_not_skip():
    """REQ-1's check skipped when the API did not answer: its criteria were "not found" and nobody saw why."""
    skips = GOOD + "import pytest\ndef test_REQ_4_3_more():\n    pytest.skip('API not running')\n"
    found = flaws(f"pytest {PY}", skips)
    assert len(found) == 1 and "skips tests (`pytest.skip(`)" in found[0] and "must FAIL" in found[0]
    assert flaws(f"pytest {PY}", skips, strict=False) == []  # an existing one can still pass: it stays
    js = "test('REQ-4.1 a')\ntest.skip('REQ-4.2 b')\ntest('REQ-4.3 c', { skip: true })\n"
    assert "skips tests" in flaws("node --test .loopsmith/acceptance/r.mjs", js, has=("node",))[0]


def test_a_check_that_only_reads_its_test_files_checks_nothing(tmp_path):
    """REQ-4's second check: it counted the criteria named in its own test files, and "passed"."""
    acc = tmp_path / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True)
    (acc / "req_4.test.mjs").write_text("// REQ-4.1\n")
    (acc / "req_4.sh").write_text("exit 0\n")
    fake = ('cd /workspace && echo "REQ-4 acceptance tests verified" && [ -f ".loopsmith/acceptance/req_4.test.mjs" ] '
            '&& grep -c "REQ-4\\." .loopsmith/acceptance/req_4.test.mjs | grep -q "14" && echo "All covered"')
    why = checkrules.hollow(fake, tmp_path)
    assert "only reads the test files under .loopsmith/acceptance/ ([, grep)" in why and "never runs them" in why
    assert "only reads" in checkrules.hollow("wc -l .loopsmith/acceptance/req_4.test.mjs && python -m pytest tests/")
    assert checkrules.hollow("true") and checkrules.hollow('echo ok; ls')
    for real in ("test -f .loopsmith/acceptance/req_4.sh && bash .loopsmith/acceptance/req_4.sh",
                 "node --test .loopsmith/acceptance/req_4.test.mjs | grep -v skipped",
                 "grep -q usage README.md",  # a check of the project's own files, not of the test
                 "bash .loopsmith/acceptance/req_4.sh"):
        assert checkrules.hollow(real, tmp_path) == "", real


# --------------------------------------------------------------------------- tests that cannot fail
REQ3 = {"id": "REQ-3", "acceptance_criteria": ["lists are generated", "items are added"],
        "criteria": [{"id": "REQ-3.1", "text": "lists are generated"}, {"id": "REQ-3.2", "text": "items are added"}]}
HEAD = ("import pytest\nfrom fastapi.testclient import TestClient\nfrom src.app.main import app\n"
        "client = TestClient(app)\n")


def weak(body: str) -> list[str]:
    return checkrules.cannot_fail({".loopsmith/acceptance/test_req_3.py": HEAD + body})


def test_assertions_caught_by_their_own_try_cannot_fail():
    """The recipe manager's REQ-3, written again on 2026-12-20: twelve tests of this shape, "the tests are passing"
    for a feature nobody had built."""
    found = weak('''
def test_req_3_1_generates():
    try:
        response = client.post("/api/v1/shopping-lists/generate", json={})
        assert response.status_code in [200, 400, 404, 500]
    except Exception:
        pass
''')
    assert len(found) == 1 and "test_req_3_1_generates" in found[0]
    assert "inside a try/except that catches it" in found[0] and "Take the try/except out" in found[0]


def test_a_try_whose_except_fails_the_test_is_no_flaw():
    assert weak('''
def test_req_3_1_generates():
    try:
        response = client.post("/api/v1/shopping-lists/generate", json={})
        assert response.status_code == 200
    except ConnectionError as e:
        pytest.fail(f"no answer: {e}")
''') == []
    assert weak('''
def test_req_3_1_generates():
    try:
        assert client.get("/x").status_code == 200
    except Exception:
        raise
''') == []


def test_a_status_taken_from_a_list_with_a_missing_route_in_it_cannot_fail():
    for loose in ("response.status_code in [200, 404, 405]", "response.status_code in (400, 404, 500)",
                  "response.status_code < 500", "response.status_code != 500", "response.status_code >= 200",
                  "response.status_code == 200 or response.status_code == 404"):
        found = weak(f"\ndef test_REQ_3_1_x():\n    response = client.get('/lists')\n    assert {loose}\n")
        assert len(found) == 1 and "a route nobody wrote answers 404" in found[0], loose
    for honest in ("response.status_code in [200, 201]", "response.status_code == 404",
                   "response.status_code in (400, 422)", "response.status_code < 300", "response.status_code != 404"):
        body = f"\ndef test_REQ_3_1_x():\n    response = client.get('/lists')\n    assert {honest}\n"
        assert weak(body) == [], honest


def test_one_real_assertion_beside_a_loose_one_is_enough():
    assert weak('''
def test_REQ_3_1_x():
    response = client.get("/lists")
    assert response.status_code in [200, 404]
    assert response.json()["items"] == []
''') == []


def test_assertions_only_under_an_if_or_a_loop_cannot_fail_while_the_code_is_missing():
    found = weak('''
def test_REQ_3_1_x():
    response = client.get("/lists")
    if response.status_code == 200:
        assert "items" in response.json()

def test_REQ_3_2_y():
    for item in client.get("/lists").json():
        assert "purchased" in item
''')
    assert len(found) == 1 and "test_REQ_3_1_x, test_REQ_3_2_y" in found[0]
    assert "assert only inside an `if` or a loop" in found[0] and "Assert the condition itself first" in found[0]


def test_an_if_that_fails_the_test_or_asserts_on_both_sides_is_an_assertion():
    """REQ-4's honest tests: `if response.status_code == 404: pytest.fail(...)`."""
    assert weak('''
def test_REQ_3_1_x():
    response = client.post("/vendors", json={})
    if response.status_code == 404:
        pytest.fail("Vendor creation endpoint not implemented yet")
    else:
        assert response.status_code in [200, 201]

def test_REQ_3_2_y():
    response = client.get("/lists/1")
    if response.status_code == 200:
        assert response.json()["id"] == 1
    else:
        assert response.status_code == 422

def test_REQ_3_2_cases():
    for a, b in [(1, 2), (3, 4)]:
        assert a < b
''') == []


def test_a_test_without_an_assertion_and_a_constant_one_cannot_fail():
    found = weak('''
def test_REQ_3_1_x():
    client.get("/lists")

def test_REQ_3_2_y():
    assert True  # placeholder
''')
    assert any("test_REQ_3_1_x: no assertion at all" in x for x in found)
    assert any("test_REQ_3_2_y: the only assertion is `assert True`" in x for x in found)


def test_what_fails_by_itself_counts_as_an_assertion():
    assert weak('''
def helper(response):
    assert response.status_code == 200

def test_REQ_3_1_helper():
    helper(client.get("/lists"))

def test_REQ_3_1_raises():
    with pytest.raises(ValueError):
        int("x")

def test_REQ_3_2_status():
    client.get("/lists").raise_for_status()

class TestLists:
    def test_REQ_3_2_unittest_style(self):
        self.assertEqual(client.get("/lists").json(), [])
''') == []


def test_one_test_under_the_names_of_several_criteria_tests_one_thing():
    """REQ-10's check: four of its six tests were `GET /health`."""
    same = '\n    response = client.get("/health")\n    assert response.status_code == 200\n'
    found = weak(f'\ndef test_REQ_3_1_family_view():\n    """REQ-3.1"""{same}\n'
                 f"def test_REQ_3_2_engineering_view():{same}")
    assert len(found) == 1 and "one and the same test under 2 names" in found[0]
    # two tests of ONE criterion may be alike
    assert weak(f"\ndef test_REQ_3_1_a():{same}\ndef test_REQ_3_1_b():{same}") == []


def test_a_check_with_a_test_that_cannot_fail_cannot_count_registered_or_in_use():
    text = HEAD + '''
def test_REQ_3_1_x():
    assert client.get("/lists").status_code in [200, 404]

def test_REQ_3_2_y():
    assert client.get("/lists").json() == []
'''
    cmd = "python -m pytest -q .loopsmith/acceptance/test_req_3.py"
    for strict in (True, False):
        found = checkrules.flaws(REQ3, cmd, {".loopsmith/acceptance/test_req_3.py": text}, {}, strict=strict)
        assert len(found) == 1 and "test_REQ_3_1_x" in found[0]


def test_other_languages_and_files_that_do_not_parse_are_not_judged():
    js = "test('REQ-3.1 x', () => { try { assert(false) } catch {} })"
    assert checkrules.cannot_fail({"req_3.test.mjs": js}) == []
    assert checkrules.cannot_fail({"test_req_3.py": "def test_x(:\n  pass"}) == []


def test_a_skip_beside_assertions_does_not_excuse_them():
    """REQ-1's tests skipped in their except and accepted any status in their try."""
    found = weak('''
def test_REQ_3_1_x():
    try:
        response = client.get("/lists")
        assert response.status_code in [200, 404]
    except ConnectionError:
        pytest.skip("API not running")

def test_REQ_3_2_only_skips():
    pytest.skip("later")
''')
    assert len(found) == 1 and found[0].startswith("test_REQ_3_1_x: the only assertion holds on an app")


def test_a_check_that_goes_into_the_folder_and_runs_its_tests_there_is_no_reader(tmp_path):
    acc = tmp_path / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True)
    (acc / "test_req_1.py").write_text("def test_REQ_1_1_x():\n    assert f() == 1\n")
    for cmd in ("cd .loopsmith/acceptance && python -m pytest -q test_req_1.py",
                "pushd .loopsmith/acceptance; python -m pytest -q test_req_1.py"):
        assert checkrules.hollow(cmd, tmp_path) == "", cmd
    assert "never runs them" in checkrules.hollow("cd .loopsmith/acceptance && grep -c REQ-1 "
                                                  ".loopsmith/acceptance/test_req_1.py", tmp_path)


def test_a_length_of_at_least_nothing_cannot_fail():
    found = weak("\ndef test_REQ_3_1_x():\n    items = client.get('/lists').json()\n    assert len(items) >= 0\n")
    assert len(found) == 1 and "`assert len(items) >= 0`, which holds whatever the code does" in found[0]
    assert weak("\ndef test_REQ_3_1_x():\n    assert len(client.get('/lists').json()) >= 1\n") == []
