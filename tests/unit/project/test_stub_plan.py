from dataclasses import dataclass

import pytest

from app.project import stub_plan as sp


@dataclass
class F:
    name: str
    empty: bool = True
    calls: tuple[str, ...] = ()
    signature: str = "def f()"
    says: str = ""

    @property
    def file(self) -> str:
        return self.name.split(":")[0]


A, B, C = "m.py:a", "m.py:b", "m.py:c"


def plan(*found, checks=True):
    p = sp.new()
    sp.sync(p, found or [F(A, calls=(B,)), F(B), F(C)], "api", "cook")
    for s in p["stubs"].values():
        s["check"] = "pytest x" if checks else ""
    return p


def states(p):
    return {n: s["state"] for n, s in p["stubs"].items()}


def test_a_state_changes_only_along_the_table():
    p = plan()
    assert states(p) == {A: "blocked", B: "unfilled", C: "unfilled"}
    with pytest.raises(ValueError, match="cannot go from blocked to filled"):
        sp.move(p, A, "filled")
    assert states(p)[A] == "blocked"
    sp.fill(p, B, now=10.0)
    assert states(p) == {A: "unfilled", B: "filled", C: "unfilled"}  # what waited for it goes on
    sp.dispute(p, C, "signature")
    with pytest.raises(ValueError):
        sp.move(p, C, "filled")
    sp.decided(p, C, changed=True)
    assert states(p)[C] == "unfilled" and (p["stubs"][C]["disputes"], p["stubs"][C]["changed"]) == (1, 1)


def test_tickets_are_the_unfilled_stubs_a_stub_after_those_it_calls():
    p = plan()
    assert sp.order(p) == [B, C, A] and sp.ready(p) == [B, C]
    sp.fill(p, B)
    assert sp.order(p) == [A, C] and sp.ready(p) == [A, C]
    circle = plan(F(A, calls=(B,)), F(B, calls=(A,)))
    assert sp.order(circle) == [A, B] and sp.ready(circle) == []


def test_a_stub_without_a_test_does_not_start():
    p = plan(checks=False)
    assert sp.ready(p) == [] and sp.untested(p) == [A, B, C]


def test_the_plan_follows_the_code():
    p = plan()
    sp.fill(p, B)
    sp.fill(p, A)
    full = F("m.py:written", empty=False)
    assert sp.sync(p, [F(A, False, (B,)), F(B, False, signature="def b(x: int)"), F(C), full]) == [B, A]
    assert states(p) == {A: "blocked", B: "unfilled", C: "unfilled"}  # code written in full is no stub
    assert p["stubs"][B]["why"] == "its signature changed" and p["stubs"][A]["why"] == f"waits for {B}"
    assert (p["stubs"][A]["system"], p["stubs"][A]["story"]) == ("api", "cook")  # the first story keeps it
    sp.fill(p, B)
    assert sp.sync(p, [F(A, True, (B,)), F(B, True, signature="def b(x: int)")]) == [B]  # a filled body that is gone
    assert C not in p["stubs"] and p["stubs"][B]["why"] == "its body is gone"


def test_a_failing_stub_climbs_each_step_once_and_never_starts_again():
    p = plan(F(A))
    assert [sp.begin(p, A, now=5.0) for _ in range(2)] == [sp.LEAF, sp.AGAIN]
    sp.fill(p, A, now=65.0)
    assert p["stubs"][A]["filled_step"] == 2
    sp.move(p, A, sp.UNFILLED, "its gate fails later")
    assert [sp.begin(p, A) for _ in range(5)] == [sp.BIG, sp.TOOLS, sp.DISPUTE, sp.USER, sp.USER]
    assert sp.ready(p) == [] and sp.waiting(p) == [A] and p["stubs"][A]["started"] == 5.0


def test_what_a_later_story_asks_of_a_stub_is_new_work():
    p = plan(F(A, signature="# @serves cook/a\ndef a()"))
    assert [sp.begin(p, A, now=5.0) for _ in range(2)] == [1, 2]
    sp.fill(p, A, now=65.0)
    serves_more = F(A, False, signature="# @serves cook/a\n# @serves cook/b\ndef a()")
    assert sp.sync(p, [serves_more], story="shop", anew=True) == []  # its body has nothing new to do
    assert p["stubs"][A]["signature"] == serves_more.signature and p["stubs"][A]["check"]
    assert sp.sync(p, [F(A, signature="# @serves cook/a\ndef a(x)")], story="shop", anew=True) == [A]
    s = p["stubs"][A]
    assert (s["step"], s["started"], s["check"], s["story"]) == (0, 0.0, "", "cook") and sp.ready(p) == []
    s["check"] = "pytest x"
    for _ in range(6):
        sp.begin(p, A)
    assert sp.again(p, "shop") == [A] and s["step"] == 0  # the story that is built goes on with it


