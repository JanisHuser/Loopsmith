"""Run control: one background job per project (the loop, a draft, a worker), stopping it, and the orchestrator
state the UI shows (status, step, detail)."""
import threading
import time
import traceback

from ..core import store

_threads: dict[str, threading.Thread] = {}
_stops: dict[str, threading.Event] = {}
_on_finish: list = []  # fn(pid), called after every job ends (conversations send what waited for it)

STEPS = ("analysis", "thinker", "realist", "architect", "feature_planning", "write_tests", "setup", "unit_tests",
         "acceptance_tests", "static_analysis", "run_app", "review", "worker", "dispute", "merge")


class Stopped(Exception):
    """Raised inside a job when the user stopped it."""


def is_running(pid: str) -> bool:
    t = _threads.get(pid)
    return bool(t and t.is_alive())


def stop(pid: str) -> None:
    if pid in _stops:
        _stops[pid].set()


def on_finish(fn) -> None:
    """Call fn(pid) whenever a job of a project has ended, however it ended."""
    if fn not in _on_finish:
        _on_finish.append(fn)


def _finished(pid: str) -> None:
    for fn in _on_finish:
        try:
            fn(pid)
        except Exception as e:  # a listener must not hide the job's own outcome
            store.emit(pid, "error", f"after the job: {e}")


def _after(t: threading.Thread, pid: str) -> None:
    t.join()
    _finished(pid)


def launch(pid: str, target, *args) -> None:
    """Run target(pid, stop_event, *args) in the background; errors and stops end up in the project status."""
    if is_running(pid):
        raise RuntimeError("a job is already running for this project")
    ev = threading.Event()
    _stops[pid] = ev

    def wrapper():
        try:
            target(pid, ev, *args)
        except Stopped:
            store.update(pid, orch=None)
            store.update(pid, status="stopped", phase_detail="stopped by user")
            store.emit(pid, "phase", "Stopped by user")
        except Exception as e:
            store.update(pid, status="error", phase_detail=str(e), orch=None)
            store.emit(pid, "error", f"{e}\n{traceback.format_exc()[-2000:]}")

    def run():
        wrapper()
        if store.load(pid).get("orch"):
            store.update(pid, orch=None)  # not running: the UI shows the status instead

    t = threading.Thread(target=run, daemon=True)
    _threads[pid] = t
    t.start()
    if _on_finish:  # once the job's thread is gone, so is_running() is False for the listeners
        threading.Thread(target=_after, args=(t, pid), daemon=True).start()


def check(stop_ev) -> None:
    """Raise Stopped when the user stopped the job."""
    if stop_ev.is_set():
        raise Stopped()


def step(pid: str, name: str, detail: str) -> None:
    """The orchestrator's current step (what the UI shows as its state) and the human-readable detail."""
    store.update(pid, orch={"step": name, "detail": detail, "since": round(time.time(), 1)}, phase_detail=detail)


def phase(pid: str, status: str, detail: str) -> None:
    store.update(pid, status=status, phase_detail=detail)
    store.emit(pid, "phase", detail, status=status)


def meter(p: dict) -> dict:
    """Usage metering tag for agent runs of this project."""
    return {"iteration": p.get("iteration", 0)}
