"""The escalation ladder of a spec'd leaf (docs/build-loop-redesign.md §7): what its next attempt runs on.

A spec'd leaf is a ticket that names its files (ticket["files"]): small and specified enough for the leaf model. Each
step is taken once, in this order, counted by the ticket's failures since its latest grant (domain/budgets.py; a QA
failure counts like a worker run that did not finish):

    0 failures  leaf        the small leaf model
    1           leaf_again  the leaf model once more, told the failure
    2           builder     the strong builder model
    3           diagnose    the supervisor's diagnosis (split / environment / plan / needs_user), then the builder
    4 or more   user        FAILED, waits for the user (a grant by the user starts the ladder again)

A contradiction (the ticket and a check cannot both hold) or a question only the user can answer skips the model
steps: a stronger model does not settle a conflict between requirements. Tickets without files are not on the ladder.
"""
from . import budgets

STEPS = ("leaf", "leaf_again", "builder", "diagnose", "user")
# Failure kinds (tickets.record_failure) that go to the user at once.
TO_USER = ("contradiction", "needs_user")
MODEL = {"leaf": "leaf", "leaf_again": "leaf", "builder": "builder", "diagnose": "builder"}  # the role's group


def on_ladder(t: dict) -> bool:
    """A spec'd leaf: the ticket names the files it changes."""
    return bool(t.get("files"))


def latest_failure(t: dict) -> dict:
    """The ticket's latest failure since its latest grant, {} when it has none."""
    if budgets.since_grant(t, "failures") <= 0:
        return {}
    return (t.get("failures") or [{}])[-1]


def keys(t: dict) -> list[str]:
    """What the failures since the latest grant were about, for the supervisor (sorted; a placeholder when they name
    nothing more precise)."""
    n = max(0, budgets.since_grant(t, "failures"))
    recent = (t.get("failures") or [])[-n:] if n else []
    return sorted({k for f in recent for k in f.get("keys") or []}) or [f"{n} failed attempt(s)"]


def diagnosed_now(t: dict) -> bool:
    """The supervisor diagnosed the ticket after its latest failure (tickets.diagnosed records the count)."""
    n = len(t.get("failures") or [])
    return n > 0 and int(t.get("diagnosed") or 0) >= n


def step(t: dict) -> str:
    """The ladder's step for the ticket's next attempt (one of STEPS)."""
    if latest_failure(t).get("kind") in TO_USER:
        return "user"
    n = budgets.since_grant(t, "failures")
    if n >= len(STEPS) - 1:
        return "user"
    if STEPS[n] == "diagnose" and diagnosed_now(t):
        return "builder"  # diagnosed once already (e.g. it asked the user meanwhile): the builder follows it
    return STEPS[n]


def role(t: dict, at: str) -> str:
    """The run's role at step `at`: 'leaf:TKT-3' on the leaf model, 'builder:TKT-3' on the builder's."""
    return f"{MODEL.get(at, 'builder')}:{t['id']}"


def why_user(t: dict) -> str:
    """Why the ladder ends at the user, for give_up."""
    last = latest_failure(t)
    if last.get("kind") in TO_USER:
        what = "a contradiction between the ticket and a check" if last["kind"] == "contradiction" else \
            "a question only you can answer"
        return f"{what}: a stronger model does not settle it ({(last.get('summary') or '')[:160]})"
    n = budgets.since_grant(t, "failures")
    return (f"failed {n} times on the escalation ladder (leaf model twice, the builder model, the supervisor's "
            f"diagnosis)")
