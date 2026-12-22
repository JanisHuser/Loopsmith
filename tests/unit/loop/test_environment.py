import threading

import pytest

from app.loop import environment
from app.workspace import sandbox
from app.core import store
from app.loop import actions
from app.agents import base, devops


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


BOOK = "- hosts: localhost\n  connection: local\n  tasks: []\n"


@pytest.fixture
def checked(monkeypatch):
    monkeypatch.setattr(devops, "run_shell", lambda cmd, cwd, timeout: (0, "ok"))  # no ansible in unit tests


def test_configure_writes_the_playbooks_and_records_them(project, monkeypatch, checked):
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "always")
    seen = {}

    def agent(pid, role, system, task, tb, **kw):
        seen.update(role=role, task=task, tools=[s["function"]["name"] for s in tb.schemas], mode=tb.mode)
        for kind in devops.KINDS:
            tb.execute("write_playbook", {"kind": kind, "content": BOOK})
        return {"ok": True, "result": "installed graphviz"}

    monkeypatch.setattr(base, "run_agent", agent)
    assert environment.needed(store.load(project))
    env = environment.configure(project, threading.Event())
    books = ["ansible/base.yml", "ansible/dev.yml", "ansible/prod.yml"]
    assert (store.workspace(project) / "ansible" / "prod.yml").read_text() == BOOK
    assert (env["status"], env["playbooks"]) == ("ready", books)
    assert store.load(project)["environment"]["playbooks"] == books
    assert seen["role"] == "devops" and "Setup command: pip install flask" in seen["task"]
    assert "write_file" in seen["tools"] and "run_command" in seen["tools"]  # the dependency files only (DEP_FILES)
    assert "write_env_script" not in seen["tools"]
    assert not environment.needed(store.load(project))  # same plan: no second run
    p = store.load(project)
    p["plan"]["setup_command"] = "pip install flask numpy"
    store.save(p)
    assert environment.needed(store.load(project))  # the plan changed: look again


def test_missing_playbooks_mean_failed(project, monkeypatch, checked):
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "always")

    def agent(pid, role, system, task, tb, **kw):
        tb.execute("write_playbook", {"kind": "base", "content": BOOK})
        return {"ok": True, "result": "done"}

    monkeypatch.setattr(base, "run_agent", agent)
    env = environment.configure(project, threading.Event())
    assert env["status"] == "failed" and env["summary"].startswith("missing playbook(s): ansible/dev.yml")


def test_no_playbooks_mean_failed(project, monkeypatch):
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "always")
    monkeypatch.setattr(base, "run_agent", lambda *a, **k: {"ok": True, "result": "done"})
    env = environment.configure(project, threading.Event())
    assert env["status"] == "failed" and env["summary"].startswith("the DevOps agent wrote no playbooks")


def test_fingerprint_follows_the_playbooks(tmp_path):
    plan = {"stack": "py"}
    paths = devops.playbook_paths(tmp_path)
    paths["base"].parent.mkdir()
    paths["base"].write_text(BOOK)
    before = environment.fingerprint(plan, tmp_path)
    assert before != environment.fingerprint(plan)
    paths["base"].write_text(BOOK.replace("[]", "[{name: x, ansible.builtin.ping: {}}]"))
    assert environment.fingerprint(plan, tmp_path) != before


def test_old_setup_script_counts_until_there_are_playbooks(tmp_path):
    plan = {"stack": "py"}
    old = tmp_path / ".loopsmith" / "sandbox" / "setup.sh"
    old.parent.mkdir(parents=True)
    old.write_text("#!/bin/bash\napt-get install -y graphviz\n")
    first = environment.fingerprint(plan, tmp_path)
    assert first != environment.fingerprint(plan)
    old.write_text("#!/bin/bash\napt-get install -y jq\n")
    second = environment.fingerprint(plan, tmp_path)
    assert second != first  # the script still counts
    devops.playbook_paths(tmp_path)["base"].parent.mkdir()
    devops.playbook_paths(tmp_path)["base"].write_text(BOOK)
    third = environment.fingerprint(plan, tmp_path)
    old.write_text("#!/bin/bash\napt-get install -y curl\n")
    assert environment.fingerprint(plan, tmp_path) == third != second  # playbooks win once they exist
    assert environment.playbooks(tmp_path) == ["ansible/base.yml"]


def test_reconfigure_needs_the_agent_and_a_plan(project, monkeypatch):
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "off")
    with pytest.raises(RuntimeError, match="DevOps agent is off"):
        actions.reconfigure_environment(project)


def test_new_sandboxes_run_the_script_when_there_is_one():
    cmd = sandbox.env_script_command()
    assert cmd[:2] == ["bash", "-lc"] and "/workspace/.loopsmith/sandbox/setup.sh" in cmd[2]
    assert cmd[2].startswith("[ ! -f ")  # no script: nothing to do, success
