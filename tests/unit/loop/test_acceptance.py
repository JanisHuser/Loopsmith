import threading

import pytest

from app.agents.verifier import Verifier
from app.core import store
from app.loop import acceptance


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    p = store.create_project("calc", "test")
    p["requirements"] = [{"id": "REQ-1", "title": "r", "check": {"command": "bash old.sh"}, "fail_streak": 3},
                         {"id": "REQ-2", "title": "no check"}]
    store.save(p)
    return p["id"]


def settle(pid, rid="REQ-1"):
    return acceptance.settle_dispute(pid, threading.Event(), rid, "set -e aborts")


def test_an_upheld_check_stays_and_the_worker_reads_why(pid, monkeypatch):
    monkeypatch.setattr(Verifier, "review_dispute", lambda self, reason: (None, "criterion 2 asks for exit code 2"))
    out = settle(pid)
    assert out.startswith("UPHELD") and "exit code 2" in out
    assert store.load(pid)["requirements"][0]["check"] == {"command": "bash old.sh"}


def test_a_revised_check_counts_at_once(pid, monkeypatch):
    monkeypatch.setattr(Verifier, "review_dispute", lambda self, reason: ({"command": "bash new.sh"}, "dropped set -e"))
    assert settle(pid).startswith("REVISED: run the new check of REQ-1: `bash new.sh`")
    r = store.load(pid)["requirements"][0]
    assert r["check"] == {"command": "bash new.sh"} and r["fail_streak"] == 0


def test_only_a_locked_check_can_be_disputed(pid):
    assert settle(pid, "REQ-2").startswith("error:") and settle(pid, "REQ-9").startswith("error:")


def test_a_check_that_runs_no_acceptance_test_is_written_again(pid, monkeypatch):
    """The live REQ-1 kept its echo as the locked check: at the next feature start it is written again."""
    def change(p):
        p["requirements"] = [
            {"id": "REQ-1", "title": "a", "verification": "automated", "check": {"command": 'echo "would validate"'}},
            {"id": "REQ-2", "title": "b", "verification": "automated",
             "check": {"command": "cd /workspace && node --test .loopsmith/acceptance/req_2.test.mjs"}},
            {"id": "REQ-3", "title": "c", "verification": "automated", "check": {"command": "", "description": "none"}},
            {"id": "REQ-4", "title": "d", "verification": "automated"}]
    store.mutate(pid, change)
    written = []
    monkeypatch.setattr(acceptance, "write_check", lambda pid, ev, req, extra="": written.append(req["id"]) or {
        "command": f"bash .loopsmith/acceptance/{req['id']}.sh"})
    for name in ("run_setup",):
        monkeypatch.setattr(acceptance, name, lambda pid: None)
    monkeypatch.setattr(acceptance.clones, "sync_checks", lambda pid: None)
    monkeypatch.setattr(acceptance.clones, "publish_checks", lambda pid, msg: None)
    monkeypatch.setattr(acceptance.runner, "phase", lambda *a, **k: None)
    monkeypatch.setattr(acceptance.runner, "step", lambda *a, **k: None)
    acceptance.ensure_checks(pid, threading.Event())
    assert written == ["REQ-1", "REQ-4"]  # not a real one, not one left empty on purpose
    assert store.load(pid)["requirements"][0]["check"]["command"] == "bash .loopsmith/acceptance/REQ-1.sh"
