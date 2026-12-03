"""Persistent chat sessions, stored in the repo under .loopsmith/sessions/.

Modes:
  requirements – interview the user and maintain the requirements spec through tools
  ask          – read-only Q&A about the code, plan and status
  build        – interactive coding with the builder's tools (acceptance files stay locked)
  mockup       – design UI mockups (HTML screens in docs/mockups/) and revise them from the user's markups
  implementation – progress reports of a running build loop (app/conversations/implementation.py); the user can
                   ask about them
"""
import threading
import traceback

from ..agents import chat as agent
from ..agents.runtime import loop
from ..core import store
from ..loop import runner
from . import implementation

MODES = ("requirements", "ask", "build", implementation.MODE, "mockup")

_running: dict[str, threading.Event] = {}


def send(pid: str, sid: str, text: str) -> None:
    if sid in _running:
        raise RuntimeError("this session is still answering")
    s = store.load_session(pid, sid)
    if runner.is_running(pid) and s["mode"] != implementation.MODE:
        raise RuntimeError("the build loop is running; stop it or wait before chatting")
    s["messages"].append({"role": "user", "content": text})
    s["busy"] = True
    s["closed"] = False  # writing to a finished chat reopens it
    s["needs_input"] = True  # until the assistant's turn says otherwise
    store.save_session(pid, s)
    ev = threading.Event()
    _running[sid] = ev
    threading.Thread(target=_turn, args=(pid, sid, ev), daemon=True).start()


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
            store.save_session(pid, s)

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
        with implementation.lock:  # progress posted during the turn goes after it, not lost under its save
            implementation.flush(s)
            store.save_session(pid, s)
            _running.pop(sid, None)
        store.git_commit(pid, f"session {s['mode']}: {s['title'][:50]}")
        store.emit(pid, "chat_done", "", session=sid)
