"""Starting the implementation from the requirements chat, and reporting on it in its own conversation.

start() launches the build loop (loop/pipeline.start_build, the same entry point as the Build button) and opens a chat
session of mode "implementation", titled "Implementation". While the loop runs, the events the pipeline already
emits (plan, features, builds, verification, Run phase, approvals, questions, errors) are turned into short
assistant messages in that session, so the user can follow along and reply there. Screenshots of the running app
(app/workspace/screenshots.py) appear inline as `![Screenshot](screenshots/<name>)`.
"""
import threading

from ..agents import chat as chat_agent
from ..core import store
from ..loop import pipeline, runner

MODE = chat_agent.IMPLEMENTATION
TITLE = "Implementation"
KEY = "implementation_session"  # project field: the session progress is posted to

lock = threading.RLock()  # guards a session's messages between progress posts and the chat turn's save
_pending: dict[str, list[dict]] = {}  # session id -> posts that arrived while that session's chat turn ran

INTRO = ("**Implementation started.** I'll post progress here as the loop moves on: the plan, each piece that is "
         "built, verification results and the Run phase, with a screenshot when the app is a web app. "
         "Ask me anything about the progress while it runs.")

_DONE = {"done": "Finished", "needs_attention": "Needs your attention", "stopped": "Stopped", "error": "Error"}


def start(pid: str, from_session: str | None = None) -> dict:
    """Start the build loop and open the Implementation conversation. RuntimeError when it cannot start.
    `from_session` is the requirements chat asking for it: its own (still running) turn does not block the start."""
    p = store.load(pid)
    if runner.is_running(pid):
        raise RuntimeError("a job is already running for this project; wait for it or stop it first")
    if not p.get("stories") and not p.get("requirements"):
        raise RuntimeError("there are no user stories or requirements yet; write them before implementing")
    s = store.create_session(pid, MODE, TITLE)
    s["messages"].append({"role": "assistant", "content": INTRO})
    store.save_session(pid, s)
    previous = p.get(KEY)
    store.update(pid, **{KEY: s["id"]})
    try:
        pipeline.start_build(pid, allow_session=from_session)
    except Exception:
        store.update(pid, **{KEY: previous})
        store.delete_session(pid, s["id"])
        raise
    store.emit(pid, "implementation", "Implementation started", session=s["id"])
    return s


def active(pid: str) -> str | None:
    """The open Implementation session progress goes to, if any."""
    sid = store.load(pid).get(KEY)
    if not sid:
        return None
    try:
        s = store.load_session(pid, sid)
    except (FileNotFoundError, ValueError):
        return None
    return None if s.get("closed") else sid


def post(pid: str, text: str, screenshot: str = "") -> bool:
    """Add a progress message to the active Implementation conversation. False when there is none."""
    sid = active(pid)
    if not sid:
        return False
    image = f"\n\n![Screenshot](screenshots/{screenshot})" if screenshot else ""
    msg = {"role": "assistant", "content": text + image}
    from . import chat  # chat imports this module
    with lock:
        if sid in chat._running:  # the chat turn saves its own copy of the messages: append after it finished
            _pending.setdefault(sid, []).append(msg)
        else:
            s = store.load_session(pid, sid)
            s["messages"].append(msg)
            store.save_session(pid, s)
    store.emit(pid, "implementation", text.split("\n", 1)[0][:200], session=sid)
    return True


def flush(s: dict) -> None:
    """Called by the chat turn before it saves `s`: adds the posts that arrived meanwhile."""
    with lock:
        s["messages"].extend(_pending.pop(s["id"], []))


def _first(text: str, n: int = 300) -> str:
    line = next((x.strip() for x in str(text).splitlines() if x.strip()), "")
    return line[:n] + ("…" if len(line) > n else "")


def describe(ev: dict) -> str | None:
    """The progress message for a pipeline event, or None when the event is not worth a message."""
    kind, text, role = ev.get("kind"), ev.get("text") or "", str(ev.get("role") or "")
    if kind == "plan":
        return f"**Plan ready.** {_first(text)}"
    if kind == "feature":
        return f"**Feature:** {_first(text)}"
    if kind == "summary" and role.split(":")[0] in ("builder", "fixer"):
        what = "Fixed" if role.startswith("fixer") else "Built"
        return f"**{what}** `{role.split(':', 1)[-1]}`: {_first(text)}"
    if kind == "verdict":
        return f"{'✅' if ev.get('passed') else '❌'} {_first(text)}"
    if kind == "iteration":
        return f"**Verification:** {_first(text)}"
    if kind == "gate" and ev.get("gate") == "run":
        out = f"**Run phase:** {_first(text)}"
        if ev.get("screenshot_note"):
            out += f"\n(no screenshot: {ev['screenshot_note']})"
        return out
    if kind == "phase" and (ev.get("status") in _DONE or text == "Stopped by user"):
        return f"**{_DONE.get(ev.get('status') or 'stopped')}:** {_first(text, 600)}"
    if kind == "approval" and ev.get("gate"):
        return f"**Waiting for you:** {_first(text)}. Approve or reject it on the Features tab."
    if kind == "clarification" and " answered: " not in text:
        return f"**Question from the team:** {_first(text, 600)}"
    if kind == "error":
        return f"**Error:** {_first(text)}"
    return None


def on_event(pid: str, ev: dict) -> None:
    """store listener: turn pipeline events into posts (only while an Implementation conversation is open)."""
    if ev.get("kind") == "implementation" or ev.get("session"):
        return  # our own posts, and chat events
    text = describe(ev)
    if text:
        post(pid, text, ev.get("screenshot") or "")


store.subscribe(on_event)
