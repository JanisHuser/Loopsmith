import pytest

from app.agents import base
from app.core import llm, store
from app.loop import features, runner, stubstory
from app.project import feature_plan, stub_plan

CALC = '''def main(argv: list[str]) -> int:
    """Run the command."""
    raise NotImplementedError("not implemented yet (F1)")


def later(x: int) -> int:
    """Another feature's."""
    raise NotImplementedError("not implemented yet (F2)")
'''
ADD = '''def add(a: int, b: int) -> int:
    """Return a + b."""
    raise NotImplementedError


'''
MAIN = '''def main(argv: list[str]) -> int:
    """Run the command."""
    return add(int(argv[0]), int(argv[1]))
'''


CHECK = 'python3 -c "import calc; assert calc.add(2, 3) == 5"'


class Go:
    def is_set(self):
        return False


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setenv("STUB_LOOP", "true")
    p = store.create_project("calc", "a calculator")
    p["requirements"] = [{"id": r, "title": r, "description": "adds", "acceptance_criteria": ["2 + 3 is 5"],
                          "verification": kind, "priority": "must"}
                         for r, kind in (("REQ-1", "automated"), ("REQ-2", "review"))]
    p["plan"] = {"stack": "Python 3", "contract": "calc.py: main(argv)", "tasks": [],
                 "structure": {"preset": "custom", "layout": ["calc.py"]},
                 "features": [{"id": "F1", "goal": "add", "requirements": ["REQ-1"]},
                              {"id": "F2", "goal": "docs", "requirements": ["REQ-2"]}]}
    feature_plan.normalize(p["plan"], ["REQ-1", "REQ-2"])
    store.save(p)
    (store.workspace(p["id"]) / "calc.py").write_text(CALC)
    return p["id"]


def feature(pid, sid="F1"):
    return next(f for f in store.load(pid)["plan"]["features"] if f["id"] == sid)


def team(monkeypatch, gaps_first=False):
    """A designer that adds the stub `add` and lets main call it, and a Verifier that tests every stub."""
    runs = []

    def agent(pid, role, system, task, tb, **kw):
        runs.append(role)
        path = tb.root / "calc.py"
        if role.startswith("designer:"):
            assert "ITS REQUIREMENTS" in task and "REQ-1 [must]" in task and "REQ-2" not in task
            path.write_text(ADD + path.read_text().replace(CALC.split("\n\n\n")[0] + "\n", MAIN))
            if not (gaps_first and runs.count(role) == 1):
                assert tb.execute("link_entry_point", {"entry": "calc.py:main", "requirements": "REQ-9"})[0] \
                    .startswith("error: REQ-9 is no requirement of this story")
                tb.execute("link_entry_point", {"entry": "calc.py:main", "requirements": "REQ-1"})
            return {"ok": True, "result": "add is a stub"}
        name = role.partition(":")[2]
        tb.execute("register_check", {"req_id": name, "command": CHECK})
        return {"ok": True, "result": "tested"}

    monkeypatch.setattr(base, "run_agent", agent)
    return runs


def test_only_python_projects_loopsmith_started_and_stories_checked_by_tests(pid, monkeypatch):
    p = store.load(pid)
    assert stubstory.on(p) and stubstory.applies(p, feature(pid)) and not stubstory.applies(p, feature(pid, "F2"))
    assert not stubstory.on({**p, "plan": {**p["plan"], "stack": "TypeScript"}})
    named = {**p["plan"], "stack": "fastapi-service", "test": {"command": "python -m pytest -v"}}
    assert stubstory.on({**p, "plan": named})  # the stack is the name of a layout: its tests say it is Python
    assert not stubstory.on({**p, "plan": {**named, "test": {"command": "npm test"}}})
    assert not stubstory.on({**p, "repo": {"mode": "clone"}})
    monkeypatch.setenv("STUB_LOOP", "false")
    assert not stubstory.on(p)


def test_the_architecture_of_a_project_built_from_stubs_is_a_skeleton_without_the_stories_code(pid, monkeypatch):
    """The first run with real models: a ticket of F0 implemented the whole library, and the designer of two stories
    found nothing left to design."""
    from app.loop import features
    from app.project import tickets
    p = store.load(pid)
    arch, story = (tickets.add(p, sid, "work", "story") for sid in ("F0", "F1"))
    assert "BUILT FROM STUBS" in features._instruction(p, "F0", arch) and "no function body with logic" in \
        features._instruction(p, "F0", arch)
    assert "BUILT FROM STUBS" not in features._instruction(p, "F1", story)
    monkeypatch.setenv("STUB_LOOP", "false")
    assert "BUILT FROM STUBS" not in features._instruction(p, "F0", arch)


