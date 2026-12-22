"""The numbers that say whether a change of Loopsmith helped, per story and for the project: how many stubs were filled
per minute and at which step of the ladder (stub_plan.measures), the requirements done per hour, the disputes, and where
the time and the tokens went, by kind of run and by stub. Read from the project and its model calls (core/usage.py)."""
from collections.abc import Iterable

from . import stub_plan

KINDS = {"designer": "Design", "verifier": "Tests", "leaf": "Stub filler", "builder": "Builder", "reviewer": "Review",
         "qa": "Review", "supervisor": "Review", "exploiter": "Attack", "": "Other"}


def _spent(rows: Iterable[dict]) -> dict:
    rows = list(rows)
    return {"calls": len(rows), "tokens": sum(r["prompt"] + r["completion"] for r in rows),
            "minutes": round(sum(r["ms"] for r in rows) / 60000, 1)}


def _by_kind(rows: list[dict]) -> dict[str, dict]:
    """Every kind of run is named, also one that did not run."""
    told = [(KINDS.get(str(r.get("role") or "").split(":")[0], KINDS[""]), r) for r in rows]
    return {kind: _spent(r for k, r in told if k == kind) for kind in dict.fromkeys(KINDS.values())}


def per_hour(requirements: list[dict], agreed: dict[str, float]) -> float:
    """Requirements done per hour, from the moment the first of them was agreed to the moment the last one was done.
    agreed: when each requirement file was."""
    done = [(agreed[r["file"]], r["done_at"]) for r in requirements if r.get("done_at") and r.get("file") in agreed]
    hours = (max(at for _, at in done) - min(at for at, _ in done)) / 3600 if done else 0.0
    return round(len(done) / hours, 1) if hours > 0 else 0.0


def _row(p: dict, rows: list[dict], story: dict | None = None) -> dict:
    sid = story["id"] if story else ""
    mine = [r for r in p["requirements"] if not story or r["id"] in story["requirements"]]
    return {"id": sid, "goal": story["goal"] if story else "The project",
            **stub_plan.measures(p.get("stub_plan") or stub_plan.new(), sid),
            "per_hour": per_hour(mine, p.get("agreed") or {}),
            "kinds": _by_kind([r for r in rows if not story or r.get("story") == sid])}


def of(p: dict, rows: list[dict]) -> dict:
    """{"project", "stories", "stubs"}. rows: the project's model calls."""
    stubs = stub_plan.everywhere(p.get("stub_plan") or stub_plan.new())
    by_ref: dict[str, list[dict]] = {}
    for r in rows:
        by_ref.setdefault(str(r.get("role") or "").partition(":")[2], []).append(r)
    stories = (p.get("plan") or {}).get("features") or []
    return {"project": _row(p, rows), "stories": [_row(p, rows, s) for s in stories],
            "stubs": [{"name": name, "story": s["story"], "state": s["state"], "step": s["filled_step"] or s["step"],
                       **_spent(by_ref.get(name, []))} for name, s in sorted(stubs.items())]}
