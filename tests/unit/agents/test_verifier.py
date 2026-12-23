import pytest

from app.agents import base, verifier
from app.agents.verifier import ContractVerifier, Verifier
from app.core import store

from .workspace_files import FILES


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    return store.create_project("recipes", "test")["id"]


def test_a_check_that_runs_no_acceptance_test_is_not_registered(pid):
    """REQ-1's locked check was `echo "... acceptance tests are properly structured ..."`: it passed whatever the code
    did, and the feature's tickets were held to nothing."""
    v = Verifier(pid, {"id": "REQ-1", "title": "Recipes"})
    out = v.register_check("REQ-1", 'echo "REQ-1 acceptance tests are properly structured"')
    assert out.startswith("error: not registered") and "runs echo and no test" in out
    assert "node --test" in out and not v.registered  # what to register instead
    out = v.register_check("REQ-1", "node --test .loopsmith/acceptance/req_1.test.mjs")
    assert "does not exist" in out and "write_file" in out and not v.registered
    test = store.workspace(pid) / ".loopsmith" / "acceptance" / "req_1.test.mjs"
    test.parent.mkdir(parents=True, exist_ok=True)
    test.write_text("// test\n")
    assert v.register_check("REQ-1", "cd /workspace && node --test .loopsmith/acceptance/req_1.test.mjs").startswith(
        "check registered")
    assert v.registered["command"].endswith("req_1.test.mjs")
    counted = v.register_check("REQ-1", '[ -f .loopsmith/acceptance/req_1.test.mjs ] && grep -c "REQ-1" '
                                        '.loopsmith/acceptance/req_1.test.mjs | grep -q 14')
    assert counted.startswith("error: not registered: it only reads the test files") and "never runs them" in counted


def test_hollow_names_what_a_check_lacks(tmp_path):
    assert "no test" in verifier.hollow("true") and "no test" in verifier.hollow("cd /workspace && echo ok; ls")
    assert not verifier.hollow("python -m pytest -q .loopsmith/acceptance/test_req_2.py::test_list")  # no ws: by name
    assert not verifier.hollow("cd /workspace && bash req_1.sh") and not verifier.hollow("npm test")
    assert "does not exist" in verifier.hollow("bash .loopsmith/acceptance/req_2.sh", tmp_path)
    dotted = verifier.hollow("cd /workspace && python3 -m pytest -q .loopsmith/acceptance/req_4.test.py")
    assert "cannot import req_4.test.py" in dotted and ".loopsmith/acceptance/test_req_4.py" in dotted
    assert not verifier.hollow("node --test .loopsmith/acceptance/req_4.test.mjs")


def test_a_check_that_cannot_pass_is_not_registered(pid):
    """What the recipe manager's checks did: another framework than the project's, no test for a criterion, the app
    started by the test, skips. Each refusal says what to write instead."""
    p = store.load(pid)
    p["plan"] = {"test": {"command": "python -m pytest -v"}, "contract": "",
                 "run": {"start": "uvicorn src.app.main:app --port 8000"}}
    store.save(p)
    ws = store.workspace(pid)
    (ws / "pyproject.toml").write_text("")
    acc = ws / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True, exist_ok=True)
    v = Verifier(pid, {"id": "REQ-4", "title": "Vendors", "acceptance_criteria": ["adds", "lists"]})
    (acc / "req_4.test.mjs").write_text("import { execSync } from 'child_process';\n"
                                        "test('REQ-4.1 adds', () => fetch('http://localhost:8000/v'))\n")
    out = v.register_check("REQ-4", "node --test .loopsmith/acceptance/req_4.test.mjs")
    assert out.startswith("error: not registered, the check cannot count as it is:") and not v.registered
    assert "- it runs with node" in out and "- no test is named with REQ-4.2" in out
    assert "- it starts the app itself" in out and "register_check again" in out
    (acc / "test_req_4.py").write_text("import pytest\ndef test_REQ_4_1_adds():\n    pytest.skip('later')\n"
                                       "def test_REQ_4_2_lists():\n    assert False\n")
    out = v.register_check("REQ-4", "python -m pytest -q -rA .loopsmith/acceptance/test_req_4.py")
    assert "- it skips tests" in out and out.count("\n- ") == 1 and not v.registered
    (acc / "test_req_4.py").write_text("def test_REQ_4_1_adds():\n    assert add('x') == 1\n"
                                       "def test_REQ_4_2_lists():\n    assert vendors() == ['x']\n")
    assert v.register_check("REQ-4", "python -m pytest -q -rA .loopsmith/acceptance/test_req_4.py").startswith(
        "check registered")


