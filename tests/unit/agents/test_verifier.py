from app.agents import base
from app.agents.verifier import ContractVerifier

from .workspace_files import FILES

REQ = "cook/scale-a-recipe"


def test_the_task_holds_the_subject_and_the_signatures(recipes):
    v = ContractVerifier(recipes, REQ, FILES["docs/requirements/cook/scale-a-recipe.md"], "def scale(...) -> float")
    text = v.task()
    assert v.role == f"verifier:{REQ}" and "SKILL: contract-tests" in v.system()
    assert "SIGNATURES:\ndef scale(...) -> float" in text and "- 4 → 6: 300 g" in text
    assert f"register_check for {REQ}" in text


def test_it_writes_locked_tests_only_and_registers_the_check(recipes, monkeypatch):
    def agent(pid, role, system, task, tb, **kw):
        test = {"path": ".loopsmith/acceptance/test_scale.py", "content": "def test_a(): pass\n"}
        assert tb.execute("write_file", test)[0].startswith("wrote")
        assert tb.execute("write_file", {"path": "recipes/scale.py", "content": "x\n"})[0].startswith("error")
        assert tb.execute("register_check", {"req_id": "cook/other", "command": "x"})[0].startswith("error")
        tb.execute("register_check", {"req_id": REQ, "command": "pytest -q .loopsmith/acceptance/test_scale.py"})
        return {"ok": True, "result": "one case per example"}

    monkeypatch.setattr(base, "run_agent", agent)
    check = ContractVerifier(recipes, REQ, "the file", "sigs").write_check()
    assert check == {"command": "pytest -q .loopsmith/acceptance/test_scale.py", "description": ""}


def test_a_disputed_test_names_the_check_and_the_reason(recipes, monkeypatch):
    seen = []
    monkeypatch.setattr(base, "run_agent", lambda pid, role, system, task, tb, **kw: seen.append(task) or {
        "ok": True, "result": "kept: the example says 300"})
    v = ContractVerifier(recipes, REQ, "the file", "sigs", check={"command": "pytest x"})
    assert v.review_dispute("it expects 299") == (None, "kept: the example says 300")
    assert "pytest x" in seen[0] and "it expects 299" in seen[0]
