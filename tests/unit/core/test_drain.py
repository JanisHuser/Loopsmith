import threading
import time

import pytest

from app.core import drain


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(drain, "POLL", 0.01)
    drain.end()
    yield
    drain.end()


def test_a_run_is_in_flight_while_it_runs():
    assert drain.state() == {"draining": False, "since": None, "active": [], "waiting": []}
    with drain.run("p1", "builder:TKT-1"):
        (run,) = drain.state()["active"]
        assert run["pid"] == "p1" and run["role"] == "builder:TKT-1" and run["since"] <= time.time()
    assert drain.state()["active"] == []


def test_a_run_that_fails_is_no_longer_in_flight():
    with pytest.raises(RuntimeError), drain.run("p1", "builder:TKT-1"):
        raise RuntimeError("model server down")
    assert drain.state()["active"] == []


def test_no_run_starts_while_a_restart_is_announced_and_the_one_in_flight_goes_on():
    """Five builder runs were in flight at every moment of the recipe manager's build: each update stopped them."""
    started, told = threading.Event(), []
    with drain.run("p1", "builder:TKT-1"):
        assert drain.begin()["draining"]

        def later():
            with drain.run("p1", "builder:TKT-2", on_hold=lambda: told.append("held")):
                started.set()
        t = threading.Thread(target=later)
        t.start()
        time.sleep(0.05)
        s = drain.state()
        assert [r["role"] for r in s["active"]] == ["builder:TKT-1"]  # the one in flight goes on
        assert [r["role"] for r in s["waiting"]] == ["builder:TKT-2"] and not started.is_set() and told == ["held"]
    assert drain.state()["active"] == []  # now it is safe to restart
    assert not started.is_set()
    drain.end()  # the restart did not come: the run that waited starts
    t.join(2)
    assert started.is_set() and drain.state() == {"draining": False, "since": None, "active": [], "waiting": []}


def test_a_run_that_a_run_in_flight_starts_does_not_wait():
    """The recipe manager's TKT-137 disputed a test while a restart was announced: the Verifier it asked was held
    back, the worker waited for the Verifier, and the drain for the worker."""
    told = []
    with drain.run("p1", "builder:TKT-137"):
        drain.begin()
        with drain.run("p1", "verifier:calc.py:add", on_hold=lambda: told.append("held")):
            s = drain.state()
            assert [r["role"] for r in s["active"]] == ["builder:TKT-137", "verifier:calc.py:add"]
            assert s["waiting"] == [] and told == []
        assert [r["role"] for r in drain.state()["active"]] == ["builder:TKT-137"]
    assert drain.state()["active"] == []
    started = threading.Event()  # the thread's next run is no longer inside one: it waits

    def later():
        with drain.run("p1", "builder:TKT-2"):
            started.set()
    t = threading.Thread(target=later)
    t.start()
    time.sleep(0.05)
    assert not started.is_set() and [r["role"] for r in drain.state()["waiting"]] == ["builder:TKT-2"]
    drain.end()
    t.join(2)
    assert started.is_set()


def test_a_stopped_job_does_not_wait_for_the_restart():
    drain.begin()
    with drain.run("p1", "builder:TKT-1", should_stop=lambda: True):
        assert drain.state()["waiting"] == []


def test_a_chat_does_not_wait_but_is_counted():
    drain.begin()
    with drain.run("p1", "thinker", hold=False):
        s = drain.state()
        assert [r["role"] for r in s["active"]] == ["thinker"] and s["waiting"] == []


def test_a_drain_nobody_ends_does_not_hold_a_build_for_good(monkeypatch):
    since = drain.begin()["since"]
    assert drain.begin()["since"] == since  # announced twice: one drain
    monkeypatch.setattr(drain, "MAX_SECONDS", 0)
    time.sleep(0.01)
    assert not drain.draining() and drain.state()["since"] is None


def test_a_restart_that_does_not_come_does_not_hold_the_runs_back(monkeypatch):
    """The first drained update: the script failed one line before the restart; five runs waited four minutes, and
    would have waited the rest of the hour."""
    now = [1000.0]
    monkeypatch.setattr(drain.time, "time", lambda: now[0])
    with drain.run("p", "builder"):
        drain.begin()
        now[0] += drain.IDLE_SECONDS * 3
        assert drain.draining()  # a run is in flight: the restart is not due yet
    assert drain.draining()  # nothing in flight from now on
    now[0] += drain.IDLE_SECONDS - 1
    assert drain.draining()
    now[0] += 2
    assert not drain.draining() and drain.state()["since"] is None
    drain.begin()  # the next announcement starts its own count
    now[0] += drain.IDLE_SECONDS - 1
    assert drain.draining()
