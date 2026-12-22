"""Token + cost metering. One JSONL line per LLM call in data/projects/<id>/usage.jsonl, one per tool call of an
agent in tools.jsonl. reset() empties both (the Usage page's Reset).

An agent's call carries `context`: how its prompt splits (estimated tokens) into the task and instructions
(INSTRUCTIONS), the agent's own replies and tool arguments (REPLIES) and each tool's outputs still in the
conversation. by_tool spreads each call's real prompt tokens over those parts, so a tool's row says what its
outputs cost in every later call that sent them again."""
import json
import threading
import time
from collections import defaultdict

from . import config, jsonl
from .config import PROJECTS_DIR

_lock = threading.Lock()


def record(meter: dict, *, model: str, prompt: int, completion: int, ms: int, estimated: bool) -> None:
    pid = meter.get("pid")
    if not pid:
        return
    if (t := meter.get("tally")) is not None:  # the agent run it belongs to (app/domain/runs.py)
        t["calls"] += 1
        t["prompt"] += prompt
        t["completion"] += completion
        t["llm_ms"] += ms
        t["models"][model] = t["models"].get(model, 0) + 1
    row = {"t": time.time(), "model": model, "prompt": prompt, "completion": completion, "ms": ms,
           "estimated": estimated, "role": meter.get("role", ""), "session": meter.get("session", ""),
           "iteration": meter.get("iteration")}
    if meter.get("context"):
        row["context"] = meter["context"]
    _append(pid, "usage.jsonl", row)


INSTRUCTIONS = "(task & instructions)"
REPLIES = "(own replies & tool arguments)"
UNTRACKED = "(not broken down)"


def record_tool(meter: dict, *, tool: str, ms: int, output: int, error: bool) -> None:
    """One tool call of an agent: how long it ran and how many tokens (estimated) its output adds to the prompt."""
    pid = meter.get("pid")
    if not pid:
        return
    if (t := meter.get("tally")) is not None:
        t["tools"][tool] = t["tools"].get(tool, 0) + 1
        t["tool_errors"] += int(error)
    _append(pid, "tools.jsonl", {"t": time.time(), "role": meter.get("role", ""), "tool": tool, "ms": ms,
                                 "output": output, "error": error, "iteration": meter.get("iteration")})


def _append(pid: str, name: str, row: dict) -> None:
    if not (PROJECTS_DIR / pid).is_dir():  # the project was deleted meanwhile: nothing to meter
        return
    with _lock, open(PROJECTS_DIR / pid / name, "a") as f:
        f.write(json.dumps(row) + "\n")


def reset(pid: str) -> None:
    """Forget the project's statistics: every recorded model call and tool call. Calls made later count from zero."""
    with _lock:
        for name in ("usage.jsonl", "tools.jsonl"):
            (PROJECTS_DIR / pid / name).unlink(missing_ok=True)


def _read(pid: str, name: str) -> list[dict]:
    f = PROJECTS_DIR / pid / name
    return jsonl.parse(f.read_bytes()) if f.exists() else []


def of(pid: str, ref: str) -> dict:
    """What the runs on one thing cost so far (a stub, a ticket: the part of their role after the first colon):
    {calls, tokens, seconds}, whoever ran, at whatever step."""
    rows = [r for r in _read(pid, "usage.jsonl") if str(r.get("role", "")).partition(":")[2] == ref]
    return {"calls": len(rows), "tokens": sum(r["prompt"] + r["completion"] for r in rows),
            "seconds": round(sum(r["ms"] for r in rows) / 1000, 1)}


def by_tool(rows: list[dict], tool_rows: list[dict]) -> list[dict]:
    """Per agent and tool: tool calls, errors, time, output tokens, and the prompt tokens its outputs took up over
    the agent's later calls (a call's real prompt tokens, spread by its `context`). The task and the agent's own
    replies have rows of their own; calls recorded without a breakdown go to UNTRACKED. Largest prompt share first."""
    g: dict[tuple[str, str], dict] = defaultdict(lambda: {"calls": 0, "errors": 0, "ms": 0, "output": 0, "prompt": 0})
    for r in rows:
        agent = _phase(r.get("role", ""))
        ctx = r.get("context") or {}
        total = sum(ctx.values())
        if not total:
            g[(agent, UNTRACKED)]["prompt"] += r["prompt"]
            continue
        for part, est in ctx.items():
            g[(agent, part)]["prompt"] += r["prompt"] * est / total
    for t in tool_rows:
        a = g[(_phase(t.get("role", "")), t["tool"])]
        a["calls"] += 1
        a["errors"] += 1 if t.get("error") else 0
        a["ms"] += t.get("ms", 0)
        a["output"] += t.get("output", 0)
    out = [{"agent": agent, "tool": tool, **a, "prompt": round(a["prompt"])} for (agent, tool), a in g.items()]
    return sorted(out, key=lambda x: (-x["prompt"], -x["calls"]))


def cost(prompt: int, completion: int, ms: int) -> dict:
    api = prompt / 1e6 * config.PRICE_INPUT_PER_M + completion / 1e6 * config.PRICE_OUTPUT_PER_M
    energy = ms / 3_600_000 * config.GPU_WATTS / 1000 * config.KWH_PRICE
    return {"api": round(api, 4), "energy": round(energy, 4), "total": round(api + energy, 4)}


def _phase(role: str) -> str:
    return (role or "other").split(":")[0]


