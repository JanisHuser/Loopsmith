"""The tools agents use to work with a ticket: read_task, read_comments, write_comment.

Agents never get a ticket pasted into their prompt; their task names the ticket (tickets.pointer) and they read it
here. Everything they say about it goes into its comment thread, which the user sees in the ticket drawer.

A worker writes a short status update to its ticket every WORKER_STATUS_MINUTES: a StatusClock remembers when it
last wrote on the ticket, and the agent loop (runtime.loop's `remind`) asks it to write one when that is too long
ago.
"""
import time
from collections.abc import Callable

from ..core import store
from ..project import ticket_thread, tickets

NAMES = ["read_task", "read_comments", "write_comment"]
STATUS_DUE = ("STATUS UPDATE DUE: {n} minute(s) have passed since your last comment on {tid}. Call write_comment now "
              "with a short status update for the team (what is done, what you are working on, what comes next), "
              "then go on with your work.")


class StatusClock:
    """When the worker last wrote on its ticket; a status update is due every `minutes` (0 = never)."""

    def __init__(self, minutes: float, now: Callable[[], float] = time.monotonic):
        self.minutes = minutes
        self.now = now
        self.last = now()

    def touch(self) -> None:
        self.last = self.now()

    def due(self) -> bool:
        return self.minutes > 0 and self.now() - self.last >= self.minutes * 60

    def reminder(self, tid: str) -> Callable[[], str | None]:
        """For runtime.loop(remind=...): the reminder text when an update is due (asked once per period)."""
        def remind() -> str | None:
            if not self.due():
                return None
            self.touch()
            return STATUS_DUE.format(n=f"{self.minutes:g}", tid=tid)
        return remind


def hooks(pid: str, role: str, tid: str, clock: StatusClock | None = None) -> dict[str, Callable[..., str]]:
    """Hooks for an agent bound to ticket `tid`. It reads any ticket of the project, it writes only on its own.
    `clock`: the worker's status clock, reset by every comment it writes."""
    def _find(ticket: str) -> tuple[dict, dict | None]:
        p = store.load(pid)
        return p, tickets.get(p, (ticket or "").strip().upper() or tid)

    def read_task(ticket: str = "") -> str:
        p, t = _find(ticket)
        return ticket_thread.brief(t, p) if t else f"error: no ticket {ticket!r}"

    def read_comments(ticket: str = "") -> str:
        _, t = _find(ticket)
        return ticket_thread.thread_text(t) if t else f"error: no ticket {ticket!r}"

    def write_comment(text: str) -> str:
        try:  # in one step: a lane that saved its own copy took another lane's ticket transition back
            c = store.mutate(pid, lambda p: ticket_thread.comment(p, tid, role, str(text)))
        except (KeyError, ValueError) as e:
            return f"error: {e}"
        if clock is not None:
            clock.touch()
        store.emit(pid, "comment", f"{tid} · {role}: {c['text'][:300]}")
        return f"comment {c['id']} added to {tid}"

    return {"read_task": read_task, "read_comments": read_comments, "write_comment": write_comment}
