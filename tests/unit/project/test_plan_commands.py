import pytest

from app.project import plan_commands as pc

PLAN = {"setup_command": "pip install fastapi sqlite3", "test": {"command": "pytest -v"},
        "run": {"start": "python -m app.main", "ready": "curl -sf localhost:8000/health", "smoke": ""}}


@pytest.mark.parametrize("command, only", [
    ("cd /workspace && pip install fastapi uvicorn", True),
    ("python3 -m pip install -r requirements.txt", True),
    ("npm ci; apt-get -y install jq", True),
    ("pip install fastapi && python -m app.main", False),
    ("npm start", False), ("cd /workspace", False), ("", False),
])
def test_a_start_command_that_only_installs_is_recognised(command, only):
    assert pc.only_installs(command) is only
    assert bool(pc.problems({"run": {"start": command}})) is only


@pytest.mark.parametrize("given, error", [
    ({"setup": ""}, "cannot be removed"),
    ({"test": "true"}, "checks nothing"),
    ({"test": "pytest -v || true"}, "hides a failure"),
    ({"setup": "pip install nope; exit 0"}, "hides a failure"),
    ({"start": "pip install fastapi"}, "starts nothing"),
])
def test_a_correction_never_switches_a_gate_off(given, error):
    assert error in pc.refuse(pc.of(PLAN), given)


def test_allowed_corrections():
    old = pc.of(PLAN)
    assert pc.refuse(old, {"setup": "true"}) == ""  # a project may have nothing to install
    assert pc.refuse(old, {"start": "pkill old || true; python -m app.main"}) == ""


def test_changed_leaves_the_original_and_everything_else_alone():
    new = pc.changed(PLAN, {"setup": "pip install fastapi", "start": "uvicorn app.main:app"})
    assert pc.of(new) == {**pc.of(PLAN), "setup": "pip install fastapi", "start": "uvicorn app.main:app"}
    assert PLAN["setup_command"].endswith("sqlite3")
    assert pc.diff(pc.of(PLAN), pc.of(new)).startswith("setup: `pip install fastapi sqlite3` -> `pip install fastapi`")


@pytest.mark.parametrize("command, left", [
    ("pip install fastapi uvicorn sqlite3 pytest coverage", "pip install fastapi uvicorn pytest coverage"),
    ("cd /workspace && pip install -r requirements.txt sqlite3; pip install json",
     "cd /workspace && pip install -r requirements.txt"),
    ("pip install 'fastapi[all]==0.1' -t sqlite3", "pip install 'fastapi[all]==0.1' -t sqlite3"),
    ("pip install sqlite3 json", ""),
    ("pip install -r requirements.txt && npm ci", "pip install -r requirements.txt && npm ci"),
])
def test_a_module_of_python_itself_is_no_package_to_install(command, left):
    """RecipeManager2's plan: `pip install fastapi uvicorn sqlite3 pytest coverage`, which exits 1."""
    assert pc.cleaned(command) == left


def test_the_architects_plan_is_saved_without_them():
    from app.agents.architect import validate_plan
    plan = {"contract": "c", "tasks": [{"title": "t"}], "setup_command": "pip install fastapi uvicorn sqlite3"}
    validate_plan(plan)
    assert plan["setup_command"] == "pip install fastapi uvicorn"


def test_a_command_line_program_is_not_started():
    run = {"start": "python3 calc.py", "ready": "curl -sf localhost:8000/health", "smoke": "python3 calc.py add 7 2"}
    assert pc.of_a_program(run) == {"start": "", "ready": "", "smoke": "python3 calc.py add 7 2"}
    server = {"start": "uvicorn app:app", "ready": "curl -sf localhost:8000/", "smoke": "curl -sf localhost:8000/items"}
    assert pc.of_a_program(server) == server
    waits = {"start": "", "ready": "curl -sf http://localhost:8000/health", "smoke": "python3 calc.py add 7 2"}
    assert pc.of_a_program(waits) == {"start": "", "ready": "", "smoke": "python3 calc.py add 7 2"}


@pytest.mark.parametrize("given, saved", [
    ("pytest -q tests", "python3 -m pytest -q tests"),
    ("cd app && pytest", "cd app && python3 -m pytest"),
    ("python -m pytest -q", "python -m pytest -q"),
    ("npm test", "npm test"),
    ("", ""),
])
def test_pytest_runs_from_the_projects_folder(given, saved):
    from app.agents.architect import validate_plan
    assert pc.from_the_root(given) == saved
    plan = {"contract": "c", "test": {"command": given}}
    validate_plan(plan)
    assert plan["test"]["command"] == saved


def test_a_worker_gives_a_command_line_program_no_start():
    old = {"setup": "", "test": "python3 -m pytest", "start": "", "ready": "", "smoke": "python3 calc.py add 7 2"}
    assert "is run, not started" in pc.refuse(old, {"start": "python3 calc.py"})
    assert pc.refuse(old, {"start": "uvicorn app:app"}) == ""
    assert pc.refuse({**old, "start": "uvicorn app:app"}, {"smoke": "curl -sf localhost:8000/"}) == ""


@pytest.mark.parametrize("given, left", [
    ("python3 -m venv venv && source venv/bin/activate && pip install -e .",
     "python3 -m venv venv && source venv/bin/activate"),
    ("pip install -e . && pip install pytest", "pip install pytest"),
    ("pip install .", ""),
    ("pip install -r requirements.txt", "pip install -r requirements.txt"),
    ("python3 -m pip install -e . ; npm ci", "npm ci"),
])
def test_the_install_of_the_project_itself_can_be_taken_out(given, left):
    assert pc.without_itself(given) == left
