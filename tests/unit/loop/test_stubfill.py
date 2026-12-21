import pytest

from app.agents import base
from app.core import config, llm, store
from app.loop import stubfill
from app.project import stub_plan

MOD = '''def double(x: int) -> int:
    """Twice x."""
    raise NotImplementedError


def quad(x: int) -> int:
    """Four times x.

    Calls: double
    """
    raise NotImplementedError
'''
DOUBLE, QUAD = "mod.py:double", "mod.py:quad"
CHECKS = {DOUBLE: 'python3 -c "import mod; assert mod.double(3) == 6" # .loopsmith/acceptance/test_double.py',
          QUAD: 'python3 -c "import mod; assert mod.quad(2) == 8"'}


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("calc", "a calculator")["id"]
    ws = store.workspace(pid)
    (ws / "mod.py").write_text(MOD)
    (ws / "docs/architecture").mkdir(parents=True)
    (ws / "docs/architecture/api.md").write_text("---\ntitle: API\nstatus: agreed\n---\nCalculates.\n")
    (ws / ".loopsmith/acceptance").mkdir(parents=True, exist_ok=True)
    (ws / ".loopsmith/acceptance/test_double.py").write_text("def test_double(): assert double(3) == 6\n")
    assert stubfill.take_design(pid, "api", "cook", {QUAD: ["cook/quadruple"]}, typecheck="") == []
    for name, check in CHECKS.items():
        stubfill.tested(pid, name, check)
    return pid


def plan(pid):
    return store.load(pid)["stub_plan"]


def answers(monkeypatch, *bodies):
    """The model answers with these bodies, in turn. Returns the calls it got."""
    calls, left = [], list(bodies)

    def chat(messages, model=None, meter=None, **kw):
        calls.append({"system": messages[0]["content"], "user": messages[1]["content"], "model": model, **meter})
        return {"content": f"```python\n{left.pop(0)}\n```"}

    monkeypatch.setattr(llm, "chat", chat)
    return calls


def test_a_design_becomes_the_plan_and_its_empty_bodies_name_their_stubs(pid):
    p = plan(pid)
    assert {n: s["state"] for n, s in p["stubs"].items()} == {DOUBLE: "unfilled", QUAD: "blocked"}
    assert p["links"] == {QUAD: ["cook/quadruple"]} and stub_plan.ready(p) == [DOUBLE]
    assert f'raise NotImplementedError("stub: {QUAD}")' in (store.workspace(pid) / "mod.py").read_text()


def test_a_stub_is_filled_in_one_call_and_what_waited_for_it_goes_on(pid, monkeypatch):
    calls = answers(monkeypatch, "return x * 2", "return double(double(x))")
    assert stubfill.fill(pid, DOUBLE) == "filled"
    assert plan(pid)["stubs"][DOUBLE]["filled_step"] == 1 and stub_plan.ready(plan(pid)) == [QUAD]
    assert stubfill.fill(pid, QUAD) == "filled"
    text = (store.workspace(pid) / "mod.py").read_text()
    assert "    return x * 2\n" in text and "    return double(double(x))" in text and "NotImplemented" not in text
    first = calls[0]
    assert first["role"] == f"leaf:{DOUBLE}" and "def quad(x: int) -> int:" in first["system"]
    assert "YOUR STUB (mod.py:double)" in first["user"] and "def test_double()" in first["user"]
    assert calls[1]["system"] == first["system"]  # the same prefix for every stub of the system
    assert stub_plan.measures(plan(pid))["first_call"] == 100


def test_a_failed_body_is_taken_out_and_the_next_step_gets_it_with_the_gates_output(pid, monkeypatch):
    two = "def double(x):\n    return 1\n\ndef other():\n    pass"
    calls = answers(monkeypatch, "return x + 2", two, "return x * 2")
    assert stubfill.step(pid, DOUBLE) == "failed"
    assert f'"stub: {DOUBLE}"' in (store.workspace(pid) / "mod.py").read_text()
    assert stubfill.step(pid, DOUBLE) == "failed"  # an answer with a second function is refused, and counts
    assert "YOUR LAST BODY:\nreturn x + 2" in calls[1]["user"] and "AssertionError" in calls[1]["user"]
    assert plan(pid)["stubs"][DOUBLE]["failure"].startswith("refused: the answer holds another function")
    assert stubfill.step(pid, DOUBLE) == "filled"
    assert calls[0]["model"] is None and calls[2]["model"] == config.model_for("designer")  # step 3: the big model
    assert plan(pid)["stubs"][DOUBLE]["filled_step"] == stub_plan.BIG


def test_a_test_that_reaches_an_empty_stub_makes_it_wait_without_a_failed_try(pid, monkeypatch):
    answers(monkeypatch, "return double(double(x))")
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][QUAD].update(state="unfilled", calls=[]))
    assert stubfill.step(pid, QUAD) == "blocked"
    s = plan(pid)["stubs"][QUAD]
    assert (s["step"], s["state"], s["calls"]) == (0, "blocked", [DOUBLE])
    assert f'"stub: {QUAD}"' in (store.workspace(pid) / "mod.py").read_text()


