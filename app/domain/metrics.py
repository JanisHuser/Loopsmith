"""The numbers that say whether a harness change helped (docs/build-loop-redesign.md §12), read from the run records
(domain/runs.py) and the tickets' ledgers (domain/budgets.py): per role group and per ticket, runs, model calls,
tokens, time, how runs ended, and the share of finishes the gate refused. `window` is the same for a stretch of time,
with what came out of it (tickets done, sent back, given up on): the stretch before a change against the one after
(docs/harness-measurements.md)."""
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


def _in(t: float | str | None, since: float, until: float) -> bool:
    return since <= float(t or 0) < until


def window(p: dict, rows: list[dict], since: float, until: float) -> dict:
    """What happened from `since` to `until` (epoch seconds): the runs that ended in it per role group, and what
    came of the tickets: done (the times a ticket became DONE), sent back by QA, failed runs, given up on (FAILED,
    waiting for the user). The headline is the throughput, tickets done per minute of the stretch (and its inverse,
    the minutes one ticket took), with the model's time per ticket done, so that two stretches of different length
    compare. A stretch says little on its own: under ten tickets done, read it as an anecdote."""
    minutes = max(until - since, 1.0) / 60
    groups: defaultdict[str, dict] = defaultdict(_blank)
    total = _blank()
    llm_ms = 0.0
    for r in rows:
        if _in(r.get("ended"), since, until):
            _add(total, r)
            _add(groups[r.get("group") or "?"], r)
            llm_ms += float(r.get("llm_ms") or 0)
    done = given_up = qa_fail = run_fail = 0
    for t in p.get("tickets") or []:
        marks = [h for h in t.get("history") or [] if _in(h.get("t"), since, until)]
        done += sum(h.get("status") == "done" for h in marks)
        given_up += sum(h.get("status") == "failed" for h in marks)
        fails = [f for f in t.get("failures") or [] if _in(f.get("t"), since, until)]
        qa_fail += sum(f.get("kind") == "qa" for f in fails)
        run_fail += sum(f.get("kind") != "qa" for f in fails)
    ended = total["runs"]
    return {"minutes": round(minutes, 1), "done": done, "done_per_minute": round(done / minutes, 4),
            "minutes_per_done": round(minutes / done, 1) if done else None,
            "qa_fail": qa_fail, "run_fail": run_fail, "given_up": given_up,
            "runs": ended, "finished_share": round(total["outcomes"]["finished"] / ended, 3) if ended else 0.0,
            "refused_share": round(total["refused"] / total["finishes"], 3) if total["finishes"] else 0.0,
            "model_minutes": round(llm_ms / 60000, 1),
            "model_minutes_per_done": round(llm_ms / 60000 / done, 1) if done else None,
            "by_group": {g: {"runs": a["runs"], "finished": a["outcomes"]["finished"],
                             "finished_share": round(a["outcomes"]["finished"] / a["runs"], 3),
                             "minutes": round(a["seconds"] / 60, 1), "refused": a["refused"],
                             "finishes": a["finishes"]}
                         for g, a in sorted(groups.items())}}
