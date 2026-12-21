"""A ticket's budget as a ledger that only counts up (harness-architecture §5.2).

`runs` (worker runs that did not finish) and `failures` (of any kind: a run, QA) are counted for the ticket's
whole life; nothing resets them. More attempts are a grant, recorded with who gave it, why, and where the counters
stood: what a limit is held against is what was used since the latest grant. So a ticket's history says how much it
cost and who let it go on.
"""
import time

KINDS = ("runs", "failures")


def ledger(t: dict) -> dict:
    """The ticket's ledger, made when it has none yet (to write to it)."""
    return t.setdefault("budget", {"runs": 0, "failures": 0, "grants": []})


def _read(t: dict) -> dict:
    return t.get("budget") or {"runs": 0, "failures": 0, "grants": []}


def spend(t: dict, kind: str) -> int:
    """One more of `kind`; returns the lifetime count."""
    if kind not in KINDS:
        raise ValueError(f"unknown budget {kind!r}")
    b = ledger(t)
    b[kind] += 1
    return b[kind]


def grant(t: dict, by: str, why: str, stood: dict | None = None) -> dict:
    """The ticket may go on: its limits count again from here. Recorded, never a silent reset. stood: where the
    counters stood when the grant applied, for one that is recorded later (never above what they are now)."""
    b = ledger(t)
    at = {k: min(b[k], int((stood or b).get(k) or 0)) for k in KINDS}
    g = {"t": time.time(), "by": by, "why": why[:300], **at}
    b["grants"].append(g)
    return g


def grants(t: dict) -> list[dict]:
    """The ticket's grants, oldest first."""
    return list(_read(t)["grants"])


def latest_grant(t: dict) -> dict:
    """The ticket's latest grant (who gave it, why, where the counters stood), {} without one."""
    g = _read(t)["grants"]
    return dict(g[-1]) if g else {}


def since_grant(t: dict, kind: str) -> int:
    """`kind` used since the latest grant (all of it without one)."""
    b = _read(t)
    last = b["grants"][-1] if b["grants"] else {}
    return b[kind] - int(last.get(kind) or 0)


def used(t: dict) -> dict:
    """Lifetime counts and grants, for metrics."""
    b = _read(t)
    return {**{k: b[k] for k in KINDS}, "grants": len(b["grants"])}