def test_the_verifier_is_told_what_the_check_printed_and_why_it_cannot_pass():
    req = {"id": "REQ-4", "check": {"command": "node --test x.mjs"},
           "result": {"check": {"output": "Command failed: python3 src/app/main.py\nNo module named 'src'"}}}
    note = verifier.dispute_note(req, "Reviewer: the test file is missing")
    assert "the test file is missing" in note and "What the check printed when it last ran:" in note
    assert "No module named 'src'" in note
    assert "What the check printed" not in verifier.dispute_note({"id": "REQ-4", "check": {"command": "x"}}, "why")
    note = verifier.flaw_note(req, ["it starts the app itself", "no test is named with REQ-4.9"])
    assert "SAYS NOTHING ABOUT THE CODE" in note
    assert "- it starts the app itself\n- no test is named with REQ-4.9" in note
    assert "No module named 'src'" in note and "register the new check" in note


def test_the_verifier_cannot_finish_on_a_check_that_cannot_count(pid):
    """register_check looks at the test file once; the file can change afterwards, and a dispute can end without a
    new registration. What counts after the run is checked when it calls finish."""
    p = store.load(pid)
    p["plan"] = {"test": {"command": "python -m pytest -v"}, "contract": "",
                 "run": {"start": "uvicorn src.app.main:app --port 8000"}}
    store.save(p)
    ws = store.workspace(pid)
    (ws / "pyproject.toml").write_text("")
    acc = ws / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True, exist_ok=True)
    good = "def test_REQ_4_1_adds():\n    assert False\n"
    (acc / "test_req_4.py").write_text(good)
    req = {"id": "REQ-4", "title": "Vendors", "acceptance_criteria": ["adds"],
           "check": {"command": "node --test .loopsmith/acceptance/req_4.test.mjs"}}
    (acc / "req_4.test.mjs").write_text("test('REQ-4.1 adds', () => {})\n")
    v = Verifier(pid, req)
    assert v.toolbox.max_refusals == verifier.FINISH_REFUSALS
    out, done = v.toolbox.execute("finish", {"summary": "the check is right"})  # upholding one that cannot pass
    assert not done and out.startswith("error: finish refused: the check `node --test") and "runs with node" in out
    assert v.register_check("REQ-4", "python -m pytest -q -rA .loopsmith/acceptance/test_req_4.py").startswith("check")
    (acc / "test_req_4.py").write_text("import pytest\n" + good.replace("assert False", "pytest.skip('later')"))
    out, done = v.toolbox.execute("finish", {"summary": "done"})  # changed after it was registered
    assert not done and "it skips tests" in out and "register_check" in out
    (acc / "test_req_4.py").write_text(good)
    out, done = v.toolbox.execute("finish", {"summary": "done"})
    assert done and out == "done"
    none = Verifier(pid, {"id": "REQ-5", "title": "x"})  # no check at all: judged by review, as before
    assert none.toolbox.execute("finish", {"summary": "review-only"})[1]
    assert v._result() == v.registered  # the run is over: what it registered still counts
    (acc / "test_req_4.py").write_text("import pytest\n" + good.replace("assert False", "pytest.skip('later')"))
    assert v._result() is None  # a run that ended on refused finishes left the file like this: not taken


