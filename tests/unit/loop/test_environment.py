import threading

import pytest

from app.loop import environment
from app.workspace import sandbox
from app.core import store
from app.loop import actions
from app.agents import devops


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("calc", "a calculator")
    p["plan"] = {"stack": "python", "setup_command": "pip install flask", "test": {"command": "pytest"},
                 "run": {"start": "flask run"}, "contract": "c", "tasks": []}
    store.save(p)
    return p["id"]


def test_mode(monkeypatch):
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "off")
    assert not environment.mode_on()
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "always")
    assert environment.mode_on()
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "auto")
    monkeypatch.setattr(sandbox, "enabled", lambda: False)
    assert not environment.mode_on()  # never installs into Loopsmith's own container by default


def test_fingerprint_follows_the_plan():
    a = {"stack": "py", "setup_command": "pip install x", "test": {"command": "pytest"}, "run": {"start": "s"}}
    assert environment.fingerprint(a) == environment.fingerprint(dict(a))
    assert environment.fingerprint(a) != environment.fingerprint({**a, "setup_command": "pip install y"})


def test_configure_writes_the_script_and_records_it(project, monkeypatch):
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "always")
    seen = {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(role=role, task=task, tools=[s["function"]["name"] for s in tb.schemas], mode=tb.mode)
        tb.execute("write_env_script", {"content": "apt-get update && apt-get install -y graphviz"})
        return {"ok": True, "result": "installed graphviz"}

    monkeypatch.setattr(devops, "run_agent", agent)
    assert environment.needed(store.load(project))
    env = environment.configure(project, threading.Event())
    script = (store.lsdir(project) / "sandbox" / "setup.sh").read_text()
    assert script.startswith("#!/bin/bash\nset -e\napt-get update")  # a shebang is added when missing
    assert (env["status"], env["script"]) == ("ready", ".loopsmith/sandbox/setup.sh")
    assert seen["role"] == "devops" and "Setup command: pip install flask" in seen["task"]
    assert "write_file" not in seen["tools"] and "run_command" in seen["tools"]  # no project code
    assert not environment.needed(store.load(project))  # same plan: no second run
    p = store.load(project)
    p["plan"]["setup_command"] = "pip install flask numpy"
    store.save(p)
    assert environment.needed(store.load(project))  # the plan changed: look again


def test_no_script_means_failed(project, monkeypatch):
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "always")
    monkeypatch.setattr(devops, "run_agent", lambda *a, **k: {"ok": True, "result": "done"})
    env = environment.configure(project, threading.Event())
    assert env["status"] == "failed" and env["summary"].startswith("the DevOps agent wrote no environment script")


def test_reconfigure_needs_the_agent_and_a_plan(project, monkeypatch):
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "off")
    with pytest.raises(RuntimeError, match="DevOps agent is off"):
        actions.reconfigure_environment(project)


def test_new_sandboxes_run_the_script_when_there_is_one():
    cmd = sandbox.env_script_command()
    assert cmd[:2] == ["bash", "-lc"] and "/workspace/.loopsmith/sandbox/setup.sh" in cmd[2]
    assert cmd[2].startswith("[ ! -f ")  # no script: nothing to do, success
