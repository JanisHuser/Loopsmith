import pytest

from app.workspace import stubgate, stubs

MOD = '''def double(x: int) -> int:
    """Twice x."""
    return x * 2


def quad(x: int) -> int:
    """Four times x.

    Calls: double
    """
    return double(double(x))
'''
CHECK = 'python3 -c "import mod; assert mod.quad(2) == 8"'


@pytest.fixture
def ws(tmp_path):
    (tmp_path / "mod.py").write_text(MOD)
    return tmp_path


def test_a_stub_passes_on_its_own_tests(ws):
    assert stubgate.run(ws, "mod.py:quad", CHECK) == stubgate.Result(True, (), "")


def test_a_failing_test_is_a_failed_try_with_its_output(ws):
    (ws / "mod.py").write_text(MOD.replace("double(double(x))", "double(x)"))
    res = stubgate.run(ws, "mod.py:quad", CHECK)
    assert not res.passed and res.blocked == () and "AssertionError" in res.output and "exit 1" in res.output


def test_a_test_that_reaches_an_empty_stub_is_blocked_not_failed(ws):
    (ws / "mod.py").write_text(stubs.emptied(MOD, "mod.py", "double"))
    res = stubgate.run(ws, "mod.py:quad", CHECK)
    assert not res.passed and res.blocked == ("mod.py:double",)


def test_a_stub_without_a_test_does_not_pass(ws):
    res = stubgate.run(ws, "mod.py:quad", "")
    assert not res.passed and "has no test" in res.output and "Verifier" in res.output


def test_only_type_errors_in_its_own_body_count(ws):
    errors = "mod.py:3: error: in double\nmod.py:11: error: in quad\nother.py:11: error: elsewhere\nFound 3 errors"
    typecheck = f"printf '{errors.replace(chr(10), chr(92) + 'n')}'; exit 1"
    res = stubgate.run(ws, "mod.py:quad", CHECK, typecheck)
    assert not res.passed and res.output.endswith("mod.py:11: error: in quad") and "typecheck fails" in res.output
    assert stubgate.run(ws, "mod.py:double", 'python3 -c "import mod"', "printf 'other.py:1: error: x'").passed


def test_the_typecheck_runs_on_the_file_of_the_stub(ws):
    res = stubgate.run(ws, "mod.py:quad", CHECK, "echo '{file}:11: error: in quad'; exit 1")
    assert not res.passed and "mod.py:11: error: in quad" in res.output


def test_a_failed_comparison_is_shown_whole_even_when_the_check_says_quiet(ws):
    """The 8B's CSV export ended on a newline the test did not want; pytest's default showed 'id,name,gram...20' for
    both sides, and the difference was in the part it left out."""
    rows = "id,name,grams\\n1,flour,500\\n2,sugar,250\\n3,salt,20"
    (ws / "mod.py").write_text(f'def export() -> str:\n    """The items as CSV."""\n    return "{rows}\\n"\n')
    (ws / "test_mod.py").write_text(f'import mod\n\n\ndef test_export():\n    assert mod.export() == "{rows}"\n')
    out = stubgate.run(ws, "mod.py:export", "python -m pytest -q test_mod.py").output
    assert "2,sugar,250\\n3,salt,20\\n' == 'id,name,grams\\n1,flour,500\\n2,sugar,250\\n3,salt,20'" in out


def test_the_imports_a_typecheck_asks_for_are_read_from_its_output():
    out = ('m.py:26: error: Name "Dict" is not defined  [name-defined]\n'
           'm.py:26: note: Did you forget to import it from "typing"? (Suggestion: "from typing import Dict")\n'
           'm.py:30: error: Name "re" is not defined  [name-defined]\n'
           'm.py:31: error: Name "to_grams" is not defined  [name-defined]\n'
           'm.py:32: error: Name "Dict" is not defined  [name-defined]\n')
    assert stubgate.missing_imports(out) == ["from typing import Dict", "import re"]  # to_grams is the project's own
    assert stubgate.missing_imports("m.py:3: error: Incompatible return value type") == []
    tests = ("pantry/merge.py:10: in merge_recipes\n    seen = defaultdict(float)\n"
             "E   NameError: name 'defaultdict' is not defined\nE   NameError: name 'math' is not defined\n"
             "E   NameError: name 'helper' is not defined\n")
    assert stubgate.missing_imports(tests) == ["from collections import defaultdict", "import math"]


