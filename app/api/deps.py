"""Helpers every router uses: errors as HTTP status codes, and a project with its live state."""
from fastapi import HTTPException

from ..core import models, store
from ..loop import changes, runner


def guard(fn, *a, **kw):
    """Call fn; missing things become 404, refused actions 400 with the reason."""
    try:
        return fn(*a, **kw)
    except FileNotFoundError:
        raise HTTPException(404, "not found") from None
    except (RuntimeError, ValueError, PermissionError, models.ModelError) as e:
        raise HTTPException(400, str(e)) from e


def project(pid: str) -> dict:
    p = guard(store.load, pid)
    p["running"] = runner.is_running(pid)  # queued or running
    p["queued"] = runner.queue_note(pid)  # why the loop waits in the queue, '' when it runs
    p["queued_lanes"] = runner.lane_notes(pid)  # why each feature's job waits in the queue, by lane
    p["activity"] = store.last_activity(pid)
    p["changes"] = changes.all_(pid)
    return p
