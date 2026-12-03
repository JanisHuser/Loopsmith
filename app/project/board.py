"""The user's edits of tickets from the board: new tickets and sub-tasks, editing a ticket, moving it in the tree,
links and comments, and handing a ticket to a worker. Each edit is loaded, applied (app/tickets.py), saved and
committed in one step."""
from collections.abc import Callable

from ..loop import pipeline, sprints
from ..core import store
from . import tickets


def _edit(pid: str, what: str, fn: Callable[[dict], object]) -> dict:
    p = store.load(pid)
    try:
        fn(p)
    except KeyError as e:
        raise ValueError(f"unknown ticket {e.args[0]}") from None
    store.save(p)
    store.git_commit(pid, what)
    return store.load(pid)


def _sprint_for(p: dict, parent: str, sprint: str) -> str:
    """A sub-task lives in its parent's sprint; a new top-level ticket in the given one, else the active one."""
    if parent:
        t = tickets.get(p, parent)
        if t is None:
            raise ValueError(f"unknown ticket {parent}")
        return t["sprint"]
    known = [s["id"] for s in (p.get("plan") or {}).get("sprints") or []]
    if sprint:
        if sprint not in known:
            raise ValueError(f"unknown sprint {sprint}")
        return sprint
    active = [s["id"] for s in (p.get("plan") or {}).get("sprints") or [] if s["status"] == "active"]
    if not active:
        raise ValueError("no active sprint: pick the sprint for the ticket")
    return active[0]


def add_ticket(pid: str, title: str, kind: str = "task", description: str = "", parent: str = "",
               sprint: str = "") -> dict:
    if not title.strip():
        raise ValueError("a ticket needs a title")

    def go(p: dict) -> None:
        t = tickets.add(p, _sprint_for(p, parent, sprint), title, kind, description, by="user", parent=parent)
        tickets.set_status(p, t["id"], "ready", "user", f"created under {parent}" if parent else "created")
    return _edit(pid, f"ticket added: {title.strip()[:60]}", go)


def edit_ticket(pid: str, tid: str, title: str | None = None, description: str | None = None,
                acceptance: list[str] | None = None, kind: str | None = None) -> dict:
    return _edit(pid, f"{tid} edited",
                 lambda p: tickets.edit(p, tid, "user", title, description, acceptance, kind))


def set_parent(pid: str, tid: str, parent: str) -> dict:
    return _edit(pid, f"{tid} moved under {parent or 'the top level'}",
                 lambda p: tickets.set_parent(p, tid, parent, "user"))


def link(pid: str, tid: str, kind: str, other: str) -> dict:
    return _edit(pid, f"{tid} {kind} {other}", lambda p: tickets.link(p, tid, kind, other))


def unlink(pid: str, tid: str, kind: str, other: str) -> dict:
    return _edit(pid, f"{tid} no longer {kind} {other}", lambda p: tickets.unlink(p, tid, kind, other))


def comment(pid: str, tid: str, text: str) -> dict:
    out = _edit(pid, f"comment on {tid}", lambda p: tickets.comment(p, tid, "user", text))
    store.emit(pid, "comment", f"{tid} · you: {text.strip()[:300]}")
    return out


def give_to_worker(pid: str, tid: str, note: str = "") -> dict:
    """Start a worker on one ticket now, outside the sprint loop (app/sprints.py work_on). `note`: the user's
    instructions, posted as a comment the worker reads and answers."""
    from ..conversations import chat
    if pipeline.is_running(pid):
        raise RuntimeError("a job is already running for this project: stop it first")
    if chat._running:
        raise RuntimeError("a chat session is still answering; wait or stop it first")

    def go(p: dict) -> None:
        t = tickets.get(p, tid)
        if t is None:
            raise KeyError(tid)
        if not any(s["id"] == t["sprint"] for s in (p.get("plan") or {}).get("sprints") or []):
            raise ValueError(f"{tid} has no sprint in the plan: run the loop once to plan the project")
        if note.strip():
            tickets.comment(p, tid, "user", note)
        tickets.hand_over(p, tid, "worker-1")
    out = _edit(pid, f"{tid} given to the worker", go)
    store.emit(pid, "info", f"{tid} given to the worker by you" + (f": {note.strip()[:300]}" if note.strip() else ""))
    pipeline._launch(pid, sprints.work_on, tid)
    return out