def summary(pid: str) -> dict:
    rows = _read(pid, "usage.jsonl")

    def agg(key):
        g = defaultdict(lambda: {"calls": 0, "prompt": 0, "completion": 0, "ms": 0})
        for r in rows:
            k = key(r)
            if k in (None, ""):
                continue
            a = g[k]
            a["calls"] += 1
            a["prompt"] += r["prompt"]
            a["completion"] += r["completion"]
            a["ms"] += r["ms"]
        for a in g.values():
            a["tokens"] = a["prompt"] + a["completion"]
            a["tok_per_s"] = round(a["completion"] / (a["ms"] / 1000), 1) if a["ms"] else 0
            a["cost"] = cost(a["prompt"], a["completion"], a["ms"])
        return dict(g)

    steps = _steps(rows)
    phase_wall: dict[str, float] = defaultdict(float)
    for st_ in steps:
        phase_wall[st_["phase"]] += st_["wall_s"]

    total = agg(lambda r: "all").get("all", {"calls": 0, "prompt": 0, "completion": 0, "ms": 0, "tokens": 0,
                                            "tok_per_s": 0, "cost": cost(0, 0, 0)})
    return {
        "currency": config.COST_CURRENCY,
        "pricing": {"input_per_m": config.PRICE_INPUT_PER_M, "output_per_m": config.PRICE_OUTPUT_PER_M,
                    "gpu_watts": config.GPU_WATTS, "kwh_price": config.KWH_PRICE},
        "estimated_calls": sum(1 for r in rows if r.get("estimated")),
        "total": total,
        "by_phase": agg(lambda r: _phase(r["role"])),
        "by_iteration": agg(lambda r: None if r.get("iteration") is None else f"iteration {r['iteration']}"),
        "by_session": agg(lambda r: r.get("session") or None),
        "steps": steps,
        "by_model": agg(lambda r: r.get("model") or None),
        "phase_wall_s": {k: round(v, 1) for k, v in phase_wall.items()},
        "by_requirement": agg(lambda r: r["role"].split(":")[1] if ":" in r["role"] and
                              r["role"].split(":")[1].startswith("REQ-") else None),
        "by_tool": by_tool(rows, _read(pid, "tools.jsonl")),
    }


STEP_LABEL = {"builder": "Build", "leaf": "Build", "fixer": "Fix", "verifier": "Write test", "reviewer": "Review",
              "supervisor": "Diagnose", "exploiter": "Attack",
              "planning": "Plan", "requirements": "Draft requirements"}


def _steps(rows: list[dict], gap_s: float = 600) -> list[dict]:
    """Group LLM calls into steps: consecutive calls of the same agent role in the same iteration.

    Real (wall-clock) time of a step = first call start -> last call end, so it includes tool and test execution
    between the model calls. A pause longer than gap_s starts a new step (e.g. after a restart).
    """
    steps: list[dict] = []
    for r in sorted(rows, key=lambda x: x["t"]):
        role = r.get("role") or "other"
        if role.startswith("chat-"):
            continue  # chats are not loop steps
        start, end = r["t"] - r["ms"] / 1000, r["t"]
        cur = steps[-1] if steps else None
        if (cur and cur["role"] == role and cur["iteration"] == r.get("iteration") and start - cur["end"] < gap_s
                and cur["model"] == r.get("model")):
            cur.update(end=end, calls=cur["calls"] + 1, prompt=cur["prompt"] + r["prompt"],
                       completion=cur["completion"] + r["completion"], ms=cur["ms"] + r["ms"])
        else:
            phase, _, target = role.partition(":")
            steps.append({"role": role, "phase": phase, "target": target,
                          "label": f"{STEP_LABEL.get(phase, phase)} {target}".strip(),
                          "iteration": r.get("iteration"), "model": r.get("model"),
                          "start": start, "end": end, "calls": 1,
                          "prompt": r["prompt"], "completion": r["completion"], "ms": r["ms"]})
    for s in steps:
        s["wall_s"] = round(s["end"] - s["start"], 1)
        s["tokens"] = s["prompt"] + s["completion"]
    return steps


def _rows(pid: str) -> list[dict]:
    return _read(pid, "usage.jsonl")


def overall(now: float | None = None) -> dict:
    """Tokens and cost over all projects, for the last hour, the last 24 hours and all time, plus per model."""
    now = now or time.time()
    windows = {"hour": now - 3600, "day": now - 86400, "all": 0.0}
    tot: dict[str, dict] = {w: {"calls": 0, "prompt": 0, "completion": 0, "ms": 0} for w in windows}
    by_model: dict[str, dict] = defaultdict(lambda: {"calls": 0, "prompt": 0, "completion": 0, "ms": 0})
    by_project: dict[str, dict] = defaultdict(lambda: {"calls": 0, "prompt": 0, "completion": 0, "ms": 0})
    dirs = sorted(d.name for d in PROJECTS_DIR.iterdir() if d.is_dir()) if PROJECTS_DIR.exists() else []
    for pid in dirs:
        for r in _rows(pid):
            buckets = [tot[w] for w, since in windows.items() if r["t"] >= since]
            buckets += [by_model[r.get("model") or "?"], by_project[pid]]
            for a in buckets:
                a["calls"] += 1
                a["prompt"] += r["prompt"]
                a["completion"] += r["completion"]
                a["ms"] += r["ms"]
    for a in [*tot.values(), *by_model.values(), *by_project.values()]:
        a["cost"] = cost(a["prompt"], a["completion"], a["ms"])
    return {"currency": config.COST_CURRENCY,
            "pricing": {"input_per_m": config.PRICE_INPUT_PER_M, "output_per_m": config.PRICE_OUTPUT_PER_M,
                        "gpu_watts": config.GPU_WATTS, "kwh_price": config.KWH_PRICE},
            "windows": tot, "by_model": dict(by_model), "by_project": dict(by_project)}
