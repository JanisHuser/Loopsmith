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


REQ = {"description": "`python calc.py add A B` prints the sum.",
       "acceptance_criteria": ["`python3 ./calc.py add 7 2` → prints 9", "`python -m calc` → exit code 2"]}


def test_a_file_the_requirements_run_is_put_into_the_layout_of_a_new_project():
    p = {"id": "x", "requirements": [REQ]}
    assert planning.named_files(p) == ["calc.py"]
    plan = _plan(["src/pkg/core.py", "tests/"])
    assert planning.decided(p, plan) == "the requirements run calc.py: now in the layout"
    assert plan["structure"]["layout"] == ["src/pkg/core.py", "tests/", "calc.py"]
    assert planning.decided(p, plan) == "" and plan["structure"]["layout"].count("calc.py") == 1


def test_a_plan_that_installs_itself_without_a_packaging_file_is_saved_without_that():
    p = {"id": "x", "requirements": [REQ]}
    plan = {**_plan(["calc.py", "tests/"]), "setup_command": "python3 -m venv venv && pip install -e ."}
    assert "the setup is now `python3 -m venv venv`" in planning.decided(p, plan)
    assert plan["setup_command"] == "python3 -m venv venv"
    packaged = {**_plan(["calc.py", "pyproject.toml"]), "setup_command": "pip install -e ."}
    assert planning.decided(p, packaged) == "" and packaged["setup_command"] == "pip install -e ."


def test_a_preset_the_planner_picked_gives_way_to_a_file_the_requirements_name():
    """What an 8B planned for a calculator in one file: the preset of a package, and nothing in its `src/`."""
    p = {"id": "x", "requirements": [REQ]}
    plan = _plan(["README.md", "pyproject.toml", "src/", "tests/"])
    plan["structure"]["preset"] = "python-package"
    said = planning.decided(p, plan)
    assert "python-package requires src/, tests/" in said and "put calc.py elsewhere" in said
    assert plan["structure"]["preset"] == "custom" and "calc.py" in plan["structure"]["layout"]
    assert not planning.plan_violations(p, plan)
    filled = _plan(["README.md", "pyproject.toml", "src/calc/cli.py", "tests/test_cli.py"])
    filled["structure"]["preset"] = "python-package"
    planning.decided(p, filled)
    assert filled["structure"]["preset"] == "python-package"  # a package beside the file: the preset is kept


def test_a_preset_the_user_picked_stays(monkeypatch):
    p = {"id": "x", "requirements": [REQ], "guidance": {"STRUCTURE_PRESET": "python-package"}}
    plan = _plan(["README.md", "pyproject.toml", "src/", "tests/"])
    plan["structure"]["preset"] = "python-package"
    assert planning.decided(p, plan) == "the requirements run calc.py: now in the layout"
    assert plan["structure"]["preset"] == "python-package"
