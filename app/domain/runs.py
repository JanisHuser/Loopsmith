"""Run records: one line per agent run in data/projects/<id>/runs.jsonl (docs/build-loop-redesign.md §5).

A run is one agent execution from its first model call to its end: its role, the ticket and lane it worked in, the
models that answered, how many calls, tokens, tool calls and seconds it took, and how it ended. runtime.loop opens one
(begin) and closes it (end); the model calls and tool calls in between are counted into its `tally` by
core/usage.py, through the meter they carry. Metrics (domain/metrics.py) are read from these lines, so a change to
the harness shows in numbers.
"""
import itertools
import json
import re
import threading
import time

from ..core import jsonl, store

FILE = "runs.jsonl"
OUTCOMES = ("finished", "step_limit", "no_progress", "stopped", "failed", "error")
_lock = threading.Lock()
_counters: dict[str, itertools.count] = {}
_TICKET = re.compile(r"\b(TKT-\d+)\b")


def _next_id(pid: str) -> str:
    with _lock:
        if pid not in _counters:
            done = jsonl.read(store.PROJECTS_DIR / pid / FILE)
            _counters[pid] = itertools.count(max((int(r["id"][2:]) for r in done if str(r.get("id", ""))[2:].isdigit()),
                                                 default=0) + 1)
        return f"R-{next(_counters[pid])}"


def tally() -> dict:
    """What core/usage.py counts into while the run goes on."""
    return {"calls": 0, "prompt": 0, "completion": 0, "llm_ms": 0, "models": {}, "tools": {}, "tool_errors": 0}


def begin(pid: str, role: str, meter: dict) -> dict:
    """A run starts. `meter`: the agent's metering tag; a "ticket" in it (or a TKT-n in the role) names the ticket."""
    ticket = meter.get("ticket") or ((m := _TICKET.search(role)) and m.group(1)) or ""
    return {"id": _next_id(pid), "pid": pid, "role": role, "group": role.split(":", 1)[0], "ticket": ticket,
            "lane": store.lane(pid), "session": meter.get("session", ""), "started": time.time(), "tally": tally()}


def outcome(res: dict | None, terminal: str) -> str:
    if res is None:
        return "error"
    if res.get("result") == "stopped by user":
        return "stopped"
    if res.get("ok") and (res.get("tool") == terminal or not terminal):  # a chat's turn ends without a tool
        return "finished"
    if res.get("no_progress"):  # runtime's no-progress rule ended it
        return "no_progress"
    return "step_limit" if res.get("step_limit") else "failed"


def end(run: dict, res: dict | None, terminal: str) -> dict:
    """The run ended with `res` (None: it raised). Writes its line; returns it."""
    t = run.pop("tally")
    how = outcome(res, terminal)
    finishes = int(t["tools"].get(terminal, 0))
    row = {**{k: v for k, v in run.items() if k != "pid"}, "ended": time.time(), "outcome": how,
           "seconds": round(time.time() - run["started"], 1), "terminal": terminal,
           "calls": t["calls"], "prompt": t["prompt"], "completion": t["completion"], "llm_ms": t["llm_ms"],
           "models": t["models"], "tools": t["tools"], "tool_errors": t["tool_errors"],
           "steps": sum(t["tools"].values()), "finishes": finishes,
           "refused": max(0, finishes - (1 if how == "finished" else 0))}
    f = store.PROJECTS_DIR / run["pid"] / FILE
    if f.parent.is_dir():  # the project may have been deleted meanwhile
        with _lock, open(f, "a") as out:
            out.write(json.dumps(row) + "\n")
    return row


def read(pid: str) -> list[dict]:
    return jsonl.read(store.PROJECTS_DIR / pid / FILE)
