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
