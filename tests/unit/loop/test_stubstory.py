import pytest

from app.agents import base
from app.core import llm, store
from app.loop import runner, stubstory
from app.project import feature_plan, stub_plan

from .. import plans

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
    p = store.create_project("calc", "a calculator")
    p["requirements"] = [{"id": r, "title": r, "description": "adds", "acceptance_criteria": ["2 + 3 is 5"],
                          "verification": kind, "priority": "must"}
                         for r, kind in (("REQ-1", "automated"), ("REQ-2", "review"))]
    p["plan"] = {"stack": "Python 3", "contract": "calc.py: main(argv)", "tasks": [],
                 "structure": {"preset": "custom", "layout": ["calc.py"]},
                 "features": [{"id": "F1", "goal": "add", "requirements": ["REQ-1"]},
                              {"id": "F2", "goal": "docs", "requirements": ["REQ-2"]}]}
    plans.fill(p["plan"], ["REQ-1", "REQ-2"])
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
            assert "ITS REQUIREMENTS" in task and "REQ-1" in task and "REQ-2" not in task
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


def test_a_python_project_is_built_from_stubs_and_no_other(pid):
    p = store.load(pid)
    assert stubstory.on(p) and stubstory.applies(p, feature(pid)) and not stubstory.applies(p, feature(pid, "F2"))
    assert stubstory.automated(p, {"requirements": ["REQ-1", "REQ-2"]}) == ["REQ-1"]
    assert not stubstory.on({**p, "plan": {**p["plan"], "stack": "TypeScript"}})
    named = {**p["plan"], "stack": "fastapi-service", "test": {"command": "python -m pytest -v"}}
    assert stubstory.on({**p, "plan": named})  # the stack is the name of a layout: its tests say it is Python
    assert not stubstory.on({**p, "plan": {**named, "test": {"command": "npm test"}}})
    assert stubstory.on({**p, "repo": {"mode": "clone"}})  # a cloned project too: only what is empty is a stub


def test_where_no_stub_stands_for_the_work_code_makes_the_ticket_once(pid, monkeypatch):
    said = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text="", **data: said.append(text))
    store.mutate(pid, lambda p: plans.fill(p["plan"], ["REQ-1", "REQ-2"]))
    arch = feature(pid, feature_plan.ARCH_ID)
    made = stubstory.planned(pid, arch, "Feature F0")
    t = store.load(pid)["tickets"][0]
    assert made == [t["id"]] and (t["title"], t["created_by"], t["feature"]) == ("Project skeleton", "loopsmith", "F0")
    assert "one test that imports the package" in t["description"] and "1 ticket(s)" in said[0]
    assert stubstory.planned(pid, arch, "Feature F0") == []
    assert stubstory.planned(pid, feature(pid), "Feature F1") == []  # its requirement is checked by a test: stubs
    review = stubstory.planned(pid, feature(pid, "F2"), "Feature F2")
    t = store.load(pid)["tickets"][1]
    assert review == [t["id"]] and t["title"] == "REQ-2: REQ-2" and t["requirements"] == ["REQ-2"]
    assert "Acceptance criteria" in t["description"] and stubstory.planned(pid, feature(pid, "F2"), "F2") == []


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
    assert "BUILT FROM STUBS" not in features._instruction({**p, "repo": {"mode": "clone"}}, "F0", arch)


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


HELPER = '''def parse(text: str) -> int:
    """The number a word stands for."""
    raise NotImplementedError("not implemented yet (F1)")


'''


def leaves_out(monkeypatch, closes_at=2):
    """A designer that leaves `parse`, a placeholder of the story, without a stub until its run number closes_at."""
    runs = team(monkeypatch)
    usual = base.run_agent

    def agent(pid, role, system, task, tb, **kw):
        path = tb.root / "calc.py"
        if not role.startswith("designer:"):
            return usual(pid, role, system, task, tb, **kw)
        if "def add" in path.read_text():  # a later run: only the gap is closed
            runs.append(role)
            assert "YOUR DESIGN HAS GAPS" in task and 'calc.py:parse still says "not implemented yet (F1)"' in task
        else:
            usual(pid, role, system, task, tb, **kw)
            path.write_text(HELPER + path.read_text())
        if runs.count(role) >= closes_at:
            calls = '"""Return a + b.\n\n    Calls: parse\n    """'
            path.write_text(path.read_text().replace('"""Return a + b."""', calls))
        tb.execute("link_entry_point", {"entry": "calc.py:main", "requirements": "REQ-1"})
        return {"ok": True, "result": "designed"}

    monkeypatch.setattr(base, "run_agent", agent)
    return runs


