"""The user's edits of tickets: a new one, its text and priority, a remark. Each edit is loaded, applied
(app/project/tickets.py), saved and committed in one step."""
from collections.abc import Callable

from ..core import store
from . import ticket_thread, tickets


def commit_edit(pid: str, what: str, fn: Callable[[dict], object]) -> dict:
    try:  # in one step: the user edits while the loop changes tickets
        store.mutate(pid, fn)
    except KeyError as e:
        raise ValueError(f"unknown ticket {e.args[0]}") from None
    store.git_commit(pid, what)
    return store.load(pid)


def _story(p: dict, feature: str) -> str:
    """The story a new ticket goes to: the given one, else the one in work."""
    features = (p.get("plan") or {}).get("features") or []
    if feature:
        if feature not in [s["id"] for s in features]:
            raise ValueError(f"unknown story {feature}")
        return feature
    active = [s["id"] for s in features if s["status"] == "active"]
    if not active:
        raise ValueError("no story is in work: pick the story for the ticket")
    return str(active[0])


def add_ticket(pid: str, title: str, kind: str = "task", description: str = "", feature: str = "",
               acceptance: list[str] | None = None) -> dict:
    if not title.strip():
        raise ValueError("a ticket needs a title")
    return commit_edit(pid, f"ticket added: {title.strip()[:60]}", lambda p: tickets.add(
        p, _story(p, feature), title, kind, description, acceptance, by="user", priority="A"))


def edit_ticket(pid: str, tid: str, title: str | None = None, description: str | None = None,
                acceptance: list[str] | None = None, priority: str | None = None) -> dict:
    return commit_edit(pid, f"{tid} edited",
                       lambda p: tickets.edit(p, tid, "user", title, description, acceptance, priority))


def comment(pid: str, tid: str, text: str) -> dict:
    out = commit_edit(pid, f"comment on {tid}", lambda p: ticket_thread.comment(p, tid, "user", text))
    store.emit(pid, "comment", f"{tid} · you: {text.strip()[:300]}")
    return out
