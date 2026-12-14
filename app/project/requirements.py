"""Requirements and user stories: their shape, and edits that keep acceptance checks valid.

A changed requirement loses its acceptance check and verdict so it gets re-verified; an unchanged one keeps them.
Edits after planning send the project back to the requirements stage.
"""
import re

from ..core import config, store
from . import lifecycle, stories

REQ_FIELDS = ("id", "title", "description", "acceptance_criteria", "verification", "priority")


def normalize_criteria(v) -> list[str]:
    """Models sometimes send criteria as one bulleted text block; store one criterion per entry."""
    items = v if isinstance(v, list) else [v or ""]
    out = []
    for item in items:
        for line in str(item).splitlines():
            line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line).strip()
            if line:
                out.append(line)
    return out


def validate_reqs(d) -> None:
    """Validator for a model's {"requirements": [...]} reply: ids REQ-1.., criteria, verification, priority."""
    assert isinstance(d, dict) and isinstance(d.get("requirements"), list) and d["requirements"], \
        "need a non-empty 'requirements' list"
    for i, r in enumerate(d["requirements"], 1):
        r["acceptance_criteria"] = normalize_criteria(r.get("acceptance_criteria"))
        assert r.get("title") and r.get("acceptance_criteria"), f"requirement {i} needs title and acceptance_criteria"
        r["id"] = f"REQ-{i}"
        r.setdefault("description", "")
        r["verification"] = "review" if r.get("verification") == "review" else "automated"
        r["priority"] = r.get("priority") if r.get("priority") in ("must", "should", "could") else "must"


def fresh_req(r: dict) -> dict:
    """A requirement without check or verdict: it is (re-)verified from scratch."""
    source = {"source": r["source"]} if r.get("source") else {}  # the plugin it came from (borrow.py)
    return {**{k: r[k] for k in REQ_FIELDS}, **source, "kind": stories.kind(r.get("kind")), "check": None,
            "result": None, "passed_review": False, "fail_streak": 0}


def _back_to_requirements(p: dict, what: str) -> None:
    if lifecycle.STAGES.index(lifecycle.stage(p)) > lifecycle.STAGES.index("requirements"):
        lifecycle.set_stage(p, "requirements", what, "user")


def set_requirements(pid: str, reqs: list[dict]) -> dict:
    """User edits. Changed requirements lose their check and verdict so they get re-verified."""
    p = store.load(pid)
    put_requirements(p, reqs)
    store.save(p)
    return p


def put_requirements(p: dict, reqs: list[dict]) -> None:
    """set_requirements on a loaded project, not saved."""
    old = {r["id"]: r for r in p["requirements"]}
    out, changed = [], []
    for i, r in enumerate(reqs, 1):
        r = dict(r)
        r["acceptance_criteria"] = normalize_criteria(r.get("acceptance_criteria"))
        if not r.get("id"):
            r["id"] = f"REQ-{i}"
        prev = old.get(r["id"])
        if prev and prev.get("source"):
            r.setdefault("source", prev["source"])
        same = prev and all((prev.get(k) or None) == (r.get(k) or None)  # missing and empty count as the same
                            for k in ("title", "description", "acceptance_criteria", "verification"))
        if prev and same:  # the check stays valid; priority and kind may still change
            r = {**prev, **{k: r[k] for k in ("priority", "kind", "source") if k in r}}
        else:
            r = fresh_req({**{"description": "", "verification": "automated", "priority": "must"}, **r})
            changed.append(r["id"])
        out.append(r)
    seen: set[str] = set()  # ensure unique ids
    n = len(out)
    for r in out:
        while r["id"] in seen:
            n += 1
            r["id"] = f"REQ-{n}"
        seen.add(r["id"])
    p["requirements"] = out
    stories.evaluate(p, config.STORY_SCORING, config.STORY_MIN_CLARITY)
    if changed:
        _back_to_requirements(p, f"requirements changed: {', '.join(changed)}")


def set_stories(pid: str, items: list[dict]) -> dict:
    """User edits of the user stories (the planning layer; no acceptance test hangs on a story)."""
    p = store.load(pid)
    put_stories(p, items)
    store.save(p)
    return p


def put_stories(p: dict, items: list[dict]) -> None:
    """set_stories on a loaded project, not saved."""
    old = {s["id"]: s for s in p.get("stories") or []}
    out: list[dict] = []
    seen: set[str] = set()
    for st in items:
        st = {k: v for k, v in dict(st).items() if k not in stories.DERIVED}
        if not st.get("id") or st["id"] in seen:
            st["id"] = stories.next_id([*out, *old.values()], "US")
        seen.add(st["id"])
        out.append(st)
    keys = ("story", "requirements")  # what the plan depends on
    changed = [s["id"] for s in out
               if s["id"] not in old or any(s.get(k) != old[s["id"]].get(k) for k in keys)]
    p["stories"] = out
    stories.evaluate(p, config.STORY_SCORING, config.STORY_MIN_CLARITY)
    if changed:
        _back_to_requirements(p, f"user stories changed: {', '.join(changed)}")
