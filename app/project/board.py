"""The user's edits of tickets from the board: new tickets and sub-tasks, editing a ticket, moving it in the tree,
and links and comments. Each edit is loaded, applied (app/project/tickets.py), saved and
committed in one step."""
from collections.abc import Callable

from ..core import store
from . import tickets


def commit_edit(pid: str, what: str, fn: Callable[[dict], object]) -> dict:
    try:  # in one step: the board is used while lanes change tickets
        store.mutate(pid, fn)
    except KeyError as e:
        raise ValueError(f"unknown ticket {e.args[0]}") from None
    store.git_commit(pid, what)
    return store.load(pid)


def _feature_for(p: dict, parent: str, feature: str) -> str:
    """A sub-task lives in its parent's feature; a new top-level ticket in the given one, else the active one."""
    if parent:
        t = tickets.get(p, parent)
        if t is None:
            raise ValueError(f"unknown ticket {parent}")
        return t["feature"]
    known = [s["id"] for s in (p.get("plan") or {}).get("features") or []]
    if feature:
        if feature not in known:
            raise ValueError(f"unknown feature {feature}")
        return feature
    active = [s["id"] for s in (p.get("plan") or {}).get("features") or [] if s["status"] == "active"]
    if not active:
        raise ValueError("no active feature: pick the feature for the ticket")
    return active[0]


def add_ticket(pid: str, title: str, kind: str = "task", description: str = "", parent: str = "",
               feature: str = "") -> dict:
    if not title.strip():
        raise ValueError("a ticket needs a title")

    def go(p: dict) -> None:
        t = tickets.add(p, _feature_for(p, parent, feature), title, kind, description, by="user", parent=parent)
        tickets.set_status(p, t["id"], "ready", "user", f"created under {parent}" if parent else "created")
        tickets.refresh(p, t["feature"])
    return commit_edit(pid, f"ticket added: {title.strip()[:60]}", go)


def edit_ticket(pid: str, tid: str, title: str | None = None, description: str | None = None,
                acceptance: list[str] | None = None, kind: str | None = None, story: str | None = None) -> dict:
    return commit_edit(pid, f"{tid} edited",
                       lambda p: tickets.edit(p, tid, "user", title, description, acceptance, kind, story))


def set_parent(pid: str, tid: str, parent: str) -> dict:
    return commit_edit(pid, f"{tid} moved under {parent or 'the top level'}",
                 lambda p: tickets.set_parent(p, tid, parent, "user"))


def set_depends(pid: str, tid: str, depends_on: list[str]) -> dict:
    """The ticket's direct dependencies (indirect ones are dropped, cycles refused)."""
    def go(p: dict) -> None:
        t = tickets.set_depends(p, tid, depends_on, "user")
        tickets.refresh(p, t["feature"])
    return commit_edit(pid, f"{tid} depends on {', '.join(depends_on) or 'nothing'}", go)


def set_priority(pid: str, tid: str, priority: str) -> dict:
    return commit_edit(pid, f"{tid} priority {priority}", lambda p: tickets.set_priority(p, tid, priority, "user"))


def link(pid: str, tid: str, kind: str, other: str) -> dict:
    return commit_edit(pid, f"{tid} {kind} {other}", lambda p: tickets.link(p, tid, kind, other))


def unlink(pid: str, tid: str, kind: str, other: str) -> dict:
    return commit_edit(pid, f"{tid} no longer {kind} {other}", lambda p: tickets.unlink(p, tid, kind, other))


def comment(pid: str, tid: str, text: str) -> dict:
    out = commit_edit(pid, f"comment on {tid}", lambda p: tickets.comment(p, tid, "user", text))
    store.emit(pid, "comment", f"{tid} · you: {text.strip()[:300]}")
    return out
