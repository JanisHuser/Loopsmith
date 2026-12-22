"""Persistent chats, stored in the repo under .loopsmith/sessions/. Every turn is a chat item in the work queue
(app/loop/workqueue.py): chats go before loop tasks, and a chat that writes to the project waits while the project's
loop task runs.

Modes, one per agent the user can address with @name (agents/chat.py AGENTS):
  requirements – @thinker: interview the user and maintain the requirements spec through tools
  ask          – @analyst: read-only Q&A about the code, plan and status
  build        – @builder: interactive coding with the builder's tools (acceptance files stay locked)
  mockup       – @designer: design UI mockups (HTML screens in docs/mockups/) and revise them from the user's markups
  implementation – @reporter: progress reports of a running build loop (app/chat/implementation.py)
  requirement-files – @requirements: writes the requirements as files, a folder per story (docs/requirements/)
  systems      – @architect: writes the system files (docs/architecture/)

A chat's `mode` is the agent that answers. A message that @mentions an agent hands the chat to that agent before
its turn; the agent keeps answering until another one is addressed. Assistant messages carry the `agent` that wrote
them.

Messages are never refused for being early. A message sent while the chat still has a turn in the queue (queued or
answering) waits in the session's `queue`, saved with the session, and is sent on its own when that turn ends; on a
server start, or when a loop job ends, waiting messages are sent too. A requirements message sent while the loop runs
becomes a change request (loop/changes.py) instead, so the running loop folds it in at its next feature or QA round.

When the assistant needs input it calls ask_user: the turn ends, the questions are shown as a card (app/chat/
questions.py) and this chat is blocked until the user answers or skips the card. Messages typed meanwhile wait in the
queue and go with the answers. Other chats are not affected.

Messages may link files the user uploaded (app/chat/files.py: one pool per project in .loopsmith/sessions/files/,
linked by attaching them or by writing #name); the model sees them as a note after the message's text.
"""
import threading
import time
import traceback
import uuid

from ..agents import authors, chat as agent
from ..agents.runtime import loop
from ..core import livecalls, store
from ..loop import changes, runner, workqueue
from ..workspace import history
from . import files as attachments, implementation, questions, realist_review

MODES = ("requirements", "realist", "ask", "build", implementation.MODE, "mockup", "honeypot",
         authors.RequirementsChat.mode, authors.ArchitectChat.mode)
REQ_MODES = ("requirements", "realist")  # they edit stories and requirements: change requests while the loop runs
READ_ONLY = ("ask", implementation.MODE)  # these run beside the project's loop task
WAIT = {"busy": "after the current answer", "question": "with your answers to the questions"}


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


def _user(text: str, files: list[dict] | None = None) -> dict:
    return {"role": "user", "content": text, **({"files": files} if files else {})}


def _queued(q: dict) -> dict:
    return _user(q["text"], q.get("files"))


def send(pid: str, sid: str, text: str, files: list[str] | None = None) -> dict:
    """Send a message, or keep it in the chat's queue while the chat is busy or a question card is open. `files`:
    names of uploaded files (app/chat/files.py) linked to the message; files named as @name in the text are linked too.
    Returns {"queued": bool, "reason", "wait", ...}."""
    text = text.strip()
    attached = attachments.attach(pid, files or [], text)
    if not text and not attached:
        raise ValueError("the message is empty")
    target = agent.addressed(text)
    with implementation.lock:
        s = store.load_session(pid, sid)
        state = busy(sid)
        reason = "busy" if state else "question" if s.get("question") else None
        if target and not reason:
            s["mode"] = target
        if s["mode"] in REQ_MODES and runner.is_running(pid) and not state:
            return _to_change_queue(pid, s, text, attached)
        if reason:
            entry = {"id": uuid.uuid4().hex[:8], "text": text, "created": round(time.time(), 1), "reason": reason}
            if attached:
                entry["files"] = attached
            if target:
                entry["mode"] = target  # handed over when the queued message is sent
            s.setdefault("queue", []).append(entry)
            s["closed"] = False
            store.save_session(pid, s)
            store.emit(pid, "chat_queued", f"Queued {WAIT[reason]}", session=sid)
            return {"queued": True, "reason": reason, "wait": WAIT[reason], "id": entry["id"]}
        _enqueue(pid, s, [_user(text, attached)])
    return {"queued": False}


