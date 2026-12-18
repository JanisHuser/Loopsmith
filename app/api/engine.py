"""The engine's own routes, for the web process (app/web/): not part of the UI's API."""
from fastapi import APIRouter

from ..loop import workqueue

router = APIRouter()


@router.get("/engine/live")
def live():
    """What the web process mirrors: the work queue (app/loop/workqueue.py), as its snapshot rows."""
    return {"items": workqueue.snapshot(), "workers": workqueue.workers()}
