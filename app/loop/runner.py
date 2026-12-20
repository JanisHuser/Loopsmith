"""Run control: the background jobs of a project (the loop, a draft, a worker), stopping them, and the orchestrator
state the UI shows (status, step, detail). Jobs are tasks in the work queue (workqueue.py): one per project at a
time, picked up by a worker after any waiting chats, except feature jobs: each runs in a lane of its own (its feature's
clone and sandbox), side by side, and reports its step in p["lanes"][<feature>] instead of the project's "orch". A
merge that conflicts inside a job is handed to the merge agent (merging.py)."""
import time
import traceback

from ..core import store
from . import workqueue

_on_finish: list = []  # fn(pid), called after every job ends (chats send what waited for it)

STEPS = ("analysis", "thinker", "realist", "architect", "feature_planning", "write_tests", "setup", "unit_tests",
         "acceptance_tests", "static_analysis", "prod_check", "run_app", "review", "worker", "dispute", "merge")


class Stopped(Exception):
    """Raised inside a job when the user stopped it."""


def _job(pid: str, lane: str | None = None) -> workqueue.Item | None:
    return workqueue.find(pid, kind=workqueue.TASK, lane=lane)


def is_running(pid: str, lane: str | None = None) -> bool:
    """A job of this project (in that lane, when given) is queued or running."""
    return _job(pid, lane) is not None


def lanes_running(pid: str) -> set[str]:
    """The lanes (features) with a job queued or running; a leaf's job ("F1/TKT-7") counts for its feature."""
    return {i.lane.split("/")[0] for i in workqueue.find_all(pid, kind=workqueue.TASK) if i.lane}


def is_queued(pid: str) -> bool:
    """A job of this project waits in the queue (it has not started yet)."""
    job = _job(pid)
    return bool(job and job.state == "queued")


def queue_note(pid: str) -> str:
    """Why the project's job waits, or '' when there is none or it runs."""
    job = _job(pid)
    return workqueue.note(job) if job and job.state == "queued" else ""


def lane_notes(pid: str) -> dict[str, str]:
    """Why each feature's job waits in the queue, by lane; lanes whose job runs (or that have none) are left out."""
    return {j.lane: workqueue.note(j) for j in workqueue.find_all(pid, kind=workqueue.TASK)
            if j.lane and j.state == "queued"}


def stop(pid: str) -> None:
    """Stop every job of the project, in every lane."""
    for job in workqueue.find_all(pid, kind=workqueue.TASK):
        workqueue.cancel(job)


def stop_lane(pid: str, lane: str) -> bool:
    """Stop the job of one feature's lane and its leaves' jobs (the other lanes go on). False when none runs."""
    jobs = [j for j in workqueue.find_all(pid, kind=workqueue.TASK)
            if lane and (j.lane == lane or j.lane.startswith(f"{lane}/"))]
    for job in jobs:
        workqueue.cancel(job)
    return bool(jobs)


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


def launch(pid: str, target, *args, lane: str = "", on_done=None) -> None:
    """Queue target(pid, stop_event, *args); errors and stops end up in the project status. lane: the feature the job
    builds, in its own clone; jobs of different lanes run side by side. on_done() runs after the job ended."""
    if is_running(pid, lane) if lane else is_running(pid):
        raise RuntimeError(f"a job is already running for {'feature ' + lane if lane else 'this project'}")

    def run(ev):
        from ..workspace import branches
        from . import merging  # it imports this module
        try:
            with branches.resolving(merging.resolver(pid, ev)):  # merge conflicts go to the merge agent
                target(pid, ev, *args)
        except Stopped:
            if "/" in lane:  # a leaf's job, stopped with its lane: a lane that halts on a shared failure goes on to
                # the diagnosis and the other lanes build on (F6's halt showed the whole project as stopped); a
                # feature's job the user stopped reports that itself
                store.emit(pid, "info", f"{lane}: stopped with its lane")
            else:
                _ended(pid, lane, "stopped", "stopped by user")
                store.emit(pid, "phase", "Stopped by user" + (f" ({lane})" if lane else ""))
        except Exception as e:
            _ended(pid, lane, "error", str(e))
            store.emit(pid, "error", f"{lane + ': ' if lane else ''}{e}\n{traceback.format_exc()[-2000:]}")
        if lane:
            store.mutate(pid, lambda p: (p.get("lanes") or {}).pop(lane, None))  # the lane's step is over
        elif store.load(pid).get("orch"):
            store.update(pid, orch=None)  # not running: the UI shows the status instead

    def cancelled():
        store.emit(pid, "phase", "Stopped by user: the job left the queue before it started")

    # the listeners run once the job has left the queue, so is_running() is False for them
    def done():
        if on_done:
            try:
                on_done()
            except Exception as e:  # the job's own outcome is already reported
                store.emit(pid, "error", f"after {lane or 'the job'}: {e}")
        _finished(pid)

    label = _label(target) + (f" · {lane}" if lane else "")
    if not lane:  # the project's own job: what a restart of the engine would interrupt (loop/resume.py)
        store.update(pid, job=job_name(target))
    workqueue.submit(pid, workqueue.TASK, label, run, on_cancel=cancelled, on_done=done, lane=lane)


def _ended(pid: str, lane: str, status: str, detail: str) -> None:
    """A job stopped or failed: the project shows it (a lane's end also shows on the project, the loop is over)."""
    store.update(pid, orch=None, status=status, phase_detail=f"{lane}: {detail}" if lane else detail)


def job_name(target) -> str:
    """The job as module.function ("pipeline.run"), kept on the project as `job`."""
    mod = (getattr(target, "__module__", "") or "").rsplit(".", 1)[-1]
    return f"{mod}.{getattr(target, '__name__', 'job')}"


def _label(target) -> str:
    name = getattr(target, "__name__", "job")
    mod = (getattr(target, "__module__", "") or "").rsplit(".", 1)[-1]
    return {"run": "the build loop", "draft": "drafting requirements", "refine": "the Realist",
            "work_on": "a worker on one ticket", "run_feature_job": "a feature",
            "after_features": "the hardening"}.get(name, f"{mod}.{name}" if name != "<lambda>" else f"{mod} job")


def check(stop_ev) -> None:
    """Raise Stopped when the user stopped the job."""
    if stop_ev.is_set():
        raise Stopped()


def step(pid: str, name: str, detail: str) -> None:
    """The orchestrator's current step (what the UI shows as its state) and the human-readable detail. Inside a
    feature's lane it is that lane's step."""
    now = {"step": name, "detail": detail, "since": round(time.time(), 1)}
    if lane := store.lane(pid):
        store.mutate(pid, lambda p: p.setdefault("lanes", {}).setdefault(lane, {}).update(now))
        return
    store.update(pid, orch=now, phase_detail=detail)


def phase(pid: str, status: str, detail: str) -> None:
    """The project's status; inside a feature's lane the lane's status (the project keeps building while other
    features run)."""
    if lane := store.lane(pid):
        store.mutate(pid, lambda p: p.setdefault("lanes", {}).setdefault(lane, {}).update(status=status,
                                                                                          detail=detail))
        store.emit(pid, "phase", detail, status=status, feature=lane)
        return
    store.update(pid, status=status, phase_detail=detail)
    store.emit(pid, "phase", detail, status=status)


def meter(p: dict) -> dict:
    """Usage metering tag for agent runs of this project."""
    return {"iteration": p.get("iteration", 0)}
