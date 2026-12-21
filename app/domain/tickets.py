"""The ticket state machine: which status a ticket may go to from which (harness-architecture §5.1).

Every status change of a ticket goes through tickets.set_status (app/project/tickets.py), which asks `check` first:
a change the table does not hold raises instead of leaving a ticket somewhere no rule takes it out of. A ticket with
sub-tasks (a container) is exempt: its status is derived from its children (tickets.rollup). Setting the status a
ticket already has, with a note, is always allowed.
"""
OPEN = ("backlog", "ready", "assigned", "in_progress", "review", "qa", "blocked")
ANY_OPEN = frozenset(OPEN)

# from -> the statuses it may go to, and what takes it there
TRANSITIONS: dict[str, frozenset[str]] = {
    # refresh: dependencies done / not done / broken; take, hand_over; close_feature, give_up; cancelled by the user;
    # settle_verified: what it was for passes the feature's verification
    "backlog": frozenset({"ready", "blocked", "assigned", "failed", "cancelled", "done"}),
    "ready": frozenset({"backlog", "blocked", "assigned", "failed", "cancelled", "done"}),
    "blocked": frozenset({"backlog", "ready", "assigned", "failed", "cancelled", "done"}),
    # a worker runs it: started, finished (review), a run that did not finish (ready, failed), a stop (backlog),
    # a question to the user (blocked)
    "assigned": frozenset({"in_progress", "review", "ready", "backlog", "blocked", "failed", "cancelled"}),
    "in_progress": frozenset({"review", "ready", "backlog", "blocked", "failed", "cancelled"}),
    # QA: picks it up, passes it, sends it back, ends it; a stop sends it back
    "review": frozenset({"qa", "done", "backlog", "blocked", "failed", "cancelled"}),
    "qa": frozenset({"done", "backlog", "blocked", "failed", "cancelled"}),
    # the feature's verification sends it back or ends it; the user gives it to a worker again
    "done": frozenset({"backlog", "failed", "assigned", "blocked"}),
    # a grant: the user (hand_over, reopen_failed) or a corrected cause (revive); or verified after all (settle)
    "failed": frozenset({"assigned", "backlog", "ready", "done", "cancelled", "blocked"}),
    "cancelled": frozenset(),
    "reopened": frozenset({"backlog"}),  # older projects only
}


class IllegalTransition(ValueError):
    pass


def allowed(frm: str, to: str) -> bool:
    return frm == to or to in TRANSITIONS.get(frm, frozenset())


def check(t: dict, to: str) -> None:
    """Raises IllegalTransition when ticket `t` may not go to `to`."""
    if not allowed(t["status"], to):
        raise IllegalTransition(f"{t['id']} cannot go from {t['status']} to {to}")