def test_a_verifier_that_owes_a_check_cannot_finish_without_one(pid):
    """RecipeManager2's "Create a recipe": tests of `assert True`, refused at register_check twice, then finish with
    "placeholder assertions because the implementation does not exist yet". It was taken: review only."""
    p = store.load(pid)
    p["plan"] = {"test": {"command": "python -m pytest -v"}, "contract": ""}
    store.save(p)
    ws = store.workspace(pid)
    (ws / "pyproject.toml").write_text("")
    acc = ws / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True, exist_ok=True)
    (acc / "test_req_4.py").write_text("def test_REQ_4_1_adds():\n    assert True\n")
    command = "python -m pytest -q -rA .loopsmith/acceptance/test_req_4.py"
    v = Verifier(pid, {"id": "REQ-4", "title": "Vendors", "acceptance_criteria": ["adds"]})
    assert not v.owes_a_check()
    assert v.register_check("REQ-4", command).startswith("error: not registered") and v.owes_a_check()
    out, done = v.toolbox.execute("finish", {"summary": "placeholders, the code does not exist yet"})
    assert not done and out.startswith("error: finish refused: no check is registered for REQ-4")
    assert "register_check refused your last one" in out and "`assert True`" in out and "FAILS now" in out
    (acc / "test_req_4.py").write_text("def test_REQ_4_1_adds():\n    assert add('x') == 1\n")
    assert v.register_check("REQ-4", command).startswith("check registered") and v.refusal == ""
    assert v.toolbox.execute("finish", {"summary": "done"}) == ("done", True)
    filed = Verifier(pid, {"id": "REQ-5", "title": "Scale", "file": "cook/scale-a-recipe"})  # its examples are binding
    out, done = filed.toolbox.execute("finish", {"summary": "cannot be tested yet"})
    assert not done and "no check is registered for REQ-5" in out and "refused your last one" not in out
    stub = ContractVerifier(pid, "mod.py:double", "def double(x): ...", "sigs")
    assert stub.owes_a_check() and not stub.toolbox.execute("finish", {"summary": "later"})[1]


def test_the_loops_probe_can_refuse_a_command_that_meets_the_rules(pid):
    ws = store.workspace(pid)
    (ws / "pyproject.toml").write_text("")
    acc = ws / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True, exist_ok=True)
    (acc / "test_req_4.py").write_text("def test_REQ_4_1_adds():\n    assert add('x') == 1\n"
                                       "def test_REQ_4_2_lists():\n    assert vendors() == ['x']\n")
    asked = []

    def unbuilt(command):
        asked.append(command)
        return "error: not registered yet: it PASSES in full"
    v = Verifier(pid, {"id": "REQ-4", "title": "Vendors", "acceptance_criteria": ["adds", "lists"]}, unbuilt=unbuilt)
    cmd = "python -m pytest -q -rA .loopsmith/acceptance/test_req_4.py"
    assert v.register_check("REQ-4", cmd) == "error: not registered yet: it PASSES in full" and not v.registered
    # it changed a test: the new files are tried again
    (acc / "test_req_4.py").write_text("def test_REQ_4_1_adds():\n    assert add('x') == 2\n"
                                       "def test_REQ_4_2_lists():\n    assert vendors() == ['x']\n")
    assert v.register_check("REQ-4", cmd).startswith("error: not registered yet") and asked == [cmd, cmd]
    # the same files again: it says the code is there already. Taken, and marked
    assert v.register_check("REQ-4", cmd).startswith("check registered") and asked == [cmd, cmd]
    assert v.registered == {"command": cmd, "description": "", "early": True}
    # a command that breaks a rule is refused for that, and not tried
    assert v.register_check("REQ-4", "echo ok").startswith("error: not registered") and len(asked) == 2


def test_a_check_the_probe_has_nothing_against_is_registered_without_a_mark(pid):
    ws = store.workspace(pid)
    (ws / "pyproject.toml").write_text("")
    acc = ws / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True, exist_ok=True)
    (acc / "test_req_4.py").write_text("def test_REQ_4_1_adds():\n    assert add('x') == 1\n"
                                       "def test_REQ_4_2_lists():\n    assert vendors() == ['x']\n")
    v = Verifier(pid, {"id": "REQ-4", "title": "Vendors", "acceptance_criteria": ["adds", "lists"]},
                 unbuilt=lambda command: "")
    cmd = "python -m pytest -q -rA .loopsmith/acceptance/test_req_4.py"
    assert v.register_check("REQ-4", cmd).startswith("check registered")
    assert v.registered == {"command": cmd, "description": ""}


