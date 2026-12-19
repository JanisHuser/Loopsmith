"""Failures several tickets of one feature share: the same missing module, the same failing test, an app that does
not start. One ticket failing again and again gets the supervisor (tickets.stuck); several tickets failing for the
same reason mean the project itself is broken, and every worker that starts runs into it again. Then the feature's
lane halts (app/loop/lanehalt.py) and the cause is fixed once.

Only reasons that say what is broken count: a module, a test, the run gate. "gate:tests" alone does not: two tickets
whose own different tests fail do not share a cause. Failures before the lane's last halt do not count either: the
halt dealt with them."""
from . import tickets

CLOSED = ("done", "cancelled")  # a FAILED ticket still counts: it gave up on the same wall
VAGUE = ("gate:tests", "step limit")


def _keys(t: dict, since: float) -> set[str]:
    """The reasons of the ticket's failures since `since` that say what is broken."""
    return {k for f in t.get("failures") or [] if float(f.get("t") or 0) > since
            for k in f.get("keys") or [] if k not in VAGUE}


def shared(p: dict, sid: str, since: float = 0.0, at_least: int = 2) -> tuple[list[str], list[str]]:
    """The reasons at least `at_least` tickets of feature `sid` that are not done failed on since `since`, and those
    tickets (one FAILED on the same reason counts: with one worker at a time a ticket climbs its whole ladder before
    the next one starts).
    ([], []) when there are none, or `at_least` is 0 (halting is off)."""
    if at_least <= 0:
        return [], []
    open_ = [t for t in tickets.for_feature(p, sid) if t["status"] not in CLOSED]
    by_key: dict[str, set[str]] = {}
    for t in open_:
        for k in _keys(t, since):
            by_key.setdefault(k, set()).add(t["id"])
    hits = {k: ids for k, ids in by_key.items() if len(ids) >= max(2, at_least)}
    involved = set().union(*hits.values()) if hits else set()
    return sorted(hits), [t["id"] for t in sorted(open_, key=tickets._num) if t["id"] in involved]
