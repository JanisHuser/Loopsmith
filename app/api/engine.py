"""The engine's own routes, for the web process (app/web/): not part of the UI's API."""
from fastapi import APIRouter

from ..core import drain
from ..loop import workqueue

router = APIRouter()


@router.get("/engine/drain")
def drain_state():
    """Whether a restart is announced, the agent runs in flight and the ones held back (core/drain.py). Safe to
    restart: draining and nothing active."""
    return drain.state()


@router.post("/engine/drain")
def set_drain(body: dict):
    """{"on": true} before a restart: no agent run starts, the ones in flight go on. {"on": false} takes it back."""
    return drain.begin() if body.get("on") else drain.end()


@router.get("/engine/live")
def live():
    """What the web process mirrors: the work queue (app/loop/workqueue.py), as its snapshot rows."""
    return {"items": workqueue.snapshot(), "workers": workqueue.workers()}