def _to_change_queue(pid: str, s: dict, text: str, files: list[dict] | None = None) -> dict:
    """A requirements message while the loop runs: queued as a change request, answered right here."""
    paths = "".join(f"\n- attached: {attachments.FILES}/{f['name']}" for f in files or [])
    cr = changes.request(pid, (text + paths).strip())
    s["messages"].append(_user(text, files))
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


def answer(pid: str, sid: str, given: dict | None) -> None:
    """Answer the chat's open question card (`given`: question id -> answer; None = skip it) and go on. Messages
    the user typed while the card was open go along in the same turn."""
    with implementation.lock:
        s = store.load_session(pid, sid)
        card = s.get("question")
        if not card:
            raise RuntimeError("this chat has no open questions")
        if busy(sid):
            raise RuntimeError("this chat is still answering")
        replies = None if given is None else questions.answers(card["items"], given)
        realist_review.answered(pid, card, replies)
        msgs = [{"role": "user", "content": questions.message(card["items"], replies),
                 "answers": {"items": card["items"], "given": replies, "skipped": replies is None}}]
        msgs += [_queued(q) for q in s.get("queue") or []]
        _hand_over(s, s.get("queue") or [])
        s["queue"] = []
        s["question"] = None
        _enqueue(pid, s, msgs)


def _hand_over(s: dict, queue: list[dict]) -> None:
    """Queued messages that addressed an agent: the last one named answers them."""
    named = [q["mode"] for q in queue if q.get("mode") in MODES]
    if named:
        s["mode"] = named[-1]


def cancel_queued(pid: str, sid: str, qid: str) -> None:
    with implementation.lock:
        s = store.load_session(pid, sid)
        queue = s.get("queue", [])
        if not any(q["id"] == qid for q in queue):
            raise ValueError("that message is no longer queued; it was sent or cancelled")
        s["queue"] = [q for q in queue if q["id"] != qid]
        store.save_session(pid, s)


def _enqueue(pid: str, s: dict, msgs: list[dict]) -> None:
    """Add the user's message(s) and queue the assistant's turn (caller holds implementation.lock)."""
    sid = s["id"]
    s["messages"].extend(msgs)
    s["closed"] = False  # writing to a finished chat reopens it
    s["needs_input"] = True  # until the assistant's turn says otherwise
    store.save_session(pid, s)

    def cancelled():  # stopped while it still waited in the queue
        with implementation.lock:
            cur = store.load_session(pid, sid)
            cur["messages"].append({"role": "assistant", "content": "_(stopped before it started)_"})
            store.save_session(pid, cur)
        store.emit(pid, "chat_done", "", session=sid)

    def after() -> None:  # messages written while it answered
        drain(pid, sid)

    workqueue.submit(pid, workqueue.CHAT, f"chat “{s['title'][:40]}”", lambda ev: _turn(pid, sid, ev),
                     writes=s["mode"] not in READ_ONLY, session=sid, on_cancel=cancelled, on_done=after)


def drain(pid: str, sid: str) -> bool:
    """Send what waits in a chat's queue, as one turn, if nothing holds it any more. True when a turn started."""
    with implementation.lock:
        try:
            s = store.load_session(pid, sid)
        except (FileNotFoundError, ValueError):
            return False
        if not s.get("queue") or busy(sid) or s.get("question"):
            return False  # an open card takes the waiting messages along with its answers
        queue, s["queue"] = s["queue"], []
        _hand_over(s, queue)
        if s["mode"] in REQ_MODES and runner.is_running(pid):
            for q in queue:  # written while it answered, and the loop is still running: change requests
                _to_change_queue(pid, s, q["text"], q.get("files"))
            return False
        _enqueue(pid, s, [_queued(q) for q in queue])
    store.emit(pid, "chat_dequeued", f"Sent {len(queue)} queued message(s)", session=sid)
    return True


def drain_project(pid: str) -> None:
    """Send every chat's queued messages (a loop job ended, or the server started)."""
    try:
        rows = store.list_sessions(pid, busy_map())
    except (OSError, ValueError, KeyError):
        return
    for row in rows:
        if row.get("queued"):
            drain(pid, row["id"])


runner.on_finish(drain_project)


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


