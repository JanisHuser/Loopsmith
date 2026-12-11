"""The prod check before QA: a fresh prod sandbox must start the app; DevOps fixes the playbooks when it does not."""
import threading

import pytest

from app.agents import devops
from app.core import store
from app.loop import prod_check
from app.workspace import playbooks, sandbox

RUN = {"start": "python -m uvicorn app.main:app --port 8001", "ready": "curl -sf http://localhost:8001/health",
       "smoke": "curl -sf http://localhost:8001/api"}
OK = {"skipped": False, "passed": True, "stage": "ok", "detail": "started", "log": ""}
NO_UVICORN = {"skipped": False, "passed": False, "stage": "start", "detail": "the app exited during start-up (exit 1)",
              "log": "/usr/local/bin/python: No module named uvicorn"}


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("api", "an api")
    p["plan"] = {"stack": "py", "setup_command": "pip install fastapi uvicorn", "test": {"command": "pytest"},
                 "run": dict(RUN), "contract": "c"}
    store.save(p)
    for k in playbooks.KINDS:
        path = playbooks.playbook_paths(store.workspace(p["id"]))[k]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"- hosts: localhost\n  connection: local\n# {k}\n")
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "auto")
    return p["id"]


@pytest.fixture
def fake(project, monkeypatch):
    """The prod and dev starts are scripted; resets and the playbook-error probe are recorded."""
    state = {"prod": [], "dev": [], "resets": [], "fixes": [], "note": ""}

    def run_app(ws, run, ready_timeout, smoke_timeout, setup=""):
        prof = sandbox._profile.get()
        state.setdefault("runs", []).append((prof, run, setup))
        queue = state[prof]
        return dict(queue.pop(0) if len(queue) > 1 else queue[0])

    def run_shell(cmd, cwd, timeout):
        return (0, state["note"]) if state["note"] else (1, "")

    monkeypatch.setattr(prod_check.phases, "run_app", run_app)
    monkeypatch.setattr(prod_check, "run_shell", run_shell)
    monkeypatch.setattr(sandbox, "reset", lambda pid, sid="", images=False, profiles=(): state["resets"].append(
        (sid, profiles)))
    return state


def test_a_fresh_prod_sandbox_that_starts_the_app_passes(project, fake):
    fake["prod"] = [OK]
    rec = prod_check.check(project, threading.Event())
    assert rec["status"] == "ok" and fake["resets"] == [("", ("prod",))] * 2  # made fresh, removed after
    prof, run, setup = fake["runs"][0]
    assert prof == "prod" and setup == ""  # no setup command: the playbooks alone
    assert run == {"start": RUN["start"], "ready": RUN["ready"]}  # no smoke: what it answers is QA's
    assert prod_check.last(store.load(project))["status"] == "ok"
    assert prod_check.check(project, threading.Event()) == rec and len(fake["runs"]) == 1  # unchanged: not again


def test_the_app_failing_in_dev_too_is_a_code_problem_not_devops(project, fake, monkeypatch):
    fake["prod"], fake["dev"] = [NO_UVICORN], [NO_UVICORN]
    monkeypatch.setattr(devops, "fix_prod", lambda *a, **k: pytest.fail("DevOps must not touch the playbooks"))
    rec = prod_check.check(project, threading.Event())
    assert rec["status"] == "code" and prod_check.gate_note(rec) == ""
    assert fake["runs"][1] == ("dev", {"start": RUN["start"], "ready": RUN["ready"]}, "pip install fastapi uvicorn")


def test_devops_fixes_the_prod_playbooks_when_only_prod_fails(project, fake, monkeypatch):
    fake["prod"], fake["dev"] = [NO_UVICORN, OK], [OK]
    calls = []

    def fix_prod(pid, failure, check_prod, should_stop, meter):
        calls.append(failure)
        return {"ok": True, "result": "added uvicorn to prod.yml"}, ["prod"]
    monkeypatch.setattr(devops, "fix_prod", fix_prod)
    rec = prod_check.check(project, threading.Event())
    assert rec["status"] == "fixed" and rec["written"] == ["prod"] and "uvicorn" in rec["summary"]
    assert "No module named uvicorn" in calls[0]
    assert len(fake["resets"]) == 4  # every probe starts from a fresh prod sandbox and removes it after


def test_devops_gives_up_after_the_configured_fixes_and_qa_runs_anyway(project, fake, monkeypatch):
    fake["prod"], fake["dev"] = [NO_UVICORN], [OK]
    monkeypatch.setenv("PROD_CHECK_FIXES", "2")
    calls = []
    monkeypatch.setattr(devops, "fix_prod", lambda *a, **k: (calls.append(1), ({"ok": True, "result": ""}, []))[1])
    rec = prod_check.check(project, threading.Event())
    assert rec["status"] == "failed" and len(calls) == 2
    assert "DevOps could not fix" in prod_check.gate_note(rec)


def test_failed_playbooks_fail_the_check_even_when_the_app_starts(project, fake, monkeypatch):
    fake["prod"], fake["dev"], fake["note"] = [OK], [OK], "the playbooks (base+prod) failed (exit 2): apt error"
    monkeypatch.setenv("PROD_CHECK_FIXES", "0")
    rec = prod_check.check(project, threading.Event())
    assert rec["status"] == "failed" and "playbooks failed" in rec["detail"] and "apt error" in rec["detail"]


def test_the_check_needs_sandboxes_prod_yml_and_a_start_command(project, monkeypatch):
    p = store.load(project)
    assert prod_check.applies(p)
    monkeypatch.setattr(sandbox, "enabled", lambda: False)
    assert not prod_check.applies(p) and prod_check.check(project, threading.Event()) == {}
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    playbooks.playbook_paths(store.workspace(project))["prod"].unlink()
    assert not prod_check.applies(p)