def test_a_design_that_leaves_a_function_of_the_story_out_goes_back_to_the_designer(pid, monkeypatch):
    runs = leaves_out(monkeypatch)
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    assert [r.split(":")[0] for r in runs] == ["designer", "designer", "verifier", "verifier"]
    plan = store.load(pid)["stub_plan"]
    assert sorted(plan["stubs"]) == ["calc.py:add", "calc.py:parse"] and plan["stubs"]["calc.py:add"]["calls"] == [
        "calc.py:parse"]
    assert feature(pid)["designed"]


def stubs_of(pid):
    from app.workspace import stubs
    return stubs.read(store.workspace(pid))


def test_a_gap_no_second_design_closes_is_not_designed_a_third_time(pid, monkeypatch):
    runs = leaves_out(monkeypatch, closes_at=99)
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    assert stub_plan.left_out(stubs_of(pid), store.load(pid)["stub_plan"]["links"], "F1") == ["calc.py:parse"]
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    assert len([r for r in runs if r.startswith("designer")]) == 2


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


STORY_MD = "---\ntitle: Add in the shell\n---\nA shell user wants to add integers without another program.\n"
ADD_MD = ("---\ntitle: Add two numbers\nstatus: agreed\n---\nThe calculator prints the sum of two integers.\n\n"
          "## Examples\n- `add 2 3` → prints 5\n")
SYSTEM_MD = "---\ntitle: Calculator\nstatus: {status}\n---\nAdds integers on the command line.\n\n## Stack\nPython\n"


def filed_story(pid, system="agreed"):
    """The project's F1 is the story `add-in-the-shell`, a folder of requirement files, with one system file."""
    ws = store.workspace(pid)
    (ws / "docs/requirements/add-in-the-shell").mkdir(parents=True)
    (ws / "docs/requirements/add-in-the-shell/story.md").write_text(STORY_MD)
    (ws / "docs/requirements/add-in-the-shell/add-two-numbers.md").write_text(ADD_MD)
    (ws / "docs/architecture").mkdir()
    (ws / "docs/architecture/calculator.md").write_text(SYSTEM_MD.format(status=system))

    def change(p):
        p["requirements"][0]["file"] = "add-in-the-shell/add-two-numbers"
        next(f for f in p["plan"]["features"] if f["id"] == "F1")["folder"] = "add-in-the-shell"
    store.mutate(pid, change)


def test_a_story_of_requirement_files_is_designed_from_its_files_for_each_agreed_system(pid, monkeypatch):
    filed_story(pid)
    tasks = []

    def agent(pid, role, system, task, tb, **kw):
        if role.startswith("designer:"):
            tasks.append((role, task))
            path = tb.root / "calc.py"
            path.write_text(ADD + path.read_text().replace(CALC.split("\n\n\n")[0] + "\n", MAIN))
            link = {"entry": "calc.py:main", "requirements": "add-in-the-shell/nope"}
            assert tb.execute("link_entry_point", link)[0].startswith(
                "error: there is no requirement add-in-the-shell/nope")
            tb.execute("link_entry_point", {**link, "requirements": "add-in-the-shell/add-two-numbers"})
            return {"ok": True, "result": "add is a stub"}
        tb.execute("register_check", {"req_id": role.partition(":")[2], "command": CHECK})
        return {"ok": True, "result": "tested"}

    monkeypatch.setattr(base, "run_agent", agent)
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    ((role, task),) = tasks
    assert role == "designer:calculator" and "THE SYSTEM (calculator):" in task
    assert "Adds integers on the command" in task and "ITS REQUIREMENTS (link" not in task
    assert "THE STORY AND ITS REQUIREMENTS" in task and "`add 2 3` → prints 5" in task
    assert "The skeleton of the system exists" in task
    plan = store.load(pid)["stub_plan"]
    assert plan["links"] == {"calc.py:main": ["add-in-the-shell/add-two-numbers"]}
    s = plan["stubs"]["calc.py:add"]
    assert (s["story"], s["system"], s["state"]) == ("F1", "calculator", "unfilled") and feature(pid)["designed"]


