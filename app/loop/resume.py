"""What a restart of the engine interrupted.

A restart ends every running job. A project that was in the middle of one is marked as stopped, so the UI offers
"Continue loop" instead of looking busy. With RESUME_ON_START its build is queued again right away: an instance
nobody watches (a reboot at night, an update of the host, a new version) otherwise stands still until somebody looks.

A stub's dispute the killed engine had open is closed (stub_plan.cut): its run would have closed it, and a stub left
disputed is in no list, neither to fill nor waiting for the user.

Only a build is continued, the job "Continue loop" starts (runner.launch notes the project's last job as `job`),
never a draft of the requirements or an analysis. And at most RESUMES times within WINDOW seconds per project: an
engine that dies of the build itself must not start it for ever. A project the user stopped is not in a running
status and stays stopped.
"""
import time

from ..core import config, store
from ..project import stub_plan
from . import pipeline

RUNNING = ("requirements", "planning", "testing", "building", "verifying")  # a job was in the middle of it
BUILDING = ("testing", "building", "verifying")  # only a build is in these
BUILD_JOBS = ("pipeline.run", "pipeline.after_features", "audit.run")  # what pipeline.start_build starts again
RESUMES, WINDOW = 3, 3600
STOPPED = "Interrupted by a server restart. Press Continue loop to resume."
TOO_OFTEN = (f"Interrupted by a server restart for the {RESUMES + 1}th time within an hour: not continued by itself "
             f"any more. Press Continue loop to resume.")


def _job(p: dict, was: str) -> str:
    """The job the restart interrupted. A project whose build was started by a version that did not note it has
    none: with a plan and in the middle of building or verifying (`was`, its status then) it was the build."""
    if p.get("job"):
        return str(p["job"])
    return BUILD_JOBS[0] if was in BUILDING and (p.get("plan") or {}).get("features") else ""


def _resume(pid: str, now: float, was: str = "") -> bool:
    """Queue the build of an interrupted project again; False when it stays stopped (and why is in its log).
    `was`: the status the restart found it in."""
    p = store.load(pid)
    if p.get("archived") or _job(p, was) not in BUILD_JOBS:
        return False
    recent = [t for t in p.get("resumed") or [] if now - t < WINDOW]
    if len(recent) >= RESUMES:
        store.update(pid, phase_detail=TOO_OFTEN)
        store.emit(pid, "warn", TOO_OFTEN)
        return False
    try:
        pipeline.start_build(pid)
    except Exception as e:  # what Continue loop would refuse too (a story gate, no requirements): it waits as before
        store.emit(pid, "warn", f"Interrupted by a server restart and not continued by itself: {e}")
        return False
    store.update(pid, resumed=[*recent, now])
    store.emit(pid, "info", "Interrupted by a server restart: the build continues by itself (Settings → Loop → "
                            "Continue interrupted builds)")
    return True


def _close_disputes(pid: str) -> None:
    open_: list[str] = []
    store.mutate(pid, lambda p: open_.extend(stub_plan.cut(p["stub_plan"])) if p.get("stub_plan") else None)
    if open_:
        store.emit(pid, "info", f"The restart cut a dispute about {', '.join(open_)}: the stub goes on, the step of "
                                f"its ladder is made again")


def recover(now: float | None = None) -> list[str]:
    """Called when the engine starts: every project a restart interrupted is marked as stopped and, with
    RESUME_ON_START, its build is queued again. Returns the projects whose build was queued."""
    now = time.time() if now is None else now
    out = []
    for row in store.list_projects():
        if row["status"] not in RUNNING:
            continue
        store.update(row["id"], status="stopped", phase_detail=STOPPED, lanes={})  # no lane survived the restart
        _close_disputes(row["id"])
        if config.RESUME_ON_START and _resume(row["id"], now, row["status"]):
            out.append(row["id"])
    return out
