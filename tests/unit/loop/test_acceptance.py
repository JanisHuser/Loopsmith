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


@pytest.fixture
def flawed(pid, monkeypatch):
    """A FastAPI project whose REQ-1 check starts the app itself (the recipe manager's REQ-4) and whose REQ-2 check
    is sound."""
    def change(p):
        p["plan"] = {"test": {"command": "python -m pytest -v"}, "run": {"start": "uvicorn src.app.main:app"},
                     "contract": ""}
        p["requirements"] = [
            {"id": "REQ-1", "title": "a", "verification": "automated", "acceptance_criteria": ["adds"],
             "fail_streak": 3, "passed_review": True,
             "check": {"command": "python -m pytest -q .loopsmith/acceptance/test_req_1.py"}},
            {"id": "REQ-2", "title": "b", "verification": "automated", "acceptance_criteria": ["lists"],
             "check": {"command": "python -m pytest -q .loopsmith/acceptance/test_req_2.py"}}]
    store.mutate(pid, change)
    acc = store.workspace(pid) / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True, exist_ok=True)
    (acc / "test_req_1.py").write_text("import subprocess\nsubprocess.Popen(['python3', 'src/app/main.py'])\n"
                                       "def test_REQ_1_1_adds():\n    import requests\n"
                                       "    assert requests.get('http://localhost:8000/x').ok\n")
    (acc / "test_req_2.py").write_text("def test_REQ_2_1_lists():\n    assert False\n")
    events = []
    monkeypatch.setattr(store, "emit", lambda pid, kind, text, **k: events.append((kind, text)))
    monkeypatch.setattr(acceptance, "run_setup", lambda pid: None)
    monkeypatch.setattr(acceptance.clones, "sync_checks", lambda pid: None)
    monkeypatch.setattr(acceptance.clones, "publish_checks", lambda pid, msg: None)
    monkeypatch.setattr(acceptance.runner, "phase", lambda *a, **k: None)
    monkeypatch.setattr(acceptance.runner, "step", lambda *a, **k: None)
    return events


def test_a_check_that_cannot_pass_is_written_again_before_it_is_run(pid, flawed, monkeypatch):
    asked = []

    def write_check(pid, ev, req, extra=""):
        asked.append((req["id"], extra))
        (store.workspace(pid) / ".loopsmith/acceptance/test_req_1_again.py").write_text(
            "from src.app.main import app\n\n\ndef test_REQ_1_1_adds():\n    assert app\n")
        return {"command": "python -m pytest -q -rA .loopsmith/acceptance/test_req_1_again.py"}
    monkeypatch.setattr(acceptance, "write_check", write_check)
    acceptance.ensure_checks(pid, threading.Event())
    assert [rid for rid, _ in asked] == ["REQ-1"]  # the sound one stays
    assert "CANNOT PASS" in asked[0][1] and "it starts the app itself" in asked[0][1]
    r = store.load(pid)["requirements"][0]
    assert r["check"]["command"].endswith("test_req_1_again.py") and r["fail_streak"] == 0 and not r["passed_review"]
    assert any(kind == "dispute" and "cannot pass whatever the code does" in text for kind, text in flawed)
    assert any("check written again" in text for _, text in flawed)


def test_a_check_the_verifier_cannot_get_right_is_put_aside(pid, flawed, monkeypatch):
    """A check that cannot pass is never left in place: every QA round on it fails and no ticket can fix that."""
    asked = []
    monkeypatch.setattr(acceptance, "write_check", lambda pid, ev, req, extra="": asked.append(req["id"]))
    for _ in range(3):
        acceptance.ensure_checks(pid, threading.Event())
    assert asked == ["REQ-1"] * acceptance.FLAW_TRIES  # in a row, then never again
    r = store.load(pid)["requirements"][0]
    assert r["check"]["command"] == "" and "test_req_1.py` could not pass" in r["check"]["description"]
    assert "it starts the app itself" in r["check"]["description"] and r["fail_streak"] == 0
    assert sum("still cannot pass after the verifier's run" in text for _, text in flawed) == 2
    assert any("put aside, the requirement is judged by review" in text for _, text in flawed)
    assert store.load(pid)["requirements"][1]["check"]["command"].endswith("test_req_2.py")


