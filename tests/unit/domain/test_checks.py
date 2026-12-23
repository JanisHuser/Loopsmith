import pytest

from app.domain import checks

TAP = """TAP version 13
# Subtest: REQ-1.1 adds two numbers
ok 1 - REQ-1.1 adds two numbers
  ---
  duration_ms: 0.4
  ...
not ok 2 - REQ-1.2 rejects text
  ---
  error: 'expected an error'
  ...
ok 3 - REQ-1.4 imports a PDF # SKIP not yet
ok 4 - a helper without an id
1..4
"""
SPEC = """✔ REQ-2.1 shows the list (1.2ms)
✖ REQ-2.2 saves a recipe (3.1ms)
ℹ tests 2
"""
PYTEST = """.F.
=========================== short test summary info ============================
PASSED .loopsmith/acceptance/test_req_3.py::test_REQ_3_1_lists
PASSED .loopsmith/acceptance/test_req_3.py::test_REQ_3_2_filters[a]
FAILED .loopsmith/acceptance/test_req_3.py::test_REQ_3_2_filters[b] - assert 1 == 2
ERROR .loopsmith/acceptance/test_req_3.py::test_REQ_3_10_exports - ImportError
"""


def test_tap_spec_and_pytest_lines_are_read_per_criterion():
    assert checks.criteria_results(TAP) == {"REQ-1.1": True, "REQ-1.2": False}  # a skipped test proves nothing
    assert checks.criteria_results(SPEC) == {"REQ-2.1": True, "REQ-2.2": False}
    assert checks.criteria_results(PYTEST) == {"REQ-3.1": True, "REQ-3.2": False, "REQ-3.10": False}
    assert checks.criteria_results("pytest -v\nx.py::test_REQ_4_1 PASSED [100%]") == {"REQ-4.1": True}
    assert checks.criteria_results("ran REQ-5.1 and REQ-5.2\nexit 0") == {}  # no test outcome on the line


def test_all_criteria_pass_but_the_command_failed():
    out = "ok 1 - REQ-1.1 a\nok 2 - REQ-1.2 b\n"
    assert checks.verdict(out, 0, ["REQ-1.1", "REQ-1.2"])["passed"]
    assert not checks.verdict(out, 1, ["REQ-1.1", "REQ-1.2"])["passed"]  # held to all of it: the exit counts too
    missing = checks.verdict("ok 1 - REQ-1.1 a\n", 0, ["REQ-1.1", "REQ-1.2"])
    assert not missing["passed"] and checks.summary(missing) == "criteria failing: REQ-1.2 (not found)"


def test_an_output_without_criterion_names_is_decided_by_its_exit_code():
    assert checks.verdict("3 passed", 0, ["REQ-1.1"]) == {"passed": True, "by": "exit", "criteria": {}}
    assert not checks.verdict("ok 1 - REQ-9.1 another requirement's", 1, ["REQ-1.1"])["passed"]
    assert checks.summary(checks.verdict("x", 1, ["REQ-1.1"])) == ""


@pytest.mark.parametrize("cmd,run", [
    ("python3 -m pytest -q .loopsmith/acceptance/test_req_3.py", "python3 -m pytest -q .loopsmith/acceptance/"
                                                                 "test_req_3.py -rA"),
    ("pytest -rA t.py", "pytest -rA t.py"), ("pytest -v t.py", "pytest -v t.py"),
    ("cd app && pytest t.py", "cd app && pytest t.py"),
    ("node --test .loopsmith/acceptance/req_3.test.mjs", "node --test .loopsmith/acceptance/req_3.test.mjs")])
def test_pytest_is_asked_to_name_its_passes(cmd, run):
    assert checks.command(cmd) == run