def delete(pid: str, sid: str) -> dict:
    """Delete a chat everywhere Loopsmith keeps it: its file, its events, its usage link, the Debug page's calls and
    the project's git history (app/workspace/history.py). Refused while the chat answers or project work runs, since
    the history is rewritten. Returns {"history": "purged" | "kept", "note"}."""
    s = store.load_session(pid, sid)  # FileNotFoundError: no such chat
    item = _item(sid)
    if item and item.state == "running":
        raise RuntimeError("this chat is still answering; stop it first")
    if item:
        workqueue.cancel(item)  # waiting in the queue: it never starts
    others = [r for r in workqueue.snapshot(pid) if r["state"] == "running"]
    if others:
        raise RuntimeError(f"{others[0]['label']} is running in this project; deleting a chat rewrites the "
                           "project's git history, so wait for it or stop it first")
    with store.repo_lock:  # no other commit while the history is rewritten
        store.delete_session(pid, sid)
        note = history.purge(store.workspace(pid), store.session_path(sid), subjects=_subjects(s))
    livecalls.forget_session(sid)
    store.emit(pid, "info", "A chat was deleted" + (f"; it stays in the git history: {note}" if note else ""))
    return {"history": "kept" if note else "purged", "note": note}


def _subjects(s: dict) -> dict[str, str]:
    """The commit subjects that quote this chat's title (store.git_commit calls in _turn and store.set_session),
    renamed so the title leaves the history with the chat. Any agent may have answered, so every mode is covered."""
    short = s["title"][:50]
    out: dict[str, str] = {}
    for mode in MODES:
        gone = f"session {mode}: (deleted chat)"
        out |= {f"session {mode}: {short}": gone, f"session {mode}: done — {short}": gone,
                f"session {mode}: reopened — {short}": gone}
    return out


def stop(sid: str) -> None:
    item = _item(sid)
    if item:
        workqueue.cancel(item)


def _card(turn: dict) -> dict | None:
    items = turn.get("question")
    return {"items": items, "asked": round(time.time(), 1)} if items else None


def _save(pid: str, s: dict) -> None:
    """Save a session a turn holds in memory without losing what was queued on disk meanwhile."""
    with implementation.lock:
        try:
            s["queue"] = store.load_session(pid, s["id"]).get("queue", [])
        except FileNotFoundError:
            return  # deleted while answering
        store.save_session(pid, s)


def _turn(pid: str, sid: str, ev: threading.Event):
    with implementation.lock:  # posts from now on wait for this turn's save (implementation.post)
        s = store.load_session(pid, sid)
    turn: dict = {"needs_input": True, "session": sid}
    try:
        who = agent.CHATS[s["mode"]](pid, turn)
        messages = [{"role": "system", "content": f"{who.system()}\n\n=== CURRENT PROJECT STATE ===\n{who.task()}"}]
        messages += [_for_model(pid, m) for m in s["messages"]]
        start, name = len(s["messages"]), who.handle

        def persist():
            s["messages"] = _tag(_keep_answers(s["messages"], messages[1:]), start, name)
            _save(pid, s)

        res = loop(pid, who.role, messages, who.toolbox, mode="chat",
                   max_steps=40, should_stop=ev.is_set, meter={"session": sid}, on_step=persist,
                   tag={"session": sid})
        if not res["ok"]:
            turn["needs_input"] = True  # a stopped turn always needs a look
            turn.pop("question", None)
            messages.append({"role": "assistant", "content": f"_(stopped: {res['result']})_"})
        s["messages"] = _tag(_keep_answers(s["messages"], messages[1:]), start, name)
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
            _save(pid, s)
        store.git_commit(pid, f"session {s['mode']}: {s['title'][:50]}")
        store.emit(pid, "chat_done", "", session=sid)
        # messages written while it answered are sent by the queue item's on_done (drain), once it left the queue


def _for_model(pid: str, m: dict) -> dict:
    """A stored message as the model sees it: answered cards are plain user messages, attached files a note."""
    out = {k: v for k, v in m.items() if k not in ("answers", "files", "agent")}
    if m.get("files"):
        out["content"] = (m.get("content") or "") + attachments.note(pid, m["files"])
    return out


def _keep_answers(stored: list[dict], current: list[dict]) -> list[dict]:
    """The model sees answered cards and attached files as plain user messages (_for_model); the stored chat keeps
    them as they were sent, for the UI."""
    out = [dict(m) for m in current]
    for i, m in enumerate(stored[:len(out)]):
        if (m.get("answers") or m.get("files")) and out[i].get("role") == "user":
            out[i] = dict(m)
        elif m.get("agent") and out[i].get("role") == m.get("role"):
            out[i]["agent"] = m["agent"]
    return out


def _tag(messages: list[dict], start: int, name: str) -> list[dict]:
    """Mark the assistant messages of this turn (from `start` on) with the agent that wrote them."""
    for m in messages[start:]:
        if m.get("role") == "assistant":
            m.setdefault("agent", name)
    return messages
