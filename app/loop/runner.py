"""Run control: the background jobs of a project (the loop, a draft, a worker), stopping them, and the orchestrator
state the UI shows (status, step, detail). Jobs are tasks in the work queue (workqueue.py): one per project at a
time, picked up by a worker after any waiting chats. A merge that conflicts inside a job is handed to the merge agent
(merging.py)."""
import time
import traceback

from ..core import store
from . import workqueue

_on_finish: list = []  # fn(pid), called after every job ends (chats send what waited for it)

STEPS = ("analysis", "thinker", "realist", "architect", "feature_planning", "write_tests", "setup", "unit_tests",
         "acceptance_tests", "static_analysis", "run_app", "review", "worker", "dispute", "merge")


class Stopped(Exception):
    """Raised inside a job when the user stopped it."""


def _job(pid: str) -> workqueue.Item | None:
    return workqueue.find(pid, kind=workqueue.TASK)


def is_running(pid: str) -> bool:
    """A job of this project is queued or running."""
    return _job(pid) is not None


def is_queued(pid: str) -> bool:
    """A job of this project waits in the queue (it has not started yet)."""
    job = _job(pid)
    return bool(job and job.state == "queued")


def queue_note(pid: str) -> str:
    """Why the project's job waits, or '' when there is none or it runs."""
    job = _job(pid)
    return workqueue.note(job) if job and job.state == "queued" else ""


def stop(pid: str) -> None:
    job = _job(pid)
    if job:
        workqueue.cancel(job)


def wait(pid: str, timeout: float = 5.0) -> bool:
    """Block until the project's job finished (tests)."""
    end = time.time() + timeout
    while is_running(pid):
        if time.time() > end:
            return False
        time.sleep(0.02)
    return True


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


def launch(pid: str, target, *args) -> None:
    """Queue target(pid, stop_event, *args); errors and stops end up in the project status."""
    if is_running(pid):
        raise RuntimeError("a job is already running for this project")

    def run(ev):
        from ..workspace import branches
        from . import merging  # it imports this module
        try:
            with branches.resolving(merging.resolver(pid, ev)):  # merge conflicts go to the merge agent
                target(pid, ev, *args)
        except Stopped:
            store.update(pid, orch=None)
            store.update(pid, status="stopped", phase_detail="stopped by user")
            store.emit(pid, "phase", "Stopped by user")
        except Exception as e:
            store.update(pid, status="error", phase_detail=str(e), orch=None)
            store.emit(pid, "error", f"{e}\n{traceback.format_exc()[-2000:]}")
        if store.load(pid).get("orch"):
            store.update(pid, orch=None)  # not running: the UI shows the status instead

    def cancelled():
        store.emit(pid, "phase", "Stopped by user: the job left the queue before it started")

    # the listeners run once the job has left the queue, so is_running() is False for them
    workqueue.submit(pid, workqueue.TASK, _label(target), run, on_cancel=cancelled,
                     on_done=lambda: _finished(pid))


def _label(target) -> str:
    name = getattr(target, "__name__", "job")
    mod = (getattr(target, "__module__", "") or "").rsplit(".", 1)[-1]
    return {"run": "the build loop", "draft": "drafting requirements", "refine": "the Realist",
            "work_on": "a worker on one ticket"}.get(name, f"{mod}.{name}" if name != "<lambda>" else f"{mod} job")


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
