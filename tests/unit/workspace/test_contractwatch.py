import json
import subprocess
import sys

from app.workspace import contractwatch, stubs, watchers

MOD = '''def to_grams(x: float) -> float:
    """Grams."""
    return x * 1000


def total(xs: list[float]) -> float:
    """The sum."""
    return sum(xs)


# @calls to_grams
# @refuses ValueError when servings is below 1
# @refuses 404 when the recipe is not there
def scale(x: float, servings: int) -> float:
    """Scale."""
    return to_grams(x) * servings


def plain(x: float) -> float:
    """Designed before contract lines."""
    return total([x])
'''


def _found(ws, name):
    (ws / "mod.py").write_text(MOD)
    return next(f for f in stubs.read(ws) if f.name == name)


def test_a_command_is_wrapped_only_where_a_watcher_exists():
    cmd = "python3 -m pytest -q t.py"
    wrapped = contractwatch.wrap(cmd, "mod.py")
    assert cmd in wrapped and "-p loopsmith_contract_watch" in wrapped and contractwatch.MARK in wrapped
    assert "exit $code" in wrapped and 'rm -rf "$LOOPSMITH_CONTRACT_DIR"' in wrapped
    assert contractwatch.wrap(cmd, "src/scale.ts") == cmd and contractwatch.wrap("bash t.sh", "mod.py") == "bash t.sh"
    assert watchers.for_file("a.py") is watchers.python and watchers.for_file("a.go") is None


def test_the_report_is_taken_off_the_output():
    out = f"1 passed\n\n{contractwatch.MARK}\n" + json.dumps({"calls": [["a", "b"]], "left": []})
    assert contractwatch.split(out) == ("1 passed\n", {"calls": [["a", "b"]], "left": []})
    assert contractwatch.split("1 passed\n") == ("1 passed\n", None)
    assert contractwatch.split(f"1 passed\n{contractwatch.MARK}\n") == ("1 passed\n", None)  # the watcher wrote nothing
    assert contractwatch.split(f"x\n{contractwatch.MARK}\nnot json")[1] is None


def test_a_call_no_line_names_is_a_breach(tmp_path):
    scale = _found(tmp_path, "mod.py:scale")
    assert contractwatch.breaches({"calls": [["mod.py:scale", "mod.py:to_grams"]]}, scale) == []
    broke, = contractwatch.breaches({"calls": [["mod.py:scale", "mod.py:total"], ["mod.py:plain", "mod.py:total"]]},
                                    scale)
    assert "the body calls mod.py:total" in broke and "no `@calls` line of scale names it" in broke
    assert "disputed-signature" in broke
    assert contractwatch.breaches({"calls": [["mod.py:scale", "mod.py:Recipe.__init__"]]}, scale) == []


def test_a_refusal_no_line_states_is_a_breach(tmp_path):
    scale = _found(tmp_path, "mod.py:scale")

    def left(what, bases=None, status=None, by="mod.py:scale"):
        return {"left": [{"by": by, "what": what, "bases": bases or [what, "Exception"], "status": status,
                          "line": 16, "says": "no"}]}
    assert contractwatch.breaches(left("ValueError"), scale) == []
    assert contractwatch.breaches(left("UnicodeError", ["UnicodeError", "ValueError", "Exception"]), scale) == []
    assert contractwatch.breaches(left("HTTPException", status=404), scale) == []
    assert contractwatch.breaches(left("KeyError", by="mod.py:total"), scale) == []  # another function's
    broke, = contractwatch.breaches(left("KeyError"), scale)
    assert "KeyError leaves the body at line 16 of mod.py" in broke and "no `@refuses` line of scale states it" in broke
    assert "`@refuses ValueError when servings is below 1`" in broke and "disputed-signature" in broke
    assert "status 400" in contractwatch.breaches(left("HTTPException", status=400), scale)[0]