def test_a_run_with_tools_gives_its_body_and_nothing_else_it_changed(pid, monkeypatch):
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(step=3, failure="AssertionError"))
    seen = {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(role=role, task=task, tools=tb.names, offered=set(tb.offered))
        ws = tb.root
        text = (ws / "mod.py").read_text()
        text = text.replace(f'raise NotImplementedError("stub: {DOUBLE}")', "return x * 2")
        (ws / "mod.py").write_text(text.replace("def quad(x: int) -> int:", "def quad(x: str) -> str:"))
        return {"ok": True, "result": "done"}

    monkeypatch.setattr(base, "run_agent", agent)
    assert stubfill.step(pid, DOUBLE) == "filled"
    text = (store.workspace(pid) / "mod.py").read_text()
    assert "return x * 2" in text and "def quad(x: int) -> int:" in text
    assert seen["role"] == f"builder:{DOUBLE}" and "AssertionError" in seen["task"]
    assert "disputed-signature" not in seen["offered"]  # the dispute is the next step
    assert plan(pid)["stubs"][DOUBLE]["filled_step"] == stub_plan.TOOLS


def test_a_disputed_test_is_answered_in_the_run_and_the_new_test_gates_it(pid, monkeypatch):
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(
        step=4, check='python3 -c "import mod; assert mod.double(3) == 7"'))
    said = []

    def agent(pid, role, system, task, tb, **kw):
        if role.startswith("verifier:"):
            tb.execute("register_check", {"req_id": DOUBLE, "command": CHECKS[DOUBLE]})
            return {"ok": True, "result": "3 doubled is 6: corrected"}
        assert {"disputed-signature", "disputed-test"} <= set(tb.offered)
        tb.execute("use_skill", {"name": "disputed-test"})
        said.append(tb.execute("dispute_test", {"reason": "it expects 7"})[0])
        (tb.root / "mod.py").write_text((tb.root / "mod.py").read_text().replace(
            f'raise NotImplementedError("stub: {DOUBLE}")', "return x * 2"))
        return {"ok": True, "result": "done"}

    monkeypatch.setattr(base, "run_agent", agent)
    assert stubfill.step(pid, DOUBLE) == "filled"
    s = plan(pid)["stubs"][DOUBLE]
    assert "corrected" in said[0] and "The test changed" in said[0]
    assert (s["check"], s["disputes"], s["changed"], s["filled_step"]) == (CHECKS[DOUBLE], 1, 0, stub_plan.DISPUTE)


def test_a_disputed_signature_is_decided_by_the_designer_and_the_plan_follows(pid, monkeypatch):
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(step=4))
    said = []

    def agent(pid, role, system, task, tb, **kw):
        path = tb.root / "mod.py"
        if role.startswith("designer:"):
            path.write_text(path.read_text().replace("def double(x: int) -> int:", "def double(x: float) -> float:"))
            return {"ok": True, "result": "floats are doubled too"}
        tb.execute("use_skill", {"name": "disputed-signature"})
        said.append(tb.execute("dispute_signature", {"reason": "3.5 must work"})[0])
        path.write_text(path.read_text().replace(f'raise NotImplementedError("stub: {DOUBLE}")', "return x * 2"))
        return {"ok": True, "result": "done"}

    monkeypatch.setattr(base, "run_agent", agent)
    assert stubfill.step(pid, DOUBLE) == "filled"
    s = plan(pid)["stubs"][DOUBLE]
    assert "floats are doubled too" in said[0] and "The signature changed." in said[0]
    assert "x: float" in s["signature"] and (s["disputes"], s["changed"]) == (1, 1)
    assert "def double(x: float) -> float:" in (store.workspace(pid) / "mod.py").read_text()


def test_after_every_step_the_stub_waits_for_the_user(pid, monkeypatch):
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(step=5))
    assert stubfill.fill(pid, DOUBLE) == "user" and stub_plan.waiting(plan(pid)) == [DOUBLE]
    assert stubfill.fill(pid, DOUBLE, should_stop=lambda: True) == "stopped"


def test_a_body_the_reviewer_rejects_is_a_stub_again_with_the_finding(pid, monkeypatch):
    answers(monkeypatch, "return x * 2", "return 8", "return double(double(x))")
    assert [stubfill.fill(pid, n) for n in (DOUBLE, QUAD)] == ["filled", "filled"]
    assert stubfill.reviewed(pid, "cook/quadruple", {"passed": True}) == []
    verdict = {"passed": False, "tickets": QUAD, "fix_instructions": "quad returns 8 without computing it"}
    assert stubfill.reviewed(pid, "cook/quadruple", verdict) == [QUAD]
    s = plan(pid)["stubs"]
    assert (s[QUAD]["state"], s[DOUBLE]["state"]) == ("unfilled", "filled")
    assert "without computing it" in s[QUAD]["failure"]
    assert f'"stub: {QUAD}"' in (store.workspace(pid) / "mod.py").read_text()
    assert stubfill.step(pid, QUAD) == "filled" and plan(pid)["stubs"][QUAD]["filled_step"] == 2
