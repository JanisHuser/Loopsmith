"""Persistent chat sessions, stored in the repo under .loopsmith/sessions/.

Modes:
  requirements – interview the user and maintain the requirements spec through tools
  ask          – read-only Q&A about the code, plan and status
  build        – interactive coding with the builder's tools (acceptance files stay locked)
  mockup       – design UI mockups (HTML screens in docs/mockups/) and revise them from the user's markups
  implementation – progress reports of a running build loop (app/conversations/implementation.py); the user can
                   ask about them

Messages are never refused for being early. A message sent while the conversation is still answering, or while the
build loop runs (which holds the model and the workspace), waits in the session's `queue` and is sent on its own when
that ends: after the turn, or when the loop finishes (runner.on_finish). The Implementation conversation only waits for
its own turn. A requirements message sent while the loop runs becomes a change request (loop/changes.py) instead, so
the running loop folds it in at its next feature or QA round rather than after the whole run.
"""
import threading
import time
import traceback
import uuid

from ..agents import chat as agent
from ..agents.runtime import loop
from ..core import store
from ..loop import changes, runner
from . import implementation

MODES = ("requirements", "ask", "build", implementation.MODE, "mockup")

_running: dict[str, threading.Event] = {}
_lock = implementation.lock  # one lock for everything that saves a session while a turn may be running

WAIT = {"busy": "after the current answer", "loop": "when the build loop finishes"}


def _hold(pid: str, s: dict) -> str | None:
    """Why a message to this session has to wait now ('busy' | 'loop'), or None when it can go."""
    if s["id"] in _running:
        return "busy"
    if s["mode"] != implementation.MODE and runner.is_running(pid):
        return "loop"
    return None


def _save(pid: str, s: dict) -> None:
    """Save a session a turn holds in memory without losing what was queued on disk meanwhile."""
    with _lock:
        try:
            s["queue"] = store.load_session(pid, s["id"]).get("queue", [])
        except FileNotFoundError:
            return  # deleted while answering
        store.save_session(pid, s)


def send(pid: str, sid: str, text: str) -> dict:
    """Send a message, or queue it when the session or the loop is busy. Returns {"queued", "reason", ...}."""
    text = text.strip()
    if not text:
        raise ValueError("the message is empty")
    with _lock:
        s = store.load_session(pid, sid)
        if s["mode"] == "requirements" and runner.is_running(pid) and sid not in _running:
            return _to_change_queue(pid, s, text)
        reason = _hold(pid, s)
        if reason:
            entry = {"id": uuid.uuid4().hex[:8], "text": text, "created": round(time.time(), 1), "reason": reason}
            s.setdefault("queue", []).append(entry)
            s["closed"] = False
            store.save_session(pid, s)
            store.emit(pid, "chat_queued", f"Queued {WAIT[reason]}", session=sid)
            return {"queued": True, "reason": reason, "wait": WAIT[reason], "id": entry["id"]}
        _start(pid, s, [text])
    return {"queued": False}


def _to_change_queue(pid: str, s: dict, text: str) -> dict:
    """A requirements message while the loop runs: queued as a change request, answered right here."""
    cr = changes.request(pid, text)
    s["messages"].append({"role": "user", "content": text})
    s["messages"].append({"role": "assistant", "content": (
        f"The build loop is running, so I queued this as change request **{cr['id']}**. The loop applies it at its "
        "next feature start or QA round: the Realist folds it into the user stories and requirements, and new work "
        "gets its own tests and feature. You can cancel it under 'Request a change' on the Requirements tab while it "
        "is pending.")})
    s["closed"] = False
    s["needs_input"] = False
    store.save_session(pid, s)
    store.emit(pid, "chat_queued", f"Queued as {cr['id']}", session=s["id"])
    return {"queued": True, "reason": "change", "change": cr["id"]}


def _start(pid: str, s: dict, texts: list[str]) -> None:
    """Add the user's message(s) and start the assistant's turn (caller holds _lock)."""
    for t in texts:
        s["messages"].append({"role": "user", "content": t})
    s["busy"] = True
    s["closed"] = False  # writing to a finished chat reopens it
    s["needs_input"] = True  # until the assistant's turn says otherwise
    store.save_session(pid, s)
    ev = threading.Event()
    _running[s["id"]] = ev
    threading.Thread(target=_turn, args=(pid, s["id"], ev), daemon=True).start()


