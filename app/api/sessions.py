"""Chats (app/chat/sessions.py): list, open, send, answer a question card, stop; uploaded files (app/chat/files.py)."""
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..agents import chat as chat_agents
from ..chat import files as chat_files
from ..chat import sessions as chat
from ..core import store
from .deps import guard

router = APIRouter()


class SessionIn(BaseModel):
    mode: str = "requirements"
    title: str = ""


class MessageIn(BaseModel):
    text: str = ""
    files: list[str] = []  # uploaded files linked to the message


class AnswerIn(BaseModel):
    answers: dict[str, Any] = {}  # question id -> text, or a list of options for a [many] question
    skip: bool = False


@router.get("/api/chat-agents")
def agents():
    """The agents a chat can address with @name."""
    return [{"name": a.handle, "mode": a.mode, "hint": a.does} for a in chat_agents.CHATS.values()]


@router.get("/api/projects/{pid}/sessions")
def sessions(pid: str):
    return store.list_sessions(pid, chat.busy_map())


@router.post("/api/projects/{pid}/sessions")
def new_session(pid: str, body: SessionIn):
    if body.mode not in chat.MODES:
        raise HTTPException(400, f"mode must be one of {chat.MODES}")
    return store.create_session(pid, body.mode, body.title or "New chat")


@router.get("/api/projects/{pid}/sessions/{sid}")
def get_session(pid: str, sid: str):
    s = guard(store.load_session, pid, sid)
    state = chat.busy(sid)
    s["busy"] = bool(state)
    s["status"] = store.session_status(s, state)
    s["queue_note"] = chat.queue_note(sid)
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
    return {"status": store.session_status(s, chat.busy(sid))}


@router.post("/api/projects/{pid}/sessions/{sid}/message")
def message(pid: str, sid: str, body: MessageIn):
    return {"ok": True, **guard(chat.send, pid, sid, body.text, body.files)}


@router.delete("/api/projects/{pid}/sessions/{sid}/queue/{qid}")
def cancel_queued(pid: str, sid: str, qid: str):
    guard(chat.cancel_queued, pid, sid, qid)
    return {"ok": True}


@router.post("/api/projects/{pid}/sessions/{sid}/answer")
def answer(pid: str, sid: str, body: AnswerIn):
    """Answer the chat's question card (or skip it); the chat goes on."""
    guard(chat.answer, pid, sid, None if body.skip else body.answers)
    return {"ok": True}


@router.post("/api/projects/{pid}/sessions/{sid}/stop")
def stop_session(pid: str, sid: str):
    chat.stop(sid)
    return {"ok": True}


@router.delete("/api/projects/{pid}/sessions/{sid}")
def delete_session(pid: str, sid: str):
    return {"ok": True, **guard(chat.delete, pid, sid)}


# --------------------------------------------------------------------------- uploaded files (one pool per project)
@router.get("/api/projects/{pid}/chat-files")
def list_files(pid: str):
    return chat_files.list_(pid)


@router.post("/api/projects/{pid}/chat-files")
async def upload_file(pid: str, name: str, request: Request):
    """The request body is the file's raw bytes; any kind of file is accepted."""
    data = await request.body()
    return guard(chat_files.save, pid, name, data)


@router.get("/api/projects/{pid}/chat-files/{name}")
def download_file(pid: str, name: str):
    f = guard(chat_files.path, pid, name)
    return FileResponse(f, filename=f.name)