def test_a_test_that_reached_an_empty_stub_is_no_failed_try():
    p = plan(F(A), F(B))
    assert sp.begin(p, A) == 1
    sp.not_counted(p, A, [B, "m.py:gone"])
    s = p["stubs"][A]
    assert (s["step"], s["calls"], s["state"]) == (0, [B], "blocked")


def test_entry_points_requirements_and_the_gaps_of_a_design():
    p = plan()
    sp.link(p, {A: ["cook/scale-a-recipe"]})
    assert sp.reached(p, A) == [A, B]
    assert sp.gaps(p, ["cook/scale-a-recipe", "cook/round"]) == [
        "the requirement cook/round has no entry point: write `# @serves cook/round` above the function that serves "
        "it",
        f"no entry point reaches the stub {C}: link the entry point that needs it, or remove it"]
    sp.link(p, {C: ["cook/round"]})
    assert sp.gaps(p, ["cook/scale-a-recipe", "cook/round"]) == []


def test_what_is_measured():
    p = plan(F(A), F(B), F(C))
    p["stubs"][C]["story"] = "shop"
    assert sp.measures(p)["per_minute"] == 0.0 and sp.measures(p)["first_call"] == 0
    for name, start, end, steps in ((A, 100.0, 130.0, 1), (B, 100.0, 220.0, 3)):
        for _ in range(steps):
            sp.begin(p, name, now=start)
        sp.fill(p, name, now=end)
    sp.dispute(p, C, "test")
    m = sp.measures(p, "cook")
    assert (m["stubs"], m["filled"], m["per_minute"], m["first_call"]) == (2, 2, 0.8, 50)
    assert m["at_step"] == {1: 1, 2: 0, 3: 1, 4: 0, 5: 0} and sp.measures(p)["disputes"] == 1


def test_an_entry_point_keeps_the_requirements_of_earlier_stories():
    p = plan()
    sp.link(p, {A: ["REQ-1"]})
    sp.link(p, {A: ["REQ-2", "REQ-1"]})
    assert p["links"] == {A: ["REQ-1", "REQ-2"]}


def test_with_only_linked_an_empty_function_no_entry_point_reaches_is_left_alone():
    p = sp.new()
    sp.link(p, {A: ["REQ-1"]})
    other = F("other.py:later")
    assert sp.sync(p, [F(A, calls=[B]), F(B), other], "api", "F1", only_linked=True) == []
    assert sorted(p["stubs"]) == [A, B] and p["calls"]["other.py:later"] == []
    sp.link(p, {"other.py:later": ["REQ-2"]})  # a later story links it: its stub now
    sp.sync(p, [F(A, calls=[B]), F(B), other], "api", "F2", only_linked=True)
    assert p["stubs"]["other.py:later"]["story"] == "F2" and p["stubs"][A]["story"] == "F1"


def test_an_entry_point_that_is_no_function_is_a_gap():
    p = plan()
    sp.link(p, {"nowhere.py:main": ["REQ-1"]})
    assert any("nowhere.py:main is no function" in g for g in sp.gaps(p, ["REQ-1"]))


def test_spaces_at_the_end_of_a_line_are_no_change_of_a_signature():
    """The recipe manager's TKT-115 passed every check and was refused three times for a signature that differed from
    the design by one space on two empty lines of its docstring, left by a merge."""
    designed = 'def b(x: int) -> int:\n    """Twice x.\n    \n    Args: x\n    """'
    merged = 'def b(x: int) -> int:\n    """Twice x.\n     \n    Args: x  \n    """\n'
    assert sp.same_signature(designed, merged) and sp.same_signature(merged, designed)
    assert not sp.same_signature(designed, designed.replace("x: int", "x: float"))
    assert not sp.same_signature(designed, designed.replace("    Args", "   Args"))  # an indentation is not the end
    p = sp.new()
    sp.sync(p, [F(B, signature=designed)])
    sp.begin(p, B)
    sp.fill(p, B)
    assert sp.sync(p, [F(B, False, signature=merged)]) == [] and p["stubs"][B]["state"] == "filled"
    assert p["stubs"][B]["signature"] == designed