SCALE = "cook/scale-a-recipe"


def test_the_task_holds_the_subject_and_the_signatures(recipes):
    v = ContractVerifier(recipes, SCALE, FILES["docs/requirements/cook/scale-a-recipe.md"], "def scale(...) -> float")
    text = v.task()
    assert v.role == f"verifier:{SCALE}" and "SKILL: contract-tests" in v.system()
    assert "SIGNATURES:\ndef scale(...) -> float" in text and "- 4 → 6: 300 g" in text
    assert f"register_check for {SCALE}" in text
    assert "in the file .loopsmith/acceptance/test_cook_scale_a_recipe.py" in text
    stub = ContractVerifier(recipes, "calc.py:main", "def main() -> int: ...", "sigs")
    assert stub.test_file() == ".loopsmith/acceptance/test_calc_py_main.py"
    assert "`python3 -m pytest -q -rA .loopsmith/acceptance/test_calc_py_main.py`" in stub.task()
    refused = stub.register_check("calc.py:main", "python .loopsmith/acceptance/calc.py:main.txt")
    assert refused.startswith("error: not registered") and refused.endswith(
        "register `python3 -m pytest -q -rA .loopsmith/acceptance/test_calc_py_main.py`.")
    was = {"command": "pytest -q .loopsmith/acceptance/test_s.py"}
    again = ContractVerifier(recipes, SCALE, "x", "sigs", check=was)
    assert "in the file .loopsmith/acceptance/test_s.py" in again.task()  # a disputed test stays in its file


def test_it_writes_locked_tests_only_and_registers_the_check(recipes, monkeypatch):
    def agent(pid, role, system, task, tb, **kw):
        test = {"path": ".loopsmith/acceptance/test_scale.py", "content": "from recipes.scale import scale\n\n\n"
                "def test_four_to_six():\n    assert scale(200, 6) == 300\n"}
        assert tb.execute("write_file", test)[0].startswith("wrote")
        assert tb.execute("write_file", {"path": "recipes/scale.py", "content": "x\n"})[0].startswith("error")
        assert tb.execute("register_check", {"req_id": "cook/other", "command": "x"})[0].startswith("error")
        tb.execute("register_check", {"req_id": SCALE, "command": "pytest -q .loopsmith/acceptance/test_scale.py"})
        return {"ok": True, "result": "one case per example"}

    monkeypatch.setattr(base, "run_agent", agent)
    check = ContractVerifier(recipes, SCALE, "the file", "sigs").write_check()
    assert check == {"command": "pytest -q .loopsmith/acceptance/test_scale.py", "description": ""}


def test_a_failing_run_of_its_own_test_is_told_to_register_it(recipes):
    v = ContractVerifier(recipes, SCALE, "the file", "sigs")
    tb = v.make_toolbox()
    (tb.root / ".loopsmith/acceptance").mkdir(parents=True, exist_ok=True)
    (tb.root / ".loopsmith/acceptance/test_scale.py").write_text("def test_four_to_six():\n    assert 1 == 2\n")
    command = "python3 -m pytest -q .loopsmith/acceptance/test_scale.py"
    assert "That is right as long as the code it tests is missing" in tb.execute("run_command", {"command": command})[0]
    assert "register_check with this command now" in v.after_command(command, 1)
    assert v.after_command(command, 0) == "" and v.after_command("ls .loopsmith/acceptance/", 2) == ""
    v.registered = {"command": command}
    assert v.after_command(command, 1) == ""  # registered: a later run is its own business


def test_a_disputed_test_names_the_check_and_the_reason(recipes, monkeypatch):
    seen = []
    monkeypatch.setattr(base, "run_agent", lambda pid, role, system, task, tb, **kw: seen.append(task) or {
        "ok": True, "result": "kept: the example says 300"})
    v = ContractVerifier(recipes, SCALE, "the file", "sigs", check={"command": "pytest x"})
    assert v.review_dispute("it expects 299") == (None, "kept: the example says 300")
    assert "pytest x" in seen[0] and "it expects 299" in seen[0]
