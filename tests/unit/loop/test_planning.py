import threading

import pytest

from app.agents import architect
from app.core import store
from app.loop import planning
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


def _plan(layout):
    d = {"stack": "python", "contract": "c", "structure": {"preset": "custom", "layout": layout}}
    architect.validate_plan(d)
    return d


def test_the_planner_is_asked_again_until_it_keeps_the_architecture(cloned, monkeypatch):
    calls = []
    plans = iter([_plan(["src/calc/core.py"]), _plan(["calc/core.py", "calc/history.py"])])

    def write_plan(self, user):
        calls.append(user)
        return next(plans)

    monkeypatch.setattr(architect.Architect, "write_plan", write_plan)
    planning.make_plan(cloned, threading.Event())
    assert len(calls) == 2 and "[architecture/layout]" in calls[1] and "BROKE THESE RULES" in calls[1]
    plan = store.load(cloned)["plan"]
    assert plan["structure"]["layout"][-1] == "calc/history.py"
    assert [f["id"] for f in plan["features"]] == ["F0"]


def test_a_plan_whose_start_only_installs_is_sent_back(cloned):
    plan = {**_plan([]), "run": {"start": "pip install fastapi"}}
    found = planning.plan_violations(store.load(cloned), plan)
    assert [x["category"] for x in found] == ["plan"] and "never starts the app" in found[0]["message"]


def test_every_agreed_story_is_a_feature_of_its_own_after_the_skeleton(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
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

    def write_plan(self, user):
        seen.append(user)
        return _plan(["calc.py"])

    monkeypatch.setattr(architect.Architect, "write_plan", write_plan)
    planning.make_plan(pid, threading.Event())
    assert "THE SYSTEMS, AGREED BY THE USER" in seen[0] and "--- docs/architecture/calculator.md" in seen[0]
    p = store.load(pid)
    assert [(f["id"], f.get("folder"), f["requirements"]) for f in p["plan"]["features"]] == [
        ("F0", None, []), ("F1", "add-in-the-shell", ["REQ-1"]), ("F2", "subtract-in-the-shell", ["REQ-2"])]


def test_a_file_the_requirements_run_is_in_the_layout_of_a_new_project():
    req = {"description": "`python calc.py add A B` prints the sum.",
           "acceptance_criteria": ["`python3 ./calc.py add 7 2` → prints 9", "`python -m calc` → exit code 2"]}
    p = {"id": "x", "requirements": [req]}
    assert planning.named_files(p) == ["calc.py"]
    plan = {"structure": {"preset": "custom", "layout": ["src/pkg/core.py", "tests/"]}, "run": {}}
    assert [v["file"] for v in planning.plan_violations(p, plan) if v["category"] == "plan"] == ["calc.py"]
    plan["structure"]["layout"].append("calc.py")
    assert not [v for v in planning.plan_violations(p, plan) if v["category"] == "plan"]
    plan["structure"]["layout"].remove("calc.py")
    assert not [v for v in planning.plan_violations(p, plan, ["src/", "tests/"]) if v["category"] == "plan"]
