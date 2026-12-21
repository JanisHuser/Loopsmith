import json

import pytest

from app.core import store
from app.domain import runs
from app.loop import leafmodel
from app.project import tickets

NOW = 1_000_000.0


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    monkeypatch.setenv("MODEL_LEAF", "small")
    monkeypatch.setenv("LLM_MODEL", "big")
    monkeypatch.setattr(leafmodel, "_said", {})
    p = store.create_project("recipes", "a recipe manager")
    t = tickets.add(p, "F1", "add()", files=["calc.py"], criteria=["REQ-1.1"], done_when=["tests/test_c.py::test_a"])
    store.save(p)
    return p["id"], t


def ran(pid, outcomes, group="leaf", ago=60.0):
    with open(store.PROJECTS_DIR / pid / runs.FILE, "a") as f:
        for o in outcomes:
            f.write(json.dumps({"group": group, "outcome": o, "ended": NOW - ago}) + "\n")


def test_a_leaf_model_that_finishes_its_runs_keeps_its_steps(project):
    pid, t = project
    assert not leafmodel.off(pid, NOW) and leafmodel.step(pid, t) == "leaf"  # no runs yet
    ran(pid, ["no_progress"] * 7)
    assert leafmodel.record(pid, NOW) == (0, 7) and not leafmodel.off(pid, NOW)  # too few to judge
    ran(pid, ["finished", "finished", "step_limit"])
    assert leafmodel.record(pid, NOW) == (2, 10) and not leafmodel.off(pid, NOW)


def test_a_leaf_model_that_keeps_failing_is_skipped_until_its_failures_are_old(project, monkeypatch):
    pid, t = project
    ran(pid, ["no_progress"] * 5 + ["step_limit"] * 3 + ["finished"])
    ran(pid, ["stopped"] * 4)  # say nothing
    ran(pid, ["finished"] * 9, group="builder")  # another model's
    assert leafmodel.record(pid, NOW) == (1, 9) and leafmodel.off(pid, NOW)
    monkeypatch.setattr(leafmodel.time, "time", lambda: NOW)
    assert leafmodel.step(pid, t) == "builder"
    events = [e["text"] for e in store.read_events(pid, 0)[0]]
    assert sum("finished 1 of its last 9 runs" in e for e in events) == 1  # said once
    later = NOW + leafmodel.WINDOW
    assert not leafmodel.off(pid, later)  # tried again
    assert any("is tried again" in e["text"] for e in store.read_events(pid, 0)[0])
    ran(pid, ["no_progress"], ago=-leafmodel.WINDOW)  # the one run of that try failed: its record still counts
    assert leafmodel.record(pid, later + 60) == (1, 10) and leafmodel.off(pid, later + 60)


def test_the_setting_or_one_model_for_both_switches_it_off(project, monkeypatch):
    pid, _ = project
    ran(pid, ["no_progress"] * 9)
    assert leafmodel.off(pid, NOW)
    monkeypatch.setenv("LEAF_SKIP_FAILING", "false")
    assert not leafmodel.off(pid, NOW)
    monkeypatch.setenv("LEAF_SKIP_FAILING", "true")
    monkeypatch.setenv("MODEL_LEAF", "")
    assert not leafmodel.off(pid, NOW)  # the leaf steps run on the builder model anyway


def test_a_try_with_a_finished_run_is_judged_by_its_own_runs(project):
    """The recipe manager's 8B: 14 failed runs before a day of fixes, three hours without a run, then TKT-70 done in
    two minutes. It was skipped again at once, for "2 of its last 16"."""
    pid, t = project

    def run(outcome, started, seconds=60.0):
        with open(store.PROJECTS_DIR / pid / runs.FILE, "a") as f:
            f.write(json.dumps({"group": "leaf", "outcome": outcome, "started": started,
                                "ended": started + seconds}) + "\n")
    before = NOW - leafmodel.WINDOW - 3600
    for i, o in enumerate(["no_progress"] * 13 + ["finished"]):
        run(o, before + i * 100)
    assert leafmodel.record(pid, before + 2000) == (1, 14) and leafmodel.off(pid, before + 2000)
    run("no_progress", NOW - 600)  # tried again, and the first run fails: the record stays
    assert leafmodel.record(pid, NOW) == (1, 15) and leafmodel.off(pid, NOW)
    run("finished", NOW - 400)
    assert leafmodel.record(pid, NOW) == (1, 2) and not leafmodel.off(pid, NOW)
    assert leafmodel.step(pid, t) == "leaf"
    for i in range(6):
        run("step_limit", NOW - 300 + i)
    assert leafmodel.record(pid, NOW) == (1, 8) and leafmodel.off(pid, NOW)  # one of eight: the try is over
