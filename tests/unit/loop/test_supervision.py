import threading

import pytest

from app.agents import builder, supervisor
from app.core import config, store, workers
from app.loop import supervision
from app.project import ticket_thread, tickets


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

    def diagnose(self):
        assert workers._only_default.get()  # on the default server, never the slow extra one
        calls.append(self.common)
        return {"cause": "c", "plan": "1. do it", "evidence": "", "question": "", **d}
    monkeypatch.setattr(supervisor.Supervisor, "verdict", diagnose)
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
    assert "Root cause: c" in ticket_thread.latest_diagnosis(t)
    assert supervision.before_work(pid, threading.Event(), tid) is True and len(calls) == 1  # not again right away


def test_the_next_worker_starts_with_the_skill_the_diagnosis_asks_for(project, monkeypatch):
    pid, tid = project
    diagnosis(monkeypatch, {"category": "environment", "cause": "sqlalchemy is not installed"})
    fail(pid, tid, 3, "ModuleNotFoundError: No module named 'sqlalchemy'")
    assert supervision.before_work(pid, threading.Event(), tid) is True
    assert builder.start_skills(store.load(pid), f"builder:{tid}", ("ticket", tid)) == ["implement", "environment"]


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


def test_stuck_again_on_what_was_diagnosed_fails_the_ticket_for_the_user(project, monkeypatch):
    pid, tid = project
    calls = diagnosis(monkeypatch, {"category": "code"})
    fail(pid, tid, 3)
    assert supervision.before_work(pid, threading.Event(), tid) is True and len(calls) == 1
    fail(pid, tid, 3)  # the plan did not help: same failure again
    assert supervision.before_work(pid, threading.Event(), tid) is False and len(calls) == 1
    t = tickets.get(store.load(pid), tid)
    assert t["status"] == "failed" and "after the supervisor's diagnosis" in t["history"][-1]["note"]


def test_stuck_on_a_new_reason_gets_a_new_diagnosis(project, monkeypatch):
    pid, tid = project
    calls = diagnosis(monkeypatch, {"category": "code"})
    fail(pid, tid, 3)
    supervision.before_work(pid, threading.Event(), tid)
    fail(pid, tid, 3, "FAILED tests/test_v.py::test_post - KeyError")  # progress: a different failure
    assert supervision.before_work(pid, threading.Event(), tid) is True
    assert calls == [["tests/test_v.py::test_get"], ["tests/test_v.py::test_post"]]


@pytest.mark.parametrize("done, said", [("setup: `a` -> `b`", "were corrected: setup"),
                                        ("", "set_run_commands")])
def test_when_the_plan_is_at_fault_it_is_repaired_before_the_next_worker(project, monkeypatch, done, said):
    pid, tid = project
    diagnosis(monkeypatch, {"category": "plan", "cause": "wrong port"})
    why = []
    monkeypatch.setattr(supervision.plan_repair, "repair", lambda pid, ev, w: why.append(w) or done)
    fail(pid, tid, 3)
    assert supervision.before_work(pid, threading.Event(), tid) is True and "wrong port" in why[0]
    assert said in tickets.get(store.load(pid), tid)["comments"][-1]["text"]


def test_a_leaf_stuck_on_its_own_playbooks_gets_the_features_back_without_a_supervisor(project, monkeypatch):
    """TKT-11's leaf broke base.yml; the leaf model twice and the builder model once failed to put it back."""
    from app.workspace import leafclones
    pid, tid = project
    calls = diagnosis(monkeypatch, {"category": "code"})
    back = []
    monkeypatch.setattr(leafclones, "feature_playbooks", lambda p, s, t: back.append((s, t)) or ["ansible/base.yml"])
    store.mutate(pid, lambda p: tickets.add(p, "F1", "a ticket on the feature's clone"))
    other = store.load(pid)["tickets"][-1]["id"]
    broken = "[sandbox: the playbooks (base+prod) failed (exit 2)"
    for t in (tid, other):
        fail(pid, t, 3, broken)
    with store.in_leaf(pid, "F1", tid):
        assert supervision.before_work(pid, threading.Event(), tid) is True
    assert back == [("F1", tid)] and calls == []  # put back, no supervisor run
    note = ticket_thread.latest_diagnosis(tickets.get(store.load(pid), tid))
    assert "ansible/base.yml" in note and "put them back" in note
    with store.in_feature(pid, "F1"):
        assert supervision.before_work(pid, threading.Event(), other) is True
    assert back == [("F1", tid)] and calls == [["env:playbooks"]]  # no leaf of its own: the supervisor looks
