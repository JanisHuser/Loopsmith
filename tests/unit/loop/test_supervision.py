import threading

import pytest

from app.agents import devops, supervisor
from app.core import config, store
from app.loop import environment, supervision
from app.project import tickets


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    monkeypatch.setenv("TICKET_SUPERVISE_AFTER", "3")
    p = store.create_project("api", "an api")
    t = tickets.add(p, "F1", "vendor tests")
    store.save(p)
    return p["id"], t["id"]


def fail(pid, tid, n, text="FAILED tests/test_v.py::test_get - TypeError"):
    def change(p):
        for _ in range(n):
            tickets.retry(p, tid, "builder", text, 99)
    store.mutate(pid, change)


def diagnosis(monkeypatch, d):
    calls = []

    def diagnose(pid, tid, common, **kw):
        calls.append(common)
        return {"cause": "c", "plan": "1. do it", "evidence": "", "question": "", **d}
    monkeypatch.setattr(supervisor, "diagnose", diagnose)
    return calls


def test_a_ticket_that_is_not_stuck_goes_straight_to_its_worker(project, monkeypatch):
    pid, tid = project
    calls = diagnosis(monkeypatch, {"category": "code"})
    fail(pid, tid, 2)
    assert supervision.before_work(pid, threading.Event(), tid) is True and calls == []


def test_a_stuck_ticket_gets_a_diagnosis_its_next_worker_reads(project, monkeypatch):
    pid, tid = project
    calls = diagnosis(monkeypatch, {"category": "code"})
    fail(pid, tid, 3)
    assert supervision.before_work(pid, threading.Event(), tid) is True
    assert calls == [["tests/test_v.py::test_get"]]
    t = tickets.get(store.load(pid), tid)
    assert t["comments"][-1]["kind"] == "diagnosis" and t["comments"][-1]["by"] == f"supervisor:{tid}"
    assert "Root cause: c" in tickets.latest_diagnosis(t)
    assert supervision.before_work(pid, threading.Event(), tid) is True and len(calls) == 1  # not again right away


def test_an_environment_diagnosis_goes_to_devops(project, monkeypatch):
    pid, tid = project
    diagnosis(monkeypatch, {"category": "environment", "cause": "sqlalchemy is not installed"})
    monkeypatch.setattr(environment, "mode_on", lambda: True)
    asked = []
    monkeypatch.setattr(devops, "fix_dev", lambda pid_, failure, **kw: (asked.append(failure) or ({}, ["dev"])))
    fail(pid, tid, 3, "ModuleNotFoundError: No module named 'sqlalchemy'")
    assert supervision.before_work(pid, threading.Event(), tid) is True
    assert asked and "sqlalchemy is not installed" in asked[0]


def test_a_question_for_the_user_blocks_the_ticket(project, monkeypatch):
    pid, tid = project
    diagnosis(monkeypatch, {"category": "needs_user", "question": "Should vendors be dicts or models?"})
    fail(pid, tid, 3)
    assert supervision.before_work(pid, threading.Event(), tid) is False
    t = tickets.get(store.load(pid), tid)
    assert t["status"] == "blocked" and t["waiting_on"]


def test_supervision_can_be_switched_off(project, monkeypatch):
    pid, tid = project
    monkeypatch.setenv("TICKET_SUPERVISE_AFTER", "0")
    calls = diagnosis(monkeypatch, {"category": "code"})
    fail(pid, tid, 5)
    assert supervision.before_work(pid, threading.Event(), tid) is True and calls == []


def test_with_the_default_limits_a_stuck_ticket_reaches_the_supervisor(project, monkeypatch):
    pid, tid = project
    calls = diagnosis(monkeypatch, {"category": "code"})
    for _ in range(2):  # TASK_MAX_RETRIES is 1: the second unfinished run was the end of it
        store.mutate(pid, lambda p: tickets.retry(p, tid, "builder", "tests: FAIL", config.TASK_MAX_RETRIES,
                                                  supervise=supervision.enabled()))
    assert supervision.before_work(pid, threading.Event(), tid) is True and calls == [["gate:tests"]]