def test_a_failure_is_said_once_not_again_in_a_summary(ws):
    (ws / "mod.py").write_text('def two() -> int:\n    """Two."""\n    return 3\n')
    (ws / "test_mod.py").write_text("import mod\n\n\ndef test_two():\n    assert mod.two() == 2\n")
    out = stubgate.run(ws, "mod.py:two", "python -m pytest test_mod.py").output
    assert out.count("assert 3 == 2") == 1 and "short test summary" not in out


STUB = '''def half(x: int) -> float:
    """Half of x."""
    raise NotImplementedError("stub: mod.py:half")
'''
HOLLOW = '''import mod


def test_half():
    try:
        mod.half(4)
        assert False, "should have raised"
    except NotImplementedError:
        pass


test_half()
'''
TEST = ".loopsmith/acceptance/test_half.py"
RUN = f"PYTHONPATH=. python3 {TEST}"


@pytest.fixture
def stub(ws):
    (ws / "mod.py").write_text(MOD + "\n\n" + STUB)
    (ws / ".loopsmith/acceptance").mkdir(parents=True)
    return ws


def test_a_body_that_only_raises_not_implemented_never_passes(stub):
    """The recipe manager's first stub was "filled" with `raise NotImplementedError`: its locked test expected it."""
    (stub / TEST).write_text(HOLLOW)
    res = stubgate.run(stub, "mod.py:half", RUN)
    assert not res.passed and res.blocked == () and "still a stub" in res.output and "mod.py:half" in res.output
    assert stubgate.run(stub, "mod.py:quad", CHECK).passed  # a body beside it is not held to that


def test_tests_that_pass_on_the_empty_stub_prove_nothing(stub):
    (stub / TEST).write_text("import mod\n\n\ndef test_half():\n    assert mod.half(4) == 2\n")
    green = stubgate.proves_nothing(stub, "mod.py:half", RUN)  # defines the test, runs none
    assert green.startswith("error: not registered") and "register_check again" in green and "pytest" in green
    (stub / TEST).write_text("import mod\n\nassert mod.half(4) == 2\n")
    assert stubgate.proves_nothing(stub, "mod.py:half", RUN) == ""  # red on the empty stub
    assert stubgate.proves_nothing(stub, "mod.py:quad", 'python3 -c "import mod"') == ""  # it has a body by now
    assert stubgate.proves_nothing(stub, "mod.py:half", "") == stubgate.proves_nothing(stub, "mod.py:gone", "x") == ""


def test_a_test_that_expects_not_implemented_is_refused_unless_the_docstring_promises_it(stub):
    (stub / TEST).write_text(HOLLOW)
    why = stubgate.proves_nothing(stub, "mod.py:half", RUN)
    assert "names NotImplementedError" in why and "fails every real body" in why and "register_check again" in why
    (stub / "mod.py").write_text(MOD + "\n\n" + STUB.replace('"""Half of x."""', '''"""Half of x.

    Raises NotImplementedError for an odd x."""'''))
    (stub / TEST).write_text(HOLLOW + "assert mod.half(4) == 2\n")
    assert stubgate.proves_nothing(stub, "mod.py:half", RUN) == ""  # its own promise, and red now


HELD = '''def double(x: int) -> int:
    """Twice x."""
    return x * 2


def half(x: int) -> int:
    """Half of x."""
    return x // 2


# @calls double
# @refuses ValueError when x is below 0
def quad(x: int) -> int:
    """Four times x."""
    if x < 0:
        raise ValueError("below 0")
    return double(double(x))
'''
HELD_TEST = '''import pytest
import mod


def test_quad():
    assert mod.quad(2) == 8


def test_refuses():
    with pytest.raises(ValueError):
        mod.quad(-1)
'''
WATCHED = "python3 -m pytest -q -p no:cacheprovider test_quad.py"


