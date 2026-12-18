"""The numbers that say whether a harness change helped (docs/build-loop-redesign.md §12), read from the run records
(domain/runs.py) and the tickets' ledgers (domain/budgets.py): per role group and per ticket, runs, model calls,
tokens, time, how runs ended, and the share of finishes the gate refused."""
from collections import defaultdict

from . import budgets, runs


def _blank() -> dict:
    return {"runs": 0, "calls": 0, "prompt": 0, "completion": 0, "seconds": 0.0, "steps": 0, "finishes": 0,
            "refused": 0, "outcomes": defaultdict(int)}


def _add(acc: dict, r: dict) -> None:
    acc["runs"] += 1
    for k in ("calls", "prompt", "completion", "steps", "finishes", "refused"):
        acc[k] += int(r.get(k) or 0)
    acc["seconds"] += float(r.get("seconds") or 0)
    acc["outcomes"][r.get("outcome") or "error"] += 1


def _done(acc: dict) -> dict:
    out = {**acc, "seconds": round(acc["seconds"], 1), "outcomes": dict(acc["outcomes"])}
    out["refused_share"] = round(acc["refused"] / acc["finishes"], 3) if acc["finishes"] else 0.0
    out["prompt_per_call"] = acc["prompt"] // acc["calls"] if acc["calls"] else 0
    return out


def summary(p: dict, rows: list[dict] | None = None) -> dict:
    """{"total", "by_group", "by_ticket"}: the project's run records rolled up; a ticket's row has its ledger too."""
    rows = runs.read(p["id"]) if rows is None else rows
    total = _blank()
    groups: defaultdict[str, dict] = defaultdict(_blank)
    tickets: defaultdict[str, dict] = defaultdict(_blank)
    for r in rows:
        _add(total, r)
        _add(groups[r.get("group") or "?"], r)
        if r.get("ticket"):
            _add(tickets[r["ticket"]], r)
    ledgers = {t["id"]: budgets.used(t) for t in p.get("tickets") or []}
    return {"total": _done(total), "by_group": {g: _done(a) for g, a in sorted(groups.items())},
            "by_ticket": {tid: {**_done(a), "budget": ledgers.get(tid, {})} for tid, a in sorted(tickets.items())}}
