"""Persistent chats, stored in the repo under .loopsmith/sessions/. Every turn is a chat item in the work queue
(app/loop/workqueue.py): chats go before loop tasks, and a chat that writes to the project waits while the project's
loop task runs.

Modes:
  requirements – interview the user and maintain the requirements spec through tools
  ask          – read-only Q&A about the code, plan and status
  build        – interactive coding with the builder's tools (acceptance files stay locked)
  mockup       – design UI mockups (HTML screens in docs/mockups/) and revise them from the user's markups
  implementation – progress reports of a running build loop (app/chat/implementation.py); the user can ask about them

When the assistant needs input it calls ask_user: the turn ends, the questions are shown as a card (app/chat/
questions.py) and this chat is blocked until the user answers or skips the card. Other chats are not affected.
"""
import threading
import time
import traceback

from ..agents import chat as agent
from ..agents.runtime import loop
from ..core import store
from ..loop import workqueue
from . import implementation, questions

MODES = ("requirements", "ask", "build", implementation.MODE, "mockup")
READ_ONLY = ("ask", implementation.MODE)  # these run beside the project's loop task


def _item(sid: str) -> workqueue.Item | None:
    return workqueue.find(kind=workqueue.CHAT, session=sid)


def busy(sid: str) -> str | None:
    """'queued' or 'running' while this chat has a turn in the queue, else None."""
    item = _item(sid)
    return item.state if item else None


def busy_map() -> dict[str, str]:
    """Every chat with a turn in the queue: session id -> 'queued' | 'running'."""
    return {r["session"]: r["state"] for r in workqueue.snapshot() if r["kind"] == workqueue.CHAT}


def queue_note(sid: str) -> str:
    item = _item(sid)
    return workqueue.note(item) if item and item.state == "queued" else ""


def send(pid: str, sid: str, text: str) -> None:
    s = store.load_session(pid, sid)
    if busy(sid):
        raise RuntimeError("this chat is still answering")
    if s.get("question"):
        raise RuntimeError("this chat is waiting for the answers to its questions: answer or skip the card first")
    _enqueue(pid, s, {"role": "user", "content": text})


def answer(pid: str, sid: str, given: dict | None) -> None:
    """Answer the chat's open question card (`given`: question id -> answer; None = skip it) and go on."""
    s = store.load_session(pid, sid)
    card = s.get("question")
    if not card:
        raise RuntimeError("this chat has no open questions")
    if busy(sid):
        raise RuntimeError("this chat is still answering")
    replies = None if given is None else questions.answers(card["items"], given)
    msg = {"role": "user", "content": questions.message(card["items"], replies),
           "answers": {"items": card["items"], "given": replies, "skipped": replies is None}}
    s["question"] = None
    _enqueue(pid, s, msg)


def _enqueue(pid: str, s: dict, msg: dict) -> None:
    sid = s["id"]
    with implementation.lock:  # a progress post must not land between this load and save
        s = {**store.load_session(pid, sid), "question": s.get("question")}
        s["messages"].append(msg)
        s["closed"] = False  # writing to a finished chat reopens it
        s["needs_input"] = True  # until the assistant's turn says otherwise
        store.save_session(pid, s)

    def cancelled():  # stopped while it still waited in the queue
        with implementation.lock:
            cur = store.load_session(pid, sid)
            cur["messages"].append({"role": "assistant", "content": "_(stopped before it started)_"})
            store.save_session(pid, cur)
        store.emit(pid, "chat_done", "", session=sid)

    workqueue.submit(pid, workqueue.CHAT, f"chat “{s['title'][:40]}”", lambda ev: _turn(pid, sid, ev),
                     writes=s["mode"] not in READ_ONLY, session=sid, on_cancel=cancelled)


def find_mockup_session(pid: str, name: str) -> dict | None:
    """The newest open chat bound to this mockup."""
    for row in store.list_sessions(pid, busy_map()):
        if row["mode"] == "mockup" and row["status"] != "done":
            s = store.load_session(pid, row["id"])
            if s.get("mockup") == name:
                return s
    return None


def mockup_session(pid: str, name: str) -> dict:
    """The open mockup chat for a mockup, or a new one bound to it."""
    found = find_mockup_session(pid, name)
    if found:
        return found
    s = store.create_session(pid, "mockup", f"Mockup: {name}")
    s["mockup"] = name
    store.save_session(pid, s)
    return s


def stop(sid: str) -> None:
    item = _item(sid)
    if item:
        workqueue.cancel(item)


def _card(turn: dict) -> dict | None:
    items = turn.get("question")
    return {"items": items, "asked": round(time.time(), 1)} if items else None


def _turn(pid: str, sid: str, ev: threading.Event):
    with implementation.lock:  # posts from now on wait for this turn's save (implementation.post)
        s = store.load_session(pid, sid)
    turn: dict = {"needs_input": True}
    try:
        p = store.load(pid)
        system = agent.system(s["mode"])
        messages = [{"role": "system", "content": f"{system}\n\n=== CURRENT PROJECT STATE ===\n{agent.context(p)}"}]
        messages += [{k: v for k, v in m.items() if k != "answers"} for m in s["messages"]]

        def persist():
            s["messages"] = _keep_answers(s["messages"], messages[1:])
            store.save_session(pid, s)

        res = loop(pid, f"chat-{s['mode']}", messages, agent.toolbox(pid, s["mode"], turn), mode="chat",
                   max_steps=40, should_stop=ev.is_set, meter={"session": sid}, on_step=persist,
                   tag={"session": sid})
        if not res["ok"]:
            turn["needs_input"] = True  # a stopped turn always needs a look
            turn.pop("question", None)
            messages.append({"role": "assistant", "content": f"_(stopped: {res['result']})_"})
        s["messages"] = _keep_answers(s["messages"], messages[1:])
        if s["title"].endswith(" chat") and s["messages"]:
            first = next((m["content"] for m in s["messages"] if m["role"] == "user"), "")
            s["title"] = first[:60] or s["title"]
    except Exception as e:
        turn["needs_input"] = True
        turn.pop("question", None)
        s["messages"].append({"role": "assistant", "content": f"**Error:** {e}"})
        store.emit(pid, "error", f"chat: {e}\n{traceback.format_exc()[-1500:]}", session=sid)
    finally:
        s["question"] = _card(turn)
        s["needs_input"] = bool(turn["needs_input"] or s["question"])
        if turn.get("mockup") and not s.get("mockup"):
            s["mockup"] = turn["mockup"]
        with implementation.lock:  # progress posted during the turn goes after it, not lost under its save
            implementation.flush(s)
            store.save_session(pid, s)
        store.git_commit(pid, f"session {s['mode']}: {s['title'][:50]}")
        store.emit(pid, "chat_done", "", session=sid)


def _keep_answers(stored: list[dict], current: list[dict]) -> list[dict]:
    """The model sees answered cards as plain user messages; the stored chat keeps the card answers for the UI."""
    out = [dict(m) for m in current]
    for i, m in enumerate(stored[:len(out)]):
        if m.get("answers") and out[i].get("role") == "user":
            out[i]["answers"] = m["answers"]
    return out
