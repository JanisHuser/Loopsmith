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