def test_a_function_without_contract_lines_is_held_to_none(tmp_path):
    plain = _found(tmp_path, "mod.py:plain")
    assert contractwatch.breaches({"calls": [["mod.py:plain", "mod.py:total"]],
                                   "left": [{"by": "mod.py:plain", "what": "KeyError"}]}, plain) == []


WATCHED = '''def helper(x):
    return x + 1


def inner(x):
    if x < 0:
        raise KeyError("no such")
    return helper(x)


class Http(Exception):
    status_code = 404


def outer(x):
    if x == 99:
        raise Http("gone")
    try:
        int("no")
    except ValueError:
        pass
    return [inner(v) for v in [x]][0]


def stub():
    raise NotImplementedError("stub: app.py:stub")
'''
TEST = '''import pytest
import app


def test_calls():
    assert app.outer(1) == 2


def test_refusals():
    with pytest.raises(KeyError):
        app.outer(-1)
    with pytest.raises(app.Http):
        app.outer(99)
    with pytest.raises(NotImplementedError):
        app.stub()
'''


def test_the_pytest_plugin_reports_calls_and_what_left_a_function(tmp_path):
    (tmp_path / "app.py").write_text(WATCHED)
    (tmp_path / "test_app.py").write_text(TEST)
    done = subprocess.run(["bash", "-c", contractwatch.wrap(f"{sys.executable} -m pytest -q -p no:cacheprovider "
                                                           f"test_app.py", "app.py")],
                          cwd=tmp_path, capture_output=True, text=True, timeout=120)
    own, report = contractwatch.split(done.stdout)
    assert done.returncode == 0 and "2 passed" in own and report is not None, done.stdout + done.stderr
    assert report["calls"] == [["app.py:inner", "app.py:helper"], ["app.py:outer", "app.py:inner"]]
    left = {(x["by"], x["what"], x["status"]) for x in report["left"]}
    # the KeyError is inner's, not outer's; the ValueError outer caught left nothing; an empty stub is not reported
    assert left == {("app.py:inner", "KeyError", None), ("app.py:outer", "Http", 404)}
    assert not list(tmp_path.glob("loopsmith_contract_watch*"))  # nothing of the watcher is left in the workspace


def test_the_tests_exit_code_is_kept(tmp_path):
    (tmp_path / "app.py").write_text("def f():\n    return 1\n")
    (tmp_path / "test_app.py").write_text("import app\n\n\ndef test_f():\n    assert app.f() == 2\n")
    done = subprocess.run(["bash", "-c", contractwatch.wrap(f"{sys.executable} -m pytest -q -p no:cacheprovider "
                                                           f"test_app.py", "app.py")],
                          cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert done.returncode == 1 and contractwatch.split(done.stdout)[1] == {"calls": [], "left": []}


def test_a_command_that_sets_pythonpath_keeps_the_plugin_on_it():
    from app.workspace.watchers import python
    wrapped = python.wrap("PYTHONPATH=src python3 -m pytest -q tests/test_a.py", contractwatch.MARK)
    assert '( PYTHONPATH=src:"$LOOPSMITH_CONTRACT_DIR" python3 -m pytest -q tests/test_a.py\n)' in wrapped
    assert 'PYTHONPATH="$LOOPSMITH_CONTRACT_DIR"' in python.wrap("PYTHONPATH= pytest -q", contractwatch.MARK)
    quoted = python.wrap("export PYTHONPATH='a b'; pytest -q", contractwatch.MARK)
    assert """export PYTHONPATH='a b':"$LOOPSMITH_CONTRACT_DIR"; pytest -q""" in quoted


def test_a_watcher_that_failed_itself_is_told_from_a_failing_test():
    assert contractwatch.lost('ERROR: Error importing plugin "loopsmith_contract_watch": No module named', "a.py")
    assert not contractwatch.lost("E   assert 4 == 8\n1 failed in 0.01s", "a.py")
    assert not contractwatch.lost("loopsmith_contract_watch", "a.rs")  # no watcher for the language: nothing to lose

