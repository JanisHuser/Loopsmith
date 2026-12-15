"""Exploiter only: an existing repository is attacked; nothing is built."""
import threading

import pytest

from app.agents.exploiter import Surveyor, validate_survey
from app.core import store
from app.loop import actions, audit, pipeline
from app.project import attack_plan, exploits

PLAN = {"stack": "py", "contract": "owners only", "setup_command": "true",
        "run": {"start": "serve", "ready": "", "smoke": ""}}


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path)
    p = store.create_project("api", "notes")
    p["repo"]["mode"] = "clone"
    p["exploiter"] = "only"
    store.save(p)
    return p["id"]


@pytest.fixture
def steps(monkeypatch):
    done = []
    monkeypatch.setattr(audit.analysis, "ensure", lambda *a: done.append("analysis"))
    monkeypatch.setattr(Surveyor, "survey", lambda self: done.append("plan") or dict(PLAN))
    monkeypatch.setattr(audit.environment, "configure", lambda *a: done.append("environment"))
    monkeypatch.setattr(audit.plan_repair, "heal", lambda *a: done.append("heal"))
    monkeypatch.setattr(audit.plan_repair, "repair", lambda *a: done.append("commands"))

    def check(pid, stop_ev, audit):
        done.append("attack")
        store.mutate(pid, lambda p: exploits.record(p, "main", "clean", "c", "held"))
    monkeypatch.setattr(audit.attack, "check", check)
    return done


def test_the_run_button_attacks_and_builds_nothing(pid, steps, monkeypatch):
    (store.workspace(pid) / "api.py").write_text("print(1)\n")
    store.git_commit(pid, "the cloned code")
    launched = []
    monkeypatch.setattr(audit.runner, "launch", lambda pid, target: launched.append(target))
    with pytest.raises(RuntimeError, match="sandboxes"):
        pipeline.start_build(pid)
    monkeypatch.setattr(audit.sandbox, "enabled", lambda: True)
    pipeline.start_build(pid)
    assert launched == [audit.run]
    audit.run(pid, threading.Event())
    assert steps == ["analysis", "plan", "environment", "heal", "commands", "attack"]
    p = store.load(pid)
    assert p["status"] == "done" and "attack on main: clean" in (store.lsdir(pid) / "REPORT.md").read_text()
    audit.run(pid, threading.Event())
    assert steps.count("plan") == 1


@pytest.mark.parametrize("status, said", [("unavailable", "was not attacked:"), ("incomplete", "to the end")])
def test_an_attack_that_did_not_happen_is_never_done(status, said):
    p = {}
    exploits.record(p, "main", status, detail="no start")
    assert audit.outcome(p)[0] == "needs_attention" and said in audit.outcome(p)[1]


def test_what_works_needs_attention_whatever_its_severity():
    p = {}
    exploits.add(p, {"title": "leak", "severity": "low", "script": "x"}, "", "medium")
    assert audit.outcome(p) == ("needs_attention", "1 exploit(s) work against the app: X-1 (low): leak")


def test_switching_to_building_drops_the_small_plan_and_keeps_the_exploits(pid, steps):
    audit.run(pid, threading.Event())
    store.mutate(pid, lambda p: exploits.add(p, {"title": "leak", "severity": "high", "script": "x"}, "", "medium"))
    actions.set_exploiter(pid, "features")
    p = store.load(pid)
    assert p["plan"] is None and len(exploits.open_(p)) == 1


@pytest.mark.parametrize("repo", ["clone", "fork", "none", "new"])
def test_any_repository_can_be_attacked_only(pid, repo):
    store.mutate(pid, lambda p: p["repo"].update(mode=repo))
    with pytest.raises(ValueError, match="unknown"):
        actions.set_exploiter(pid, "sometimes")
    actions.set_exploiter(pid, "only")
    assert exploits.only(store.load(pid))


@pytest.fixture
def local(pid, monkeypatch):
    store.mutate(pid, lambda p: p["repo"].update(mode="none"))
    monkeypatch.setattr(audit.sandbox, "enabled", lambda: True)
    monkeypatch.setattr(audit.runner, "launch", lambda pid, target: None)
    return pid


def test_a_local_project_without_code_is_not_attacked_until_something_is_there(local):
    with pytest.raises(RuntimeError, match="no app to attack yet") as e:
        audit.start(local)
    assert str(store.workspace(local)) in str(e.value) and "Exploitation" in str(e.value)
    audit.created(local)
    assert "no app to attack yet" in store.load(local)["phase_detail"]


def test_code_copied_into_a_local_project_is_committed_analysed_and_attacked(local, steps):
    (store.workspace(local) / "app.py").write_text("print(1)\n")
    audit.start(local)  # the copied code counts, though it was never committed by hand
    audit.run(local, threading.Event())
    assert steps == ["analysis", "plan", "environment", "heal", "commands", "attack"]
    assert audit.analysis.needed(store.load(local))  # not done yet: the analyst reads the local code like imported code


def test_a_service_is_attacked_in_a_local_project_without_code(local, steps):
    store.mutate(local, lambda p: attack_plan.change(p, ["access"], {"name": "api", "start": "serve"}))
    audit.start(local)
    audit.run(local, threading.Event())
    assert steps == ["environment", "heal", "commands", "attack"]  # nothing to analyse or survey
    assert store.load(local)["plan"][audit.NO_CODE]
    (store.workspace(local) / "app.py").write_text("print(1)\n")
    audit.run(local, threading.Event())
    assert steps.count("plan") == 1 and not store.load(local)["plan"].get(audit.NO_CODE)  # surveyed once code came


def test_the_survey_needs_something_to_run_and_a_contract():
    with pytest.raises(AssertionError):
        validate_survey({"contract": "c"})
    with pytest.raises(AssertionError):
        validate_survey({"start": "serve"})
    d = {"contract": "c", "smoke": "tool --help", "start": None}
    validate_survey(d)
    assert d["start"] == "" and d["setup"] == ""