def test_a_story_is_designed_once_and_every_stub_it_reaches_gets_a_test(pid, monkeypatch):
    runs = team(monkeypatch)
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    plan = store.load(pid)["stub_plan"]
    assert list(plan["stubs"]) == ["calc.py:add"]  # not the placeholder of another feature, which stays as it was
    text = (store.workspace(pid) / "calc.py").read_text()
    assert '"stub: calc.py:add"' in text and '"not implemented yet (F2)"' in text
    s = plan["stubs"]["calc.py:add"]
    assert (s["story"], s["state"]) == ("F1", "unfilled") and "calc.add(2, 3)" in s["check"]
    assert plan["links"] == {"calc.py:main": ["REQ-1"]} and "{file}" in plan["typecheck"]
    assert feature(pid)["designed"] and runs == ["designer:" + pid, "verifier:calc.py:add"]
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    assert len(runs) == 2  # neither designed nor tested again


def test_a_design_with_gaps_goes_back_to_the_designer_once(pid, monkeypatch):
    runs = team(monkeypatch, gaps_first=True)
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    assert [r.split(":")[0] for r in runs] == ["designer", "designer", "verifier"]
    assert store.load(pid)["stub_plan"]["links"] == {"calc.py:main": ["REQ-1"]}


def test_the_stubs_of_a_story_are_filled_and_what_was_measured_is_reported(pid, monkeypatch):
    team(monkeypatch)
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    monkeypatch.setattr(llm, "chat", lambda *a, **kw: {"content": "```python\nreturn a + b\n```"})
    said = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text="", **data: said.append((text, data)))
    stubstory.fill(pid, Go(), "F1", "Feature F1")
    assert "    return a + b\n" in (store.workspace(pid) / "calc.py").read_text()
    assert store.load(pid)["stub_plan"]["stubs"]["calc.py:add"]["state"] == "filled"
    text, data = said[-1]
    assert "1/1 stubs filled, 100 % at the first call" in text and data["measures"]["filled"] == 1
    stubstory.fill(pid, Go(), "F1", "Feature F1")  # nothing left: no model call, no error


def test_a_stub_no_step_fills_does_not_hold_the_story_up(pid, monkeypatch):
    team(monkeypatch)
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    store.mutate(pid, lambda p: p["stub_plan"]["stubs"]["calc.py:add"].update(step=stub_plan.DISPUTE))
    said = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text="", **data: said.append(text))
    stubstory.fill(pid, Go(), "F1", "Feature F1")
    assert "0/1 stubs filled" in said[-1] and "1 wait for you: calc.py:add" in said[-1]


def test_a_stop_ends_the_filling(pid, monkeypatch):
    team(monkeypatch)
    stubstory.design(pid, Go(), feature(pid), "Feature F1")

    class Stop:
        def is_set(self):
            return True
    with pytest.raises(runner.Stopped):
        stubstory.fill(pid, Stop(), "F1", "Feature F1")


def test_stories_built_from_stubs_run_one_at_a_time(pid, monkeypatch):
    launched = []
    monkeypatch.setattr(features, "_launch", lambda pid, sid: launched.append(sid))

    def skeleton_done(p):
        feature_plan.normalize(p["plan"], ["REQ-1", "REQ-2"])
        for f in p["plan"]["features"]:
            f["status"] = "done" if f["id"] == feature_plan.ARCH_ID else f["status"]
    store.mutate(pid, skeleton_done)
    assert features.schedule(pid) == ["F1"]
    monkeypatch.setattr(runner, "lanes_running", lambda pid: {"F1"})
    assert features.schedule(pid) == [] and launched == ["F1"]
    monkeypatch.setattr(runner, "lanes_running", lambda pid: {"F2"})
    assert features.schedule(pid) == []  # and it waits until the lanes are empty
    monkeypatch.setenv("STUB_LOOP", "false")
    monkeypatch.setattr(runner, "lanes_running", lambda pid: {"F1"})
    assert features.schedule(pid) == ["F2"]  # without stubs, beside the running F1


def test_a_story_whose_tickets_were_started_stays_a_ticket_story_and_planned_ones_give_way(pid, monkeypatch):
    """The stub loop switched on in a project that is half built: the recipe manager had two stories with tickets in
    work and one planned ahead."""
    from app.project import tickets

    def plan(p):
        tickets.add(p, "F1", "planned ahead", "story")
        tickets.add(p, "F1", "another", "story")
    store.mutate(pid, plan)
    p = store.load(pid)
    assert stubstory.applies(p, feature(pid)) and stubstory.turn(p, [feature(pid)], set()) == [feature(pid)]
    store.mutate(pid, lambda p: p["tickets"][0].update(status="in_progress"))
    assert not stubstory.applies(store.load(pid), feature(pid))  # somebody works on it: tickets
    assert stubstory.turn(store.load(pid), [feature(pid), feature(pid, "F2")], {"F9"}) == \
        [feature(pid), feature(pid, "F2")]  # stories built from tickets run side by side
    store.mutate(pid, lambda p: p["tickets"][0].update(status="backlog"))
    said = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text="", **data: said.append(text))
    team(monkeypatch)
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    p = store.load(pid)
    assert [t["status"] for t in p["tickets"]] == ["cancelled", "cancelled"]
    assert "built from stubs" in p["tickets"][0]["history"][-1]["note"] and "2 ticket(s) planned" in said[0]
    assert stubstory.applies(p, feature(pid))  # designed: its own later tickets do not change what it is
