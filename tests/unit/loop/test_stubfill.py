import pytest

from app.agents import base
from app.core import config, llm, store
from app.loop import stubfill
from app.project import stub_plan
from app.workspace import clones, stubgate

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
        text = text.replace(f'raise NotImplementedError("stub: {DOUBLE}")', "return math.floor(x) * 2")
        text = text.replace("def quad(x: int) -> int:", "def quad(x: str) -> str:")
        (ws / "mod.py").write_text("import math\n" + text)
        return {"ok": True, "result": "it needed math"}

    monkeypatch.setattr(base, "run_agent", agent)
    assert stubfill.step(pid, DOUBLE) == "filled"
    text = (store.workspace(pid) / "mod.py").read_text()
    assert "return math.floor(x) * 2" in text and "def quad(x: int) -> int:" in text
    assert text.startswith("import math\n")  # the import its body needs stays: without it the gate fails on the name
    assert seen["role"] == f"builder:{DOUBLE}" and "AssertionError" in seen["task"]
    assert {"disputed-signature", "disputed-test"} <= seen["offered"]  # its skill names them: they are there
    s = plan(pid)["stubs"][DOUBLE]
    assert s["filled_step"] == stub_plan.TOOLS and s["said"] == "it needed math"


def test_an_import_the_typecheck_names_is_added_by_code_and_the_gate_runs_again(pid, monkeypatch):
    """The designer's model filled merge_recipes with a `Dict` the file did not import: the tests passed, the
    typecheck named the import, and three more tries were spent on it."""
    missing = ('{file}:3: error: Name "Dict" is not defined  [name-defined]\\n{file}:3: note: Did you forget to import '
               'it from "typing"? (Suggestion: "from typing import Dict")\\n')
    typecheck = f"grep -q '^from typing import Dict' {{file}} || printf '{missing}'"
    store.mutate(pid, lambda p: p["stub_plan"].update(typecheck=typecheck))
    answers(monkeypatch, "seen: Dict[int, int] = {x: x * 2}\nreturn seen[x]")
    assert stubfill.step(pid, DOUBLE) == "filled"
    text = (store.workspace(pid) / "mod.py").read_text()
    assert text.startswith("from typing import Dict\n") and "seen: Dict[int, int]" in text
    assert plan(pid)["stubs"][DOUBLE]["filled_step"] == stub_plan.LEAF


def test_a_name_the_tests_miss_is_imported_by_code_too(pid, monkeypatch):
    """The 8B's first body of merge_recipes with the real models: `defaultdict(float)`, and the tests failed on the
    name before the typecheck ran."""
    answers(monkeypatch, "seen = defaultdict(int)\nseen[x] += x * 2\nreturn seen[x]")
    assert stubfill.step(pid, DOUBLE) == "filled"
    assert (store.workspace(pid) / "mod.py").read_text().startswith("from collections import defaultdict\n")


def test_a_disputed_test_is_answered_in_the_run_and_the_new_test_gates_it(pid, monkeypatch):
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(
        step=3, check='python3 -c "import mod; assert mod.double(3) == 7"'))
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
    assert (s["check"], s["disputes"], s["changed"], s["filled_step"]) == (CHECKS[DOUBLE], 1, 0, stub_plan.TOOLS)


def test_a_disputed_signature_is_decided_by_the_designer_and_the_plan_follows(pid, monkeypatch):
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(step=3))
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


