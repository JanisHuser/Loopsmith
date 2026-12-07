"""The tools agents use to work with a ticket: read_task, read_comments, write_comment.

Agents never get a ticket pasted into their prompt; their task names the ticket (tickets.pointer) and they read it
here. Everything they say about it goes into its comment thread, which the user sees in the ticket drawer.
"""
from collections.abc import Callable

from ..core import store
from ..project import tickets

NAMES = ["read_task", "read_comments", "write_comment", "update_status"]


def hooks(pid: str, role: str, tid: str) -> dict[str, Callable[..., str]]:
    """Hooks for an agent bound to ticket `tid`. It reads any ticket of the project, it writes only on its own."""
    def _find(ticket: str) -> tuple[dict, dict | None]:
        p = store.load(pid)
        return p, tickets.get(p, (ticket or "").strip().upper() or tid)

    def read_task(ticket: str = "") -> str:
        p, t = _find(ticket)
        return tickets.brief(t, p) if t else f"error: no ticket {ticket!r}"

    def read_comments(ticket: str = "") -> str:
        _, t = _find(ticket)
        return tickets.thread_text(t) if t else f"error: no ticket {ticket!r}"

    def write_comment(text: str) -> str:
        p = store.load(pid)
        try:
            c = tickets.comment(p, tid, role, str(text))
        except (KeyError, ValueError) as e:
            return f"error: {e}"
        store.save(p)
        store.emit(pid, "comment", f"{tid} · {role}: {c['text'][:300]}")
        return f"comment {c['id']} added to {tid}"

    def update_status(status: str, comment: str = "") -> str:
        """Update the status of the current ticket."""
        try:
            result = tickets.update_status(tid, status, comment)
            if result:
                return f"status updated to {status}"
            else:
                return "error: failed to update status"
        except Exception as e:
            return f"error: {e}"

    return {"read_task": read_task, "read_comments": read_comments, "write_comment": write_comment,
            "update_status": update_status}
