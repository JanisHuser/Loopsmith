"""The stories of a project in the order they are built (pure functions on the plan): F0 is the skeleton (for code that
existed, the check that it works), then one feature per agreed story, added by project/filed.py in the order the
stories were agreed. app/loop/features.py builds them, one after the other.
"""
from . import tickets

ARCH_ID = "F0"
KEEP_ARCHITECTURE = ("The existing architecture is fixed (docs/notes/codebase-analysis.md): extend the existing "
                     "modules in their style, add no new framework or layout, and never restructure, move or rewrite "
                     "existing code.")
FUNCTIONAL_GATES = ("tests", "run")
FINISHED = ("done", "carried")


def begin(plan: dict, existing: bool) -> None:
    """A new plan starts with F0 alone."""
    plan["features"] = [{"id": ARCH_ID, "goal": "The project works as it is" if existing else "Project skeleton",
                         "stories": [], "requirements": [], "status": "todo", "rounds": 0, "carried": []}]


def scope(plan: dict, feature: dict) -> set[str]:
    """Requirements verified in this story: its own, and those of every finished story (they must not regress)."""
    return {*feature["requirements"],
            *(r for s in plan["features"] if s["status"] in FINISHED for r in s["requirements"])}


def others_work(plan: dict, requirements: list[str]) -> str:
    """The unfinished features that do not own `requirements`, as a judge reads them: their work is not missing, it
    comes later. '' when there are none. Without it a reviewer took a "not implemented yet (F4)" for a gap of the
    feature it judged, and the worker built F4 and broke the tests of its placeholders."""
    own = set(requirements)
    rows = [f"- {s['id']}: {s['goal']} ({', '.join(s['requirements']) or 'no requirement of its own'})"
            for s in pending(plan) if not own & set(s["requirements"])]
    if not rows:
        return ""
    return ("\n\nOTHER FEATURES, NOT BUILT YET (a \"not implemented yet (Fn)\" placeholder of one of them is right as "
            "it is: never a reason to fail, and never ask to implement it here):\n" + "\n".join(rows))


def pending(plan: dict) -> list[dict]:
    return [s for s in plan.get("features") or [] if s["status"] not in FINISHED]


def number(feature: dict) -> int:
    return int(feature["id"][1:])


def task_instruction(plan: dict, feature: dict, work: str, existing: bool = False) -> str:
    """What a worker is told around one ticket (`work` is its brief). `existing`: the code existed before the project,
    and every story keeps its architecture."""
    keep = f"\n\n{KEEP_ARCHITECTURE}" if existing else ""
    if feature["id"] == ARCH_ID:
        return f"THE PROJECT'S START (F0, before any story). {work}{keep}"
    return (f"STORY {feature['id']}: {feature['goal']} (requirements {', '.join(feature['requirements'])}). {work}\n\n"
            f"Do this ticket completely in the code that is there. Keep the contract and everything earlier stories "
            f"built (re-run their checks). QA checks the ticket as soon as you finish.{keep}")


def summary(plan: dict) -> str:
    marks = {"done": "✅", "carried": "⚠️", "active": "▶", "todo": "⬜"}
    return "\n".join(f"{marks.get(s['status'], '⬜')} {s['id']} {s['goal']}"
                     + (f" ({', '.join(s.get('stories') or s['requirements'])})" if s["requirements"] else "")
                     + (f" · carried over: {', '.join(s['carried'])}" if s.get("carried") else "")
                     for s in plan.get("features") or [])


def carry_over(p: dict, sid: str, why: str, failing: list[str] | None = None) -> None:
    """Close a feature that is not done: open tickets FAILED, the feature carried over with what still fails (given,
    or taken from the last verification results)."""
    tickets.close_feature(p, sid)
    for x in p["plan"]["features"]:
        if x["id"] == sid:
            if failing is None:
                failing = [r["id"] for r in p["requirements"] if r["id"] in x["requirements"]
                           and not (r.get("result") or {}).get("passed")]
            x.update(status="carried", carried=failing or [why])