def test_a_function_of_the_story_that_no_entry_point_reaches_is_left_out():
    """RecipeManager2's first story: six endpoints were stubs, the six service functions they pass on to stayed the
    skeleton's placeholders, and no body could pass."""
    mine, later = "not implemented yet (F1)", "not implemented yet (F2)"
    found = [F("api.py:create"), F("svc.py:Service.create", says=mine), F("svc.py:Service.scale", says=later),
             F("svc.py:Service.read", says=mine), F("api.py:read", calls=("svc.py:Service.read",)),
             F("svc.py:Base.run"), F("svc.py:done", empty=False, says=mine)]
    assert sp.left_out(found, ["api.py:create", "api.py:read"], "F1") == ["svc.py:Service.create"]
    assert sp.left_out(found, ["api.py:create", "svc.py:Service.create", "api.py:read"], "F1") == []
    assert sp.left_out(found, [], "F3") == []
    said = sp.say_left_out("svc.py:Service.create", "F1")
    assert '"not implemented yet (F1)"' in said and "`# @calls Service.create`" in said and "Delete it" in said


def test_a_failed_try_keeps_its_body():
    p = plan()
    sp.failed(p, B, "assert 1 == 2", "return 1")
    assert (p["stubs"][B]["failure"], p["stubs"][B]["body"]) == ("assert 1 == 2", "return 1")
    sp.failed(p, B, "refused: no body")
    assert p["stubs"][B]["body"] == ""


def test_an_unfinished_story_is_set_aside_while_another_one_is_built():
    p = plan(F(A, False))
    p["stubs"][A] = plan(F(A))["stubs"][A] | {"story": "F1", "state": sp.FILLED, "check": "pytest a.py"}
    sp.link(p, {A: ["x/a"]})
    dev = [F(A, False)]
    mine = [F(A, True, (B,), "def a(x)"), F(B)]
    sp.link(p, {A: ["x/b"]})
    sp.sync(p, mine, story="F2", only_linked=True, anew=True)
    p["stubs"][A]["check"] = "pytest a.py"  # written again for F2
    p["stubs"][B].update(check="pytest b.py", step=2)
    sp.set_aside(p, "F2", {"x/b"}, dev)
    assert states(p) == {A: "filled"} and p["links"] == {A: ["x/a"]} and p["stubs"][A]["signature"] == "def f()"
    assert p["stubs"][A]["check"] == ""  # the file holds the test of F2's signature
    assert sp.gaps(p, ["x/a"]) == [] and set(sp.everywhere(p)) == {A, B}
    assert sp.take_up(p, "F2", mine) == [] and not p["aside"]
    assert states(p) == {A: "blocked", B: "unfilled"} and p["links"] == {A: ["x/a", "x/b"]}
    assert (p["stubs"][B]["step"], p["stubs"][A]["check"], p["stubs"][A]["story"]) == (2, "pytest a.py", "F1")
    sp.set_aside(p, "F2", {"x/b"}, dev)
    p["stubs"][A]["check"] = "pytest other.py"  # another story wrote it again meanwhile
    sp.take_up(p, "F2", mine)
    assert p["stubs"][A]["check"] == ""


def test_a_thrown_away_design_leaves_the_stubs_of_other_stories_as_development_has_them():
    p = plan(F(A), F(B, calls=(A,)))
    p["stubs"][A].update(story="F1", check="pytest a.py", state=sp.UNFILLED, signature="changed by F2")
    p["stubs"][B].update(story="F2", check="pytest b.py")
    p["links"] = {B: ["REQ-2"], A: ["REQ-1", "REQ-2"]}
    assert sp.drop_story(p, "F2", {"REQ-2"}, [F(A, False)]) == ["pytest a.py", "pytest b.py"]
    assert list(p["stubs"]) == [A] and p["links"] == {A: ["REQ-1"]}
    a = p["stubs"][A]
    assert (a["state"], a["signature"], a["check"]) == (sp.FILLED, F(A, False).signature, "")