def test_at_the_dispute_step_code_asks_the_verifier_and_a_corrected_test_is_filled_in_one_call(pid, monkeypatch):
    """The worker on scale_recipe wrote twice that its tests assume a recipe for two servings, loaded the skill of the
    dispute and never called its tool: the stub went to the user."""
    wrong = 'python3 -c "import mod; assert mod.double(3) == 7"'
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(
        step=4, check=wrong, failure="YOUR LAST BODY:\nreturn x * 2\n\nassert 6 == 7", said="the test wants 7"))
    asked = []

    def agent(pid, role, system, task, tb, **kw):
        asked.append((role.split(":")[0], task))
        tb.execute("register_check", {"req_id": DOUBLE, "command": CHECKS[DOUBLE]})
        return {"ok": True, "result": "3 doubled is 6: corrected"}

    monkeypatch.setattr(base, "run_agent", agent)
    calls = answers(monkeypatch, "return x * 2")
    assert stubfill.step(pid, DOUBLE) == "filled"
    assert [who for who, _ in asked] == ["verifier"]  # the test changed: nobody else is asked, no worker runs
    assert "Four tries by two models" in asked[0][1] and "assert 6 == 7" in asked[0][1]
    assert "WHAT THE LAST WORKER SAID:\nthe test wants 7" in asked[0][1]
    assert calls[0]["model"] == config.model_for("designer") and "SINCE THEN:\n3 doubled is 6" in calls[0]["user"]
    s = plan(pid)["stubs"][DOUBLE]
    assert (s["check"], s["disputes"], s["filled_step"]) == (CHECKS[DOUBLE], 1, stub_plan.DISPUTE)


WRONG = 'python3 -c "import mod; assert mod.double(3) == 7"'


def test_a_corrected_test_the_last_body_passes_is_no_question_for_the_designer(pid, monkeypatch):
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(
        step=4, failure="assert 6 == 7", body="return x * 2", check=WRONG))
    asked = []

    def agent(pid, role, system, task, tb, **kw):
        asked.append(role.split(":")[0])
        tb.execute("register_check", {"req_id": DOUBLE, "command": CHECKS[DOUBLE]})
        return {"ok": True, "result": "corrected"}

    monkeypatch.setattr(base, "run_agent", agent)
    answers(monkeypatch, "return x * 2")
    assert stubfill.step(pid, DOUBLE) == "filled" and asked == ["verifier"]


def test_a_revised_test_the_last_body_still_fails_sends_the_signature_to_the_designer_too(pid, monkeypatch):
    """A Verifier wrote its file again with the status code the dispute was about: the file had changed, so the
    designer was never asked about a signature no body could meet, and the stub went to the user."""
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(
        step=4, failure="YOUR LAST BODY:\nreturn x * 2\n\nassert 6 == 7", body="return x * 2", check=WRONG))
    asked = []

    def agent(pid, role, system, task, tb, **kw):
        asked.append((role.split(":")[0], task))
        if role.startswith("designer:"):
            return {"ok": True, "result": "the signature is right: twice 3 is 6"}
        if len(asked) == 1:  # the test again, with what it expected before
            tb.execute("register_check", {"req_id": DOUBLE, "command": WRONG.replace("== 7", "> 6")})
        return {"ok": True, "result": "written again"}

    monkeypatch.setattr(base, "run_agent", agent)
    answers(monkeypatch, "return x * 2")
    stubfill.step(pid, DOUBLE)
    assert [who for who, _ in asked][:2] == ["verifier", "designer"]
    assert "THE VERIFIER REVISED ITS TEST, AND THE LAST BODY FAILS IT AS WELL:\nwritten again" in asked[1][1]
    assert f'raise NotImplementedError("stub: {DOUBLE}")' in (store.workspace(pid) / "mod.py").read_text()


