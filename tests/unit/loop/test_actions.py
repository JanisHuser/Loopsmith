"""User decisions: what the exploiter attacks is kept in the repository too."""
import subprocess

import pytest

from app.core import store
from app.loop import actions, runner
from app.project import honeypot_setup

ADMIN = {"name": "admin", "setup": "", "start": "serve-admin", "ready": "", "contract": ""}


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(runner, "is_running", lambda pid: False)
    return store.create_project("target", "")["id"]


def subjects(pid):
    out = subprocess.run(["git", "log", "--pretty=%s"], cwd=store.workspace(pid), capture_output=True, text=True)
    return out.stdout.splitlines()


def test_the_honeypot_is_committed_when_it_changes_and_removed_for_the_own_app(pid):
    actions.set_attack_plan(pid, ["access"], ADMIN)
    assert honeypot_setup.read(store.workspace(pid)) == ADMIN and subjects(pid)[0] == "honeypot: admin"
    actions.set_attack_plan(pid, ["access", "leaks"], ADMIN)  # only the methods changed: nothing to commit
    assert subjects(pid)[0] == "honeypot: admin" and subjects(pid).count("honeypot: admin") == 1
    actions.set_attack_plan(pid, ["access"], {})
    assert not honeypot_setup.folder(store.workspace(pid)).exists()
    assert subjects(pid)[0].startswith("honeypot: removed")


def test_nothing_is_written_while_the_loop_runs(pid, monkeypatch):
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    with pytest.raises(RuntimeError):
        actions.set_attack_plan(pid, ["access"], ADMIN)
    assert not honeypot_setup.folder(store.workspace(pid)).exists()
