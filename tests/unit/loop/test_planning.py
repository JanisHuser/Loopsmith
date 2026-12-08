import threading

import pytest

from app.agents import architect
from app.core import store
from app.loop import planning
from app.project import sprint_plan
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
    monkeypatch.setenv("BUILD_MODE", "sprints")
    calls = []
    plans = iter([_plan(["src/calc/core.py"], "Restructure calc into src/"),
                  _plan(["calc/core.py", "calc/history.py"], "Add calc/history.py")])

    def write_plan(pid, user, in_sprints, existing=False):
        calls.append((user, in_sprints, existing))
        return next(plans)

    monkeypatch.setattr(architect, "write_plan", write_plan)
    planning.make_plan(cloned, threading.Event())
    assert [c[1:] for c in calls] == [(True, True), (True, True)]
    assert "ARCHITECTURE RULES" in calls[1][0] and "[architecture/layout]" in calls[1][0]
    plan = store.load(cloned)["plan"]
    assert plan["tasks"][-1]["title"] == "Add calc/history.py"
    assert plan["sprints"][0]["goal"] == sprint_plan.EXISTING_GOAL
    assert plan["tasks"][0]["title"] == sprint_plan.EXISTING_TASK