def test_without_an_agreed_system_the_story_is_designed_from_the_plan(pid, monkeypatch):
    filed_story(pid, system="draft")
    runs = team(monkeypatch)
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    assert runs == ["designer:" + pid, "verifier:calc.py:add"]
    assert store.load(pid)["stub_plan"]["links"] == {"calc.py:main": ["REQ-1"]}


def test_what_the_designer_implemented_itself_is_a_stub_again(pid, monkeypatch):
    body = ("    x = a\n    y = b\n    total = x + y\n    checked = int(total)\n    result = checked\n"
            "    return result\n")
    needs = []

    def agent(pid, role, system, task, tb, **kw):
        if role.startswith("designer:"):
            needs.append(tb.finish_gate()[1])
            path = tb.root / "calc.py"
            path.write_text(ADD.replace("    raise NotImplementedError\n", body)
                            + path.read_text().replace(CALC.split("\n\n\n")[0] + "\n", MAIN))
            tb.execute("link_entry_point", {"entry": "calc.py:main", "requirements": "REQ-1"})
            assert "calc.py:add has a body of 6 lines" in tb.finish_gate()[1]
            return {"ok": False, "result": "finish refused 3 times"}
        tb.execute("register_check", {"req_id": role.partition(":")[2], "command": CHECK})
        return {"ok": True, "result": "tested"}

    monkeypatch.setattr(base, "run_agent", agent)
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    assert "the requirement REQ-1 has no entry point" in needs[0]  # what the run must serve is its finish gate's
    text = (store.workspace(pid) / "calc.py").read_text()
    assert 'raise NotImplementedError("stub: calc.py:add")' in text and "total = x + y" not in text
    assert '"""Return a + b."""' in text and "return add(int(argv[0]), int(argv[1]))" in text  # wiring stays
    assert store.load(pid)["stub_plan"]["stubs"]["calc.py:add"]["state"] == "unfilled"
    evs, _ = store.read_events(pid, 0)
    assert any("The designer wrote 1 body(ies) itself" in e["text"] for e in evs)


def test_a_test_that_passes_on_the_empty_stub_is_refused_and_never_taken(pid, monkeypatch):
    """Red before green, by code: the Verifier of the recipe manager's first stub asserted that the stub raises
    NotImplementedError. It is told at register_check; registering the same again is not taken either."""
    told, said = [], []

    def agent(pid, role, system, task, tb, **kw):
        path = tb.root / "calc.py"
        if role.startswith("designer:"):
            path.write_text(ADD + path.read_text().replace(CALC.split("\n\n\n")[0] + "\n", MAIN))
            tb.execute("link_entry_point", {"entry": "calc.py:main", "requirements": "REQ-1"})
            return {"ok": True, "result": "add is a stub"}
        for _ in range(2):
            told.append(tb.execute("register_check", {"req_id": role.partition(":")[2],
                                                      "command": 'python3 -c "import calc"'})[0])
        return {"ok": True, "result": "tested"}

    monkeypatch.setattr(base, "run_agent", agent)
    emit = store.emit
    monkeypatch.setattr(store, "emit", lambda pid, kind, text="", **data: (said.append(text), emit(pid, kind, text,
                                                                                                    **data))[1])
    stubstory.design(pid, Go(), feature(pid), "Feature F1")
    assert told[0].startswith("error: not registered") and "still an empty stub" in told[0]
    assert "must FAIL now" in told[0] and "register_check again" in told[0]
    plan = store.load(pid)["stub_plan"]
    assert plan["stubs"]["calc.py:add"]["check"] == "" and stub_plan.untested(plan) == ["calc.py:add"]
    assert any("not taken" in t for t in said)


def test_in_a_language_whose_stubs_cannot_be_read_every_requirement_is_a_ticket(pid):
    store.mutate(pid, lambda p: p["plan"].update(stack="TypeScript"))
    assert not stubstory.applies(store.load(pid), feature(pid))
    assert len(stubstory.planned(pid, feature(pid), "Feature F1")) == 1
    assert store.load(pid)["tickets"][0]["key"] == "build:REQ-1"


def test_a_cloned_project_starts_with_the_check_that_it_works(pid):
    store.mutate(pid, lambda p: p.update(repo={"mode": "clone"}))
    stubstory.planned(pid, feature(pid, feature_plan.ARCH_ID), "Feature F0")
    t = store.load(pid)["tickets"][0]
    assert t["title"] == "The project works as it is" and "Add nothing else" in t["description"].replace("\n", " ")