def test_a_check_corrected_in_its_file_counts_as_written_again(pid, flawed, monkeypatch):
    """The Verifier may keep the command and correct the file: what decides is whether the check can pass now."""
    acc = store.workspace(pid) / ".loopsmith" / "acceptance"

    def write_check(pid, ev, req, extra=""):
        (acc / "test_req_1.py").write_text("def test_REQ_1_1_adds():\n    assert False\n")
        return None  # nothing registered: the command is the same
    monkeypatch.setattr(acceptance, "write_check", write_check)
    acceptance.ensure_checks(pid, threading.Event())
    r = store.load(pid)["requirements"][0]
    assert r["check"]["command"].endswith("test_req_1.py") and r["fail_streak"] == 0 and not r["passed_review"]
    assert any("check written again" in text for _, text in flawed)
    assert not any("put aside" in text for _, text in flawed)


def test_a_new_check_that_cannot_pass_is_not_taken(pid, flawed, monkeypatch):
    acceptance.set_req(pid, "REQ-2", check=None)
    acc = store.workspace(pid) / ".loopsmith" / "acceptance"
    (acc / "req_2.test.mjs").write_text("import { execSync } from 'node:child_process'\n"
                                        "execSync('python3 src/app/main.py')\n"
                                        "test('REQ-2.1 lists', async () => { await fetch('http://localhost:8000') })\n")

    def write_check(pid, ev, req, extra=""):
        return ({"command": "node --test .loopsmith/acceptance/req_2.test.mjs"} if req["id"] == "REQ-2"
                else {"command": "python -m pytest -q .loopsmith/acceptance/test_req_2.py"})
    monkeypatch.setattr(acceptance, "write_check", write_check)
    acceptance.ensure_checks(pid, threading.Event(), only={"REQ-2"})
    r = store.load(pid)["requirements"][1]
    assert r["check"] == {"command": "", "description": "no automated check"}
    assert any("REQ-2: the new check cannot pass" in text and "it starts the app itself" in text for _, text in flawed)


def test_requirements_outside_the_scope_keep_their_checks(pid, flawed, monkeypatch):
    asked = []
    monkeypatch.setattr(acceptance, "write_check", lambda pid, ev, req, extra="": asked.append(req["id"]))
    acceptance.ensure_checks(pid, threading.Event(), only={"REQ-2"})
    assert asked == []


def test_two_lanes_do_not_write_the_same_check_again_at_once(pid, flawed, monkeypatch):
    """Features run side by side and each verifies the requirements of the features before it."""
    import time
    acc = store.workspace(pid) / ".loopsmith" / "acceptance"
    asked = []

    def write_check(pid, ev, req, extra=""):
        asked.append(req["id"])
        time.sleep(0.2)  # the Verifier's run
        (acc / "test_req_1.py").write_text("def test_REQ_1_1_adds():\n    assert False\n")
    monkeypatch.setattr(acceptance, "write_check", write_check)
    lanes = [threading.Thread(target=acceptance.ensure_checks, args=(pid, threading.Event())) for _ in range(3)]
    for t in lanes:
        t.start()
    for t in lanes:
        t.join(10)
    assert asked == ["REQ-1"] and sum("check written again" in text for _, text in flawed) == 1


def test_a_check_is_not_held_to_criteria_a_later_feature_delivers(pid, flawed, monkeypatch):
    acc = store.workspace(pid) / ".loopsmith" / "acceptance"
    (acc / "test_req_2.py").write_text("def test_REQ_2_1_lists():\n    assert False\n")

    def change(p):
        p["requirements"][1]["acceptance_criteria"] = ["lists", "exports"]  # REQ-2.2 has no test
    store.mutate(pid, change)
    p = store.load(pid)
    p["plan"]["features"] = [{"id": "F1", "status": "active", "requirements": ["REQ-2"]},
                             {"id": "F2", "status": "todo", "requirements": [], "criteria": ["REQ-2.2"]}]
    req = p["requirements"][1]
    main = store.workspace(pid)
    monkeypatch.setattr(store, "workspace", lambda pid: main)  # a lane's clone has the same locked checks
    assert "REQ-2.2" in acceptance.flaws(pid, p, req)[0]  # the whole project: every criterion needs its test
    with store.in_feature(pid, "F1"):
        assert acceptance.flaws(pid, p, req) == []  # F2 delivers REQ-2.2: missing only once F2 runs
    with store.in_feature(pid, "F2"):
        assert "REQ-2.2" in acceptance.flaws(pid, p, req)[0]