def cancel_queued(pid: str, sid: str, qid: str) -> None:
    with _lock:
        s = store.load_session(pid, sid)
        queue = s.get("queue", [])
        if not any(q["id"] == qid for q in queue):
            raise ValueError("that message is no longer queued; it was sent or cancelled")
        s["queue"] = [q for q in queue if q["id"] != qid]
        store.save_session(pid, s)


def drain(pid: str, sid: str) -> bool:
    """Send what waits in a session's queue, as one turn, if nothing holds it any more. True when a turn started."""
    with _lock:
        try:
            s = store.load_session(pid, sid)
        except (FileNotFoundError, ValueError):
            return False
        if not s.get("queue") or s["id"] in _running:
            return False
        if s["mode"] == "requirements" and runner.is_running(pid):
            queue, s["queue"] = s["queue"], []
            for q in queue:  # written while it answered, and the loop is still running: change requests
                _to_change_queue(pid, s, q["text"])
            return False
        if _hold(pid, s):
            return False
        texts = [q["text"] for q in s["queue"]]
        s["queue"] = []
        _start(pid, s, texts)
    store.emit(pid, "chat_dequeued", f"Sent {len(texts)} queued message(s)", session=sid)
    return True


def drain_project(pid: str) -> None:
    """Send every conversation's queued messages (the loop finished, or the server started)."""
    try:
        rows = store.list_sessions(pid, set(_running))
    except (OSError, ValueError, KeyError):
        return
    for row in rows:
        if row.get("queued"):
            drain(pid, row["id"])


runner.on_finish(drain_project)


def find_mockup_session(pid: str, name: str) -> dict | None:
    """The newest open conversation bound to this mockup."""
    for row in store.list_sessions(pid, set(_running)):
        if row["mode"] == "mockup" and row["status"] != "done":
            s = store.load_session(pid, row["id"])
            if s.get("mockup") == name:
                return s
    return None


def mockup_session(pid: str, name: str) -> dict:
    """The open mockup conversation for a mockup, or a new one bound to it."""
    found = find_mockup_session(pid, name)
    if found:
        return found
    s = store.create_session(pid, "mockup", f"Mockup: {name}")
    s["mockup"] = name
    store.save_session(pid, s)
    return s


def stop(sid: str):
    if sid in _running:
        _running[sid].set()


def _turn(pid: str, sid: str, ev: threading.Event):
    s = store.load_session(pid, sid)
    turn = {"needs_input": True}
    try:
        p = store.load(pid)
        system = agent.system(s["mode"])
        messages = [{"role": "system", "content": f"{system}\n\n=== CURRENT PROJECT STATE ===\n{agent.context(p)}"}]
        messages += s["messages"]

        def persist():
            s["messages"] = messages[1:]
            _save(pid, s)

        res = loop(pid, f"chat-{s['mode']}", messages, agent.toolbox(pid, s["mode"], sid, turn), mode="chat",
                   max_steps=40, should_stop=ev.is_set, meter={"session": sid}, on_step=persist,
                   tag={"session": sid})
        if not res["ok"]:
            turn["needs_input"] = True  # a stopped turn always needs a look
            messages.append({"role": "assistant", "content": f"_(stopped: {res['result']})_"})
        s["messages"] = messages[1:]
        if s["title"].endswith(" chat") and s["messages"]:
            first = next((m["content"] for m in s["messages"] if m["role"] == "user"), "")
            s["title"] = first[:60] or s["title"]
    except Exception as e:
        turn["needs_input"] = True
        s["messages"].append({"role": "assistant", "content": f"**Error:** {e}"})
        store.emit(pid, "error", f"chat: {e}\n{traceback.format_exc()[-1500:]}", session=sid)
    finally:
        s["busy"] = False
        s["needs_input"] = turn["needs_input"]
        if turn.get("mockup") and not s.get("mockup"):
            s["mockup"] = turn["mockup"]
        with _lock:  # progress posted during the turn goes after it, not lost under its save
            implementation.flush(s)
            _save(pid, s)
            _running.pop(sid, None)
        store.git_commit(pid, f"session {s['mode']}: {s['title'][:50]}")
        store.emit(pid, "chat_done", "", session=sid)
        drain(pid, sid)  # messages written while it answered