@pytest.fixture
def held(tmp_path):
    (tmp_path / "mod.py").write_text(HELD)
    (tmp_path / "test_quad.py").write_text(HELD_TEST)
    return tmp_path


def test_a_body_that_keeps_its_contract_lines_passes(held):
    assert stubgate.run(held, "mod.py:quad", WATCHED) == stubgate.Result(True, (), "")


def test_a_body_that_calls_what_no_line_names_fails_its_gate(held):
    (held / "mod.py").write_text(HELD.replace("return double(double(x))", "return double(double(half(x * 2)))"))
    res = stubgate.run(held, "mod.py:quad", WATCHED)
    assert not res.passed and res.blocked == () and "does not keep its contract lines" in res.output
    assert "the body calls mod.py:half" in res.output


def test_a_body_that_lets_an_unstated_exception_out_fails_its_gate(held):
    (held / "mod.py").write_text(HELD.replace('raise ValueError("below 0")', 'raise KeyError("below 0")'))
    (held / "test_quad.py").write_text(HELD_TEST.replace("pytest.raises(ValueError)", "pytest.raises(Exception)"))
    res = stubgate.run(held, "mod.py:quad", WATCHED)
    assert not res.passed and "KeyError leaves the body at line 16 of mod.py" in res.output


def test_a_test_command_with_its_own_pythonpath_is_still_watched(held):
    (held / "mod.py").write_text(HELD.replace("return double(double(x))", "return double(double(half(x * 2)))"))
    res = stubgate.run(held, "mod.py:quad", "PYTHONPATH=. " + WATCHED)
    assert not res.passed and "the body calls mod.py:half" in res.output  # the plugin was loaded beside `.`


def test_a_watcher_that_cannot_be_loaded_leaves_the_tests_to_decide(held, monkeypatch):
    lost = ("export PYTEST_ADDOPTS='-p loopsmith_contract_watch'; ( {} ); code=$?; echo; echo '"
            + stubgate.contractwatch.MARK + "'; exit $code")
    monkeypatch.setattr(stubgate.contractwatch, "wrap", lambda check, file: lost.format(check))
    assert stubgate.run(held, "mod.py:quad", WATCHED) == stubgate.Result(True, (), "", stubgate.contractwatch.UNWATCHED)
    (held / "mod.py").write_text(HELD.replace("return double(double(x))", "return double(x)"))
    res = stubgate.run(held, "mod.py:quad", WATCHED)  # and a wrong body still fails, on its tests alone
    assert not res.passed and "assert 4 == 8" in res.output and "loopsmith_contract_watch" not in res.output
    assert res.note == stubgate.contractwatch.UNWATCHED


def test_tests_that_no_watcher_can_run_under_are_a_note(held):
    (held / "plain.py").write_text("import mod\nassert mod.quad(2) == 8\n")
    res = stubgate.run(held, "mod.py:quad", "PYTHONPATH=. python3 plain.py")
    assert res == stubgate.Result(True, (), "", stubgate.contractwatch.UNWATCHED)


def test_a_watch_that_reports_nothing_is_a_note_not_a_failure(held, monkeypatch):
    monkeypatch.setattr(stubgate.contractwatch, "wrap", lambda check, file: check + " ")
    res = stubgate.run(held, "mod.py:quad", WATCHED)
    assert res.passed and res.note == stubgate.contractwatch.UNWATCHED


def test_a_stub_without_contract_lines_is_not_watched(ws, monkeypatch):
    monkeypatch.setattr(stubgate.contractwatch, "wrap", lambda check, file: 1 / 0)
    assert stubgate.run(ws, "mod.py:quad", CHECK).passed


