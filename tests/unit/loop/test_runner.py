import threading

import pytest

from app.core import store
from app.loop import runner


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("calc", "a calculator")["id"]


def test_finish_listeners_run_once_the_job_is_gone(project, monkeypatch):
    seen: list[tuple[str, bool]] = []
    done = threading.Event()

    def listener(pid):
        seen.append((pid, runner.is_running(pid)))
        done.set()
    monkeypatch.setattr(runner, "_on_finish", [])
    runner.on_finish(listener)
    runner.on_finish(listener)  # registered once
    runner.launch(project, lambda pid, ev: None)
    assert done.wait(5)
    assert seen == [(project, False)]


def test_a_failing_listener_does_not_break_the_others(project, monkeypatch):
    done = threading.Event()
    monkeypatch.setattr(runner, "_on_finish", [])
    runner.on_finish(lambda pid: 1 / 0)
    runner.on_finish(lambda pid: done.set())
    runner.launch(project, lambda pid, ev: None)
    assert done.wait(5)


def test_stopping_one_lane_leaves_the_other_lanes_running(project):
    started = {"F1": threading.Event(), "F2": threading.Event()}
    stopped: list[str] = []

    def job(lane):
        def run(pid, ev):
            started[lane].set()
            while not ev.wait(0.02):
                pass
            stopped.append(lane)
            runner.check(ev)
        return run
    runner.launch(project, job("F1"), lane="F1")
    runner.launch(project, job("F2"), lane="F2")
    assert started["F1"].wait(3) and started["F2"].wait(3)
    assert runner.stop_lane(project, "F1") and not runner.stop_lane(project, "F9")
    for _ in range(150):
        if not runner.is_running(project, "F1"):
            break
        threading.Event().wait(0.02)
    assert stopped == ["F1"] and runner.is_running(project, "F2")
    runner.stop(project)
    runner.wait(project)


def test_a_leaf_job_stopped_with_its_lane_does_not_show_the_project_as_stopped(project):
    """The recipe manager's F6 halted on a shared failure and stopped its two running leaves: the project showed
    "stopped" while its three lanes built on."""
    started, release = threading.Event(), threading.Event()

    def leaf(pid, ev):
        started.set()
        while not ev.wait(0.02):
            pass
        runner.check(ev)
    store.update(project, status="building")
    runner.launch(project, lambda pid, ev: release.wait(5), lane="F6")
    runner.launch(project, leaf, lane="F6/TKT-61")
    assert started.wait(3)
    for job in [j for j in runner.workqueue.find_all(project, kind=runner.workqueue.TASK) if j.lane == "F6/TKT-61"]:
        runner.workqueue.cancel(job)
    for _ in range(150):
        if not runner.is_running(project, "F6/TKT-61"):
            break
        threading.Event().wait(0.02)
    assert store.load(project)["status"] == "building"
    assert any(e["text"] == "F6/TKT-61: stopped with its lane" for e in store.read_events(project, 0)[0])
    release.set()
    runner.wait(project)


def test_the_projects_own_job_is_noted_for_a_restart(project):
    """loop/resume.py continues a build the engine's restart interrupted, and only a build."""
    done = threading.Event()

    def run(pid, ev):
        done.set()

    runner.launch(project, run)
    assert done.wait(5) and store.load(project)["job"] == "test_runner.run"
    done.clear()
    runner.launch(project, run, lane="F1")  # a feature's lane is not the project's job
    assert done.wait(5) and store.load(project)["job"] == "test_runner.run"
    assert runner.job_name(lambda pid, ev: None) == "test_runner.<lambda>"
