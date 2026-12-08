"""Chat sessions (app/conversations/chat.py)."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..conversations import chat
from ..core import store
from .deps import guard

router = APIRouter()


class SessionIn(BaseModel):
    mode: str = "requirements"
    title: str = ""


class MessageIn(BaseModel):
    text: str


@router.get("/api/projects/{pid}/sessions")
def sessions(pid: str):
    return store.list_sessions(pid, set(chat._running))


@router.post("/api/projects/{pid}/sessions")
def new_session(pid: str, body: SessionIn):
    if body.mode not in chat.MODES:
        raise HTTPException(400, f"mode must be one of {chat.MODES}")
    return store.create_session(pid, body.mode, body.title)


@router.get("/api/projects/{pid}/sessions/{sid}")
def get_session(pid: str, sid: str):
    s = guard(store.load_session, pid, sid)
    s["busy"] = sid in chat._running
    s["status"] = store.session_status(s, s["busy"])
    return s


class SessionPatch(BaseModel):
    status: str | None = None  # "done" | "open"
    title: str | None = None


@router.patch("/api/projects/{pid}/sessions/{sid}")
def patch_session(pid: str, sid: str, body: SessionPatch):
    if body.status not in (None, "done", "open"):
        raise HTTPException(400, "status must be done or open")
    closed = None if body.status is None else body.status == "done"
    s = guard(store.set_session, pid, sid, closed, body.title)
    return {"status": store.session_status(s, sid in chat._running)}


@router.post("/api/projects/{pid}/sessions/{sid}/message")
def message(pid: str, sid: str, body: MessageIn):
    return {"ok": True, **guard(chat.send, pid, sid, body.text)}


@router.delete("/api/projects/{pid}/sessions/{sid}/queue/{qid}")
def cancel_queued(pid: str, sid: str, qid: str):
    guard(chat.cancel_queued, pid, sid, qid)
    return {"ok": True}


@router.post("/api/projects/{pid}/sessions/{sid}/stop")
def stop_session(pid: str, sid: str):
    chat.stop(sid)
    return {"ok": True}


@router.delete("/api/projects/{pid}/sessions/{sid}")
def delete_session(pid: str, sid: str):
    store.delete_session(pid, sid)
    return {"ok": True}
