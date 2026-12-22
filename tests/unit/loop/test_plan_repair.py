"""The case this exists for: the plan installed `sqlite3` with pip and a worker had replaced the start command by
another install. No change to the code could pass, and the ticket was given up again and again."""
import threading

import pytest

from app.agents.architect import PlanRepair, validate_commands
from app.core import store
from app.loop import pipeline, plan_repair, supervision
from app.project import plan_commands, ticket_failures, ticket_thread, tickets
from app.workspace import phases, plancheck

BAD_SETUP, GOOD_SETUP = "pip install fastapi sqlite3", "pip install fastapi"
BAD_START, GOOD_START = "cd /workspace && pip install fastapi", "python -m app.main"
FAILED = "error: finish refused:\nrun: FAIL: the plan's setup command failed (exit 1) before the start"


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setenv("TICKET_SUPERVISE_AFTER", "3")
    p = store.create_project("recipes", "recipes")
    p["plan"] = {"stack": "py", "contract": "c", "setup_command": BAD_SETUP, "test": {"command": "pytest -v"},
                 "run": {"start": BAD_START, "ready": "curl x", "smoke": ""}}
    t = tickets.add(p, "F0", "the run gate fails QA", "bug", key="gate:run")
    store.save(p)
    monkeypatch.setattr(plancheck, "setup_error",
                        lambda ws, cmd: "No matching distribution found for sqlite3" if "sqlite3" in cmd else "")
    return p["id"], t["id"]


def answers(monkeypatch, *commands):
    """The architect's corrections, in order; returns what it was told on each call."""
    seen, left = [], list(commands)

    def correct(self, plan, failure, why, tried):
        seen.append({"failure": failure, "why": why, "tried": list(tried)})
        return {"cause": "c", "commands": left.pop(0)}
    monkeypatch.setattr(PlanRepair, "correct", correct)
    return seen


def commands(pid):
    return plan_commands.of(store.load(pid)["plan"])


def test_a_plan_that_cannot_work_is_corrected_and_its_ticket_goes_back_to_the_workers(project, monkeypatch):
    pid, tid = project
    store.mutate(pid, lambda p: [tickets.retry(p, tid, "builder", FAILED, 1) for _ in range(2)])
    assert tickets.get(store.load(pid), tid)["status"] == "failed"
    seen = answers(monkeypatch, {"setup": GOOD_SETUP}, {"start": GOOD_START})
    done = plan_repair.heal(pid, threading.Event())
    assert "setup: `pip install fastapi sqlite3` -> `pip install fastapi`" in done
    assert commands(pid)["setup"] == GOOD_SETUP and commands(pid)["start"] == GOOD_START
    assert "No matching distribution" in seen[0]["failure"] and "never starts the app" in seen[1]["failure"]
    t = tickets.get(store.load(pid), tid)
    assert t["status"] == "ready" and t["attempts"] == 0 and ticket_failures.failures_counted(t) == 0
    assert any("plan commands corrected" in d["text"] for d in store.load(pid)["decisions"])


def test_a_correction_that_does_not_help_is_not_kept(project, monkeypatch):
    pid, _ = project
    before = commands(pid)
    seen = answers(monkeypatch, {"setup": "pip install sqlite3 --upgrade"}, {"setup": "pip install nope || true"},
                   {"setup": "pip install sqlite3-binary"})
    assert plan_repair.heal(pid, threading.Event()) == "" and commands(pid) == before
    assert "did not help" in seen[1]["tried"][0] and "hides a failure" in seen[2]["tried"][1]


def test_commands_that_were_never_reached_stay_as_they_are(project, monkeypatch):
    pid, _ = project
    answers(monkeypatch, {"setup": GOOD_SETUP, "start": GOOD_START, "ready": "curl weaker", "test": "pytest one.py"})
    plan_repair.heal(pid, threading.Event())
    assert commands(pid) == {"setup": GOOD_SETUP, "test": "pytest -v", "start": GOOD_START, "ready": "curl x",
                             "smoke": ""}


def test_a_plan_that_works_costs_no_model_call(project, monkeypatch):
    pid, _ = project
    store.mutate(pid, lambda p: p.update(plan=plan_commands.changed(p["plan"], {"setup": GOOD_SETUP,
                                                                               "start": GOOD_START})))
    seen = answers(monkeypatch)
    assert plan_repair.heal(pid, threading.Event()) == "" and seen == []


def test_the_whole_run_is_tried_when_the_supervisor_blames_the_plan(project, monkeypatch):
    pid, _ = project

    def run_app(ws, run, ready_timeout, smoke_timeout, setup=""):
        stage = "setup" if "sqlite3" in setup else "ready" if run["ready"] == "curl x" else "ok"
        return {"skipped": False, "passed": stage == "ok", "stage": stage, "detail": stage, "output": "", "log": ""}
    monkeypatch.setattr(phases, "run_app", run_app)
    monkeypatch.setattr(plancheck, "test_error", lambda ws, plan: "")
    seen = answers(monkeypatch, {"setup": GOOD_SETUP, "start": GOOD_START}, {"ready": "curl y"})
    plan_repair.repair(pid, threading.Event(), "wrong port")
    assert commands(pid)["ready"] == "curl y" and seen[0]["why"] == "wrong port"


def test_a_ticket_stuck_on_the_run_gate_has_its_plan_checked_before_a_supervisor_is_asked(project, monkeypatch):
    pid, tid = project
    store.mutate(pid, lambda p: [tickets.retry(p, tid, "builder", FAILED, 99) for _ in range(3)])
    store.mutate(pid, lambda p: tickets.get(p, tid).update(diagnoses=["gate:run"]))  # it was diagnosed in vain
    answers(monkeypatch, {"setup": GOOD_SETUP, "start": GOOD_START})
    assert supervision.before_work(pid, threading.Event(), tid) is True
    t = tickets.get(store.load(pid), tid)
    assert "the plan was wrong, not the code" in ticket_thread.latest_diagnosis(t) and commands(pid)["setup"] == GOOD_SETUP


def test_the_build_checks_the_plan_before_anyone_builds_on_it(project, monkeypatch):
    calls = []
    for name, module in (("ensure", pipeline.analysis), ("configure", pipeline.environment), ("heal", plan_repair),
                         ("start", pipeline.features)):
        monkeypatch.setattr(module, name, lambda *a, _n=name, **k: calls.append(_n))
    monkeypatch.setattr(pipeline, "between_iterations", lambda *a, **k: False)
    monkeypatch.setattr(pipeline, "_approved_until_build", lambda *a: True)
    monkeypatch.setattr(pipeline, "to_development", lambda pid: None)
    store.mutate(project[0], lambda p: p["plan"].update(features=[{"id": "F0"}]))
    pipeline.run(project[0], threading.Event())
    assert calls == ["ensure", "configure", "heal", "start"]


def test_the_answer_must_name_known_commands():
    d = {"commands": {"setup": " x "}}
    validate_commands(d)
    assert d == {"commands": {"setup": "x"}, "cause": ""}
    with pytest.raises(AssertionError, match="unknown commands"):
        validate_commands({"commands": {"run": "x"}})
