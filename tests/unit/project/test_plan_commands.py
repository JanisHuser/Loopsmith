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