def test_a_test_that_stays_sends_the_signature_to_the_designer_and_a_new_signature_gets_new_tests(pid, monkeypatch):
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(step=4, failure="3.5 must work"))
    asked = []

    def agent(pid, role, system, task, tb, **kw):
        asked.append(role.split(":")[0])
        path = tb.root / "mod.py"
        if role.startswith("designer:"):
            path.write_text(path.read_text().replace("def double(x: int) -> int:", "def double(x: float) -> float:"))
            return {"ok": True, "result": "floats are doubled too"}
        if asked.count("verifier") == 1:
            return {"ok": True, "result": "the test follows the docstring"}
        check = 'python3 -c "import mod; assert mod.double(3.5) == 7.0"'
        tb.execute("register_check", {"req_id": DOUBLE, "command": check})
        return {"ok": True, "result": "written for floats"}

    monkeypatch.setattr(base, "run_agent", agent)
    calls = answers(monkeypatch, "return x * 2")
    assert stubfill.step(pid, DOUBLE) == "filled"
    assert asked == ["verifier", "designer", "verifier"]
    s = plan(pid)["stubs"][DOUBLE]
    assert "x: float" in s["signature"] and "3.5" in s["check"] and s["filled_step"] == stub_plan.DISPUTE
    assert "def double(x: float) -> float:" in calls[0]["user"] and "floats are doubled too" in calls[0]["user"]


def test_when_test_and_signature_stay_a_worker_with_tools_goes_on(pid, monkeypatch):
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(step=4, failure="assert 5 == 6"))
    asked = []

    def agent(pid, role, system, task, tb, **kw):
        asked.append(role.split(":")[0])
        if role.startswith("builder:"):
            assert "SINCE THE DISPUTE:" in task and "both are right" in task
            (tb.root / "mod.py").write_text((tb.root / "mod.py").read_text().replace(
                f'raise NotImplementedError("stub: {DOUBLE}")', "return x * 2"))
        return {"ok": True, "result": "both are right"}

    monkeypatch.setattr(base, "run_agent", agent)
    answers(monkeypatch, "return x + 2")
    assert stubfill.step(pid, DOUBLE) == "filled"
    assert asked == ["verifier", "designer", "builder"]
    assert plan(pid)["stubs"][DOUBLE]["filled_step"] == stub_plan.DISPUTE


def test_a_revision_of_a_test_that_is_not_registered_does_not_stay_in_its_place(pid, monkeypatch):
    """RecipeManager2: in a dispute the Verifier emptied four cases of its test. register_check refused that four
    times, the file stayed as it was left, and the gate filled the stub against it."""
    test = store.workspace(pid) / ".loopsmith/acceptance/test_double.py"
    locked = "import mod\n\nassert mod.double(3) == 6\n"
    test.write_text(locked)
    stubfill.tested(pid, DOUBLE, "PYTHONPATH=. python3 .loopsmith/acceptance/test_double.py")
    clones.publish_checks(pid, "tests of the stubs")
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(step=4, failure="assert 5 == 6"))
    asked = []

    def agent(pid, role, system, task, tb, **kw):
        asked.append(role.split(":")[0])
        if role.startswith("verifier:"):
            test.write_text("import mod\n")  # it asserts nothing any more, and nothing is registered
        return {"ok": True, "result": "both are right"}

    monkeypatch.setattr(base, "run_agent", agent)
    answers(monkeypatch, "return x + 2")  # passes only what the Verifier left
    assert stubfill.step(pid, DOUBLE) == "failed" and test.read_text() == locked
    assert asked == ["verifier", "designer", "builder"]  # the test stays, so the signature is looked at
    s = plan(pid)["stubs"][DOUBLE]
    assert s["state"] == "unfilled" and "still a stub" in s["failure"]  # the worker after it wrote no body


def test_the_gate_of_a_stub_runs_its_test_as_it_was_registered(pid, monkeypatch):
    test = store.workspace(pid) / ".loopsmith/acceptance/test_double.py"
    test.write_text("import mod\n\nassert mod.double(3) == 6\n")
    stubfill.tested(pid, DOUBLE, "PYTHONPATH=. python3 .loopsmith/acceptance/test_double.py")
    clones.publish_checks(pid, "tests of the stubs")
    test.write_text("import mod\n")  # whatever wrote it: a worker's command, a run that was cut
    answers(monkeypatch, "return x + 2", "return x * 2")
    assert stubfill.step(pid, DOUBLE) == "failed" and "assert mod.double(3) == 6" in test.read_text()
    assert stubfill.step(pid, DOUBLE) == "filled"


