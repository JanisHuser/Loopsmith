import threading

import pytest

from app.agents import architect
from app.core import store
from app.loop import planning
from app.project import feature_plan
from tests.unit import gitrepo


@pytest.fixture
def cloned(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    src = tmp_path / "src"
    src.mkdir()
    gitrepo.init(src)
    gitrepo.commit(src, {"calc/core.py": "def add(a, b):\n    return a + b\n", "tests/test_core.py": ""}, "init")
    p = store.create_project("calc", "", {"mode": "clone", "url": str(src)})
    p["requirements"] = [{"id": "REQ-1", "title": "History", "description": "", "acceptance_criteria": ["x"]}]
    store.save(p)
    return p["id"]


def _plan(layout, title):
    d = {"stack": "python", "contract": "c", "structure": {"preset": "custom", "layout": layout},
         "tasks": [{"title": title, "requirements": ["REQ-1"], "feature": "F1"}],
         "features": [{"id": "F1", "goal": "History", "requirements": ["REQ-1"]}]}
    architect.validate_plan(d)
    return d


def test_the_planner_is_asked_again_until_it_keeps_the_architecture(cloned, monkeypatch):
    monkeypatch.setenv("BUILD_MODE", "features")
    calls = []
    plans = iter([_plan(["src/calc/core.py"], "Restructure calc into src/"),
                  _plan(["calc/core.py", "calc/history.py"], "Add calc/history.py")])

    def write_plan(self, user, in_features, existing=False):
        calls.append((user, in_features, existing))
        return next(plans)

    monkeypatch.setattr(architect.Architect, "write_plan", write_plan)
    planning.make_plan(cloned, threading.Event())
    assert [c[1:] for c in calls] == [(True, True), (True, True)]
    assert "ARCHITECTURE RULES" in calls[1][0] and "[architecture/layout]" in calls[1][0]
    plan = store.load(cloned)["plan"]
    assert plan["tasks"][-1]["title"] == "Add calc/history.py"
    assert plan["features"][0]["goal"] == feature_plan.EXISTING_GOAL
    assert plan["tasks"][0]["title"] == feature_plan.EXISTING_TASK


def test_a_plan_whose_start_only_installs_is_sent_back(cloned):
    plan = {**_plan([], "x"), "run": {"start": "pip install fastapi"}}
    found = planning.plan_violations(store.load(cloned), plan)
    assert [x["category"] for x in found] == ["plan"] and "never starts the app" in found[0]["message"]


def test_a_story_of_requirement_files_is_a_feature_of_its_own_whatever_the_planner_grouped(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    monkeypatch.setenv("BUILD_MODE", "features")
    pid = store.create_project("calc", "a calculator")["id"]
    ws = store.main_workspace(pid)
    for story, name in (("add-in-the-shell", "add-two-numbers"), ("subtract-in-the-shell", "subtract-two-numbers")):
        (ws / "docs/requirements" / story).mkdir(parents=True)
        title = name.replace("-", " ").capitalize()
        (ws / "docs/requirements" / story / "story.md").write_text(
            f"---\ntitle: {story.replace('-', ' ').capitalize()}\n---\nA shell user wants to calculate.\n")
        (ws / "docs/requirements" / story / f"{name}.md").write_text(
            f"---\ntitle: {title}\nstatus: agreed\n---\nThe calculator prints the result.\n\n## Examples\n- 2 3 → 5\n")
    (ws / "docs/architecture").mkdir()
    (ws / "docs/architecture/calculator.md").write_text(
        "---\ntitle: Calculator\nstatus: agreed\n---\nCalculates on the command line.\n\n## Stack\nPython\n")
    store.mutate(pid, lambda p: planning.filed.sync(p, ws, now=1.0))
    seen = []

    def write_plan(self, user, in_features, existing=False):
        seen.append(user)
        d = {"stack": "python", "contract": "c", "structure": {"preset": "custom", "layout": ["calc.py"]},
             "tasks": [{"title": "Everything", "requirements": ["REQ-1", "REQ-2"], "feature": "F1"}],
             "features": [{"id": "F1", "goal": "Everything at once", "requirements": ["REQ-1", "REQ-2"]}]}
        architect.validate_plan(d)
        return d

    monkeypatch.setattr(architect.Architect, "write_plan", write_plan)
    planning.make_plan(pid, threading.Event())
    assert "THE SYSTEMS, AGREED BY THE USER" in seen[0] and "--- docs/architecture/calculator.md" in seen[0]
    p = store.load(pid)
    assert [(f["id"], f.get("folder"), f["requirements"]) for f in p["plan"]["features"]] == [
        ("F0", None, []), ("F1", "add-in-the-shell", ["REQ-1"]), ("F2", "subtract-in-the-shell", ["REQ-2"])]
    assert p["plan_reqs"] == ["REQ-1", "REQ-2"]
    assert all(t["feature"] in ("F0", "F1", "F2") for t in p["plan"]["tasks"])
