"""Token + cost metering. One JSONL line per LLM call in data/projects/<id>/usage.jsonl."""
import json
import threading
import time
from collections import defaultdict

from . import config
from .config import PROJECTS_DIR

_lock = threading.Lock()


def record(meter: dict, *, model: str, prompt: int, completion: int, ms: int, estimated: bool) -> None:
    pid = meter.get("pid")
    if not pid:
        return
    row = {"t": time.time(), "model": model, "prompt": prompt, "completion": completion, "ms": ms,
           "estimated": estimated, "role": meter.get("role", ""), "session": meter.get("session", ""),
           "iteration": meter.get("iteration")}
    with _lock:
        with open(PROJECTS_DIR / pid / "usage.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")


def cost(prompt: int, completion: int, ms: int) -> dict:
    api = prompt / 1e6 * config.PRICE_INPUT_PER_M + completion / 1e6 * config.PRICE_OUTPUT_PER_M
    energy = ms / 3_600_000 * config.GPU_WATTS / 1000 * config.KWH_PRICE
    return {"api": round(api, 4), "energy": round(energy, 4), "total": round(api + energy, 4)}


def _phase(role: str) -> str:
    return (role or "other").split(":")[0]


def summary(pid: str) -> dict:
    f = PROJECTS_DIR / pid / "usage.jsonl"
    rows = [json.loads(l) for l in f.read_text().splitlines() if l.strip()] if f.exists() else []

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
    phase_wall = defaultdict(float)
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
    }


STEP_LABEL = {"builder": "Build", "fixer": "Fix", "verifier": "Write test", "reviewer": "Review",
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
                          "iteration": r.get("iteration"), "model": r.get("model"), "start": start, "end": end, "calls": 1,
                          "prompt": r["prompt"], "completion": r["completion"], "ms": r["ms"]})
    for s in steps:
        s["wall_s"] = round(s["end"] - s["start"], 1)
        s["tokens"] = s["prompt"] + s["completion"]
    return steps


def _rows(pid: str) -> list[dict]:
    f = PROJECTS_DIR / pid / "usage.jsonl"
    return [json.loads(line) for line in f.read_text().splitlines() if line.strip()] if f.exists() else []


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