def test_a_test_expects_only_the_refusals_stated(held):
    acc = held / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True)
    cmd = "python3 -m pytest -q .loopsmith/acceptance/test_quad.py"
    (acc / "test_quad.py").write_text(HELD_TEST)
    assert stubgate.misstates(held, "mod.py:quad", cmd) == ""
    (acc / "test_quad.py").write_text(HELD_TEST + "\n\ndef test_status():\n    assert r.status_code == 400\n")
    status = stubgate.misstates(held, "mod.py:quad", cmd)
    assert status.startswith("error: not registered") and "status 400" in status
    assert "`@refuses ValueError when x is below 0`" in status and "register_check again" in status
    (acc / "test_quad.py").write_text(HELD_TEST.replace("ValueError", "KeyError"))
    assert "(KeyError)" in stubgate.misstates(held, "mod.py:quad", cmd)
    (acc / "test_quad.py").write_text(HELD_TEST.split("def test_refuses")[0])
    missing = stubgate.misstates(held, "mod.py:quad", cmd)
    assert "states `@refuses ValueError when x is below 0`, and no case of its test expects ValueError" in missing
    assert stubgate.misstates(held, "mod.py:double", cmd) == ""  # no contract lines: held to none


def test_a_refusal_a_called_function_states_may_be_expected(held):
    acc = held / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True)
    (held / "mod.py").write_text(HELD + "\n\n# @calls quad\ndef eight(x: int) -> int:\n    return quad(x) * 2\n")
    (acc / "test_eight.py").write_text("import pytest\nimport mod\n\n\ndef test_e():\n"
                                       "    with pytest.raises(ValueError):\n        mod.eight(-1)\n")
    assert stubgate.misstates(held, "mod.py:eight", "python3 -m pytest -q .loopsmith/acceptance/test_eight.py") == ""


CASES = '''import pytest

import mod


def test_half_of_four():
    assert mod.half(4) == 2


def test_a_text_is_refused():
    number = int("four")  # the case's own fault: it never calls the stub
    with pytest.raises(TypeError):
        mod.half(number)
'''
PYTEST = f"PYTHONPATH=. python3 -m pytest -q -p no:cacheprovider {TEST}"


def test_a_case_that_fails_without_reaching_the_stub_is_refused(stub):
    """RecipeManager2's first service stub: two cases built a recipe its own model class refuses, so they failed
    before the stub was called, and three bodies were tried against them in ninety seconds."""
    (stub / TEST).write_text(CASES)
    why = stubgate.proves_nothing(stub, "mod.py:half", PYTEST)
    assert why.startswith("error: not registered: 1 case(s) of the tests of mod.py:half fail without reaching a stub")
    assert "- test_a_text_is_refused: ValueError: invalid literal" in why and "test_half_of_four" not in why
    assert "pytest.raises around the construction" in why and "register_check again" in why
    own = '    number = int("four")  # the case\'s own fault: it never calls the stub\n'
    (stub / TEST).write_text(CASES.replace(own, "").replace("mod.half(number)", 'mod.half("four")'))
    assert stubgate.proves_nothing(stub, "mod.py:half", PYTEST) == ""  # every case stops at the stub now


def test_what_a_run_says_about_the_cases_that_reached_no_stub():
    out = ("=== FAILURES ===\n"
           "______ test_reaches ______\nmod.py:3: in half\n    raise NotImplementedError(\"stub: mod.py:half\")\n"
           "E   NotImplementedError: stub: mod.py:half\n"
           "______ test_builds_what_the_model_refuses ______\ntest_x.py:9: in test_builds\n    Recipe(servings=0)\n"
           "E   pydantic_core._pydantic_core.ValidationError: 1 validation error for Recipe\n"
           "E     Value error, servings must be at least 1\n"
           "______ ERROR collecting test_y.py ______\nE   ModuleNotFoundError: No module named 'httpx'\n"
           "===== warnings summary =====\nE   not a case\n")
    assert stubgate.beside(out) == [
        "test_builds_what_the_model_refuses: Value error, servings must be at least 1",
        "ERROR collecting test_y.py: ModuleNotFoundError: No module named 'httpx'"]
    assert stubgate.beside("Traceback (most recent call last):\nAssertionError\n") == []  # no pytest: nothing said