def test_a_try_the_engine_was_stopped_in_is_made_again(pid, monkeypatch):
    """The shutdown at night, a new version: the step it cut is no failed try."""
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][DOUBLE].update(step=4, failure="assert 5 == 6"))
    asked = []

    def killed(pid, role, system, task, tb, **kw):
        asked.append(role.split(":")[0])
        raise KeyboardInterrupt  # the engine goes down in the Verifier's run

    monkeypatch.setattr(base, "run_agent", killed)
    with pytest.raises(KeyboardInterrupt):
        stubfill.step(pid, DOUBLE)
    s = plan(pid)["stubs"][DOUBLE]
    assert (s["step"], s["trying"]) == (stub_plan.DISPUTE, True)
    monkeypatch.setattr(base, "run_agent", lambda pid, role, system, task, tb, **kw: (
        asked.append(role.split(":")[0]), {"ok": True, "result": "both are right"})[1])
    answers(monkeypatch, "return x * 2")
    assert stubfill.step(pid, DOUBLE) == "filled"  # the dispute step again, not "waits for you"
    assert asked == ["verifier", "verifier", "designer"] and plan(pid)["stubs"][DOUBLE]["trying"] is False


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


def filled(pid, monkeypatch):
    plan(pid)
    answers(monkeypatch, "return x * 2", "return double(double(x))")
    for name in ("mod.py:double", "mod.py:quad"):
        assert stubfill.fill(pid, name) == "filled"
    return store.workspace(pid) / "mod.py"


def test_a_ticket_worker_that_keeps_the_design_passes(pid, monkeypatch):
    path = filled(pid, monkeypatch)
    assert stubfill.designed(store.load(pid)) and stubfill.kept(pid, ["mod.py"]) == []
    path.write_text(path.read_text().replace("return x * 2", "return x + x"))  # another body that is right
    assert stubfill.kept(pid, ["mod.py"]) == []


def test_a_changed_signature_a_missing_stub_and_a_broken_body_each_name_the_way_on(pid, monkeypatch):
    path = filled(pid, monkeypatch)
    text = path.read_text()
    path.write_text(text.replace("return x * 2", "return x * 3"))
    broken = stubfill.kept(pid, ["mod.py"])
    assert "mod.py:double fails its own tests" in broken[0] and "dispute_test" in broken[0]
    assert len(broken) == 2 and broken[1].startswith("mod.py:quad fails")  # it calls double
    assert stubfill.kept(pid, ["other.py"]) == []  # only the stubs of the files the ticket changed are run
    path.write_text(text.replace('"""Twice x."""', '"""Twice x."""   '))  # a space a merge left: no change
    assert stubfill.kept(pid, ["mod.py"]) == []
    path.write_text(text.replace("def double(x: int) -> int:", "def double(x: int, y: int = 0) -> int:"))
    broken = stubfill.kept(pid, [])
    assert "the signature of mod.py:double changed" in broken[0] and "dispute_signature" in broken[0]
    path.write_text(text[text.index("def quad"):])
    assert "mod.py:double is gone" in stubfill.kept(pid, [])[0] and "undo_changes" in stubfill.kept(pid, [])[0]


def test_a_ticket_worker_disputes_a_signature_and_the_plan_follows_the_designer(pid, monkeypatch):
    path = filled(pid, monkeypatch)
    ask = stubfill.worker_disputes(pid)["dispute_signature"]
    assert ask("mod.py:nothing", "why").startswith("error: 'mod.py:nothing' is no stub of the design")
    text = path.read_text()
    path.write_text(text.replace("def double(x: int) -> int:", "def double(x: float) -> float:"))
    assert ask("mod.py:double", "needs floats").startswith("error: mod.py:double is not as it was designed")
    path.write_text(text)

    def designer(pid, role, system, task, tb, **kw):
        assert "disputes its signature" in task and "needs floats" in task
        path.write_text(text.replace("def double(x: int) -> int:", "def double(x: float) -> float:"))
        return {"ok": True, "result": "floats it is"}
    monkeypatch.setattr(base, "run_agent", designer)
    said = ask("mod.py:double", "needs floats")
    assert said.startswith("floats it is") and "The signature changed" in said and "mod.py:quad" in said
    found = store.load(pid)["stub_plan"]["stubs"]
    assert found["mod.py:double"]["signature"].startswith("def double(x: float)")
    assert (found["mod.py:double"]["state"], found["mod.py:quad"]["state"]) != ("filled", "filled")


