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
