"""A ticket's states and the one table that says which may follow which. Every change goes through `check`: a change
the table does not hold raises instead of leaving a ticket somewhere no rule takes it out of. Also how the tickets of a
project are found."""
import time

# from -> the states it may go to, and what takes it there
TRANSITIONS: dict[str, frozenset[str]] = {
    # taken by a worker; a question to the user; ended with its story or cancelled; what it was for passes after all
    "ready": frozenset({"in_progress", "blocked", "failed", "cancelled", "done"}),
    # finished; a run that did not finish or was stopped; a question to the user; out of attempts
    "in_progress": frozenset({"review", "ready", "blocked", "failed", "cancelled"}),
    # QA picks it up; a stop before its verdict
    "review": frozenset({"qa", "done", "ready", "blocked", "failed", "cancelled"}),
    "qa": frozenset({"done", "ready", "blocked", "failed", "cancelled"}),
    # answered; given to a worker by hand
    "blocked": frozenset({"ready", "in_progress", "failed", "cancelled", "done"}),
    # the story's gates send it back; the user gives it to a worker again; the story's design is thrown away
    "done": frozenset({"ready", "failed", "in_progress", "blocked", "cancelled"}),
    # a new budget; what it was for passes after all
    "failed": frozenset({"ready", "in_progress", "done", "cancelled", "blocked"}),
    "cancelled": frozenset(),
}
STATES = tuple(TRANSITIONS)
ENDED = ("done", "failed", "cancelled")
WAITING = ("ready", "blocked", "failed")  # nobody works on it: the user may edit it


class IllegalTransition(ValueError):
    pass


def check(t: dict, to: str) -> None:
    """Raises IllegalTransition when ticket `t` may not go to `to`."""
    if t["status"] != to and to not in TRANSITIONS.get(t["status"], frozenset()):
        raise IllegalTransition(f"{t['id']} cannot go from {t['status']} to {to}")


def now() -> float:
    return round(time.time(), 1)


def all_(p: dict) -> list[dict]:
    found: list[dict] = p.setdefault("tickets", [])
    return found


def get(p: dict, tid: str) -> dict | None:
    return next((t for t in all_(p) if t["id"] == tid), None)


def need(p: dict, tid: str) -> dict:
    t = get(p, tid)
    if t is None:
        raise KeyError(tid)
    return t


def number(t: dict) -> int:
    return int(t["id"].split("-")[1])