def test_a_ticket_worker_disputes_a_test_and_the_verifier_answers(pid, monkeypatch):
    filled(pid, monkeypatch)
    ask = stubfill.worker_disputes(pid)["dispute_test"]

    def verifier(pid, role, system, task, tb, **kw):
        tb.execute("register_check", {"req_id": "mod.py:double", "command": "python3 -c 'import mod'"})
        return {"ok": True, "result": "the test was wrong"}
    monkeypatch.setattr(base, "run_agent", verifier)
    assert "The test changed" in ask("mod.py:double", "line 1 contradicts the docstring")
    assert store.load(pid)["stub_plan"]["stubs"]["mod.py:double"]["check"] == "python3 -c 'import mod'"
    monkeypatch.setattr(base, "run_agent", lambda *a, **kw: {"ok": True, "result": "it is right"})
    assert "The test stays" in ask("mod.py:double", "again")


HOLLOW = ("import mod\n\ntry:\n    mod.double(3)\n    raise SystemExit(1)\nexcept NotImplementedError:\n    pass\n")


def test_a_filled_stub_that_is_still_empty_is_unfilled_and_its_hollow_test_is_written_again(pid, monkeypatch):
    """The recipe manager's get_matching_recipes: "filled at step 3" with `raise NotImplementedError` as its body,
    under a locked test that expected exactly that. The app answered 500 where it was called."""
    said = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text="", **data: said.append(text))
    ws = store.workspace(pid)
    (ws / ".loopsmith/acceptance/test_double.py").write_text(HOLLOW)
    hollow = "PYTHONPATH=. python3 .loopsmith/acceptance/test_double.py"
    assert stubfill.counts(pid, ws, DOUBLE, {"command": hollow}) is None and "not taken" in said.pop()
    assert stubfill.counts(pid, ws, QUAD, {"command": CHECKS[QUAD]}) == {"command": CHECKS[QUAD]}
    assert stubfill.counts(pid, ws, DOUBLE, None) is None and not said

    def before_the_rule(p):
        stubs_ = p["stub_plan"]["stubs"]
        stubs_[DOUBLE].update(check=hollow, step=3)
        for s in stubs_.values():
            s.pop("proved")
        stub_plan.fill(p["stub_plan"], DOUBLE)
    store.mutate(pid, before_the_rule)
    assert plan(pid)["stubs"][QUAD]["state"] == "unfilled"  # what it waited for counted as filled

    assert stubfill.unproven(pid) == [DOUBLE]
    p = plan(pid)
    s = p["stubs"][DOUBLE]
    assert (s["state"], s["check"], s["step"], s["failure"]) == ("unfilled", "", 0, "")
    assert stub_plan.untested(p) == [DOUBLE] and p["stubs"][QUAD]["state"] == "blocked"
    assert p["stubs"][QUAD]["check"] == CHECKS[QUAD] and p["stubs"][QUAD]["proved"]  # red on the empty stub: it stays
    assert any("still a stub" in t and DOUBLE in t for t in said) and any("written again" in t for t in said)
    assert stubfill.unproven(pid) == []  # each test is tried once
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"][QUAD].update(proved=True))  # taken under an older rule
    assert stubfill.unproven(pid) == [] and plan(pid)["stubs"][QUAD]["proved"] == stubgate.PROOF  # tried once more
