"""REVIEW per parent (docs/build-loop-redesign.md §6): a specified leaf is held to its checks only; once every
sub-task of a parent is done, the ticket QA agent reviews the parent against its description and its "done when",
over the files its leaves changed. One review per parent instead of one per leaf.

A finding goes back to the leaf whose files it names (reopened with the finding, as QA does it), or, when it names
none of them, becomes a new leaf under the parent, specified from the finding (`specify`, the Scrum Master). The
parent passes when the review passes; then it is not reviewed again unless a leaf under it is reopened.
"""
from collections.abc import Callable

from ..agents.qa import TicketQA
from ..core import store
from ..project import tickets
from . import runner

REVIEWED = "reviewed"  # on a parent: the review passed for its sub-tasks as they are


def _mark(p: dict, tid: str, reviewed: bool) -> None:
    if (t := tickets.get(p, tid)) is not None:
        t[REVIEWED] = reviewed


def _leaves(p: dict, tid: str) -> list[dict]:
    return [t for t in tickets.descendants(p, tid) if tickets.is_leaf(p, t) and t["status"] != "cancelled"]


def due(p: dict, tid: str) -> dict | None:
    """The parent of leaf `tid` when all its sub-tasks are done and it was not reviewed since: it is reviewed now.
    The nearest such ancestor first; a grandparent comes when its own children are done."""
    for parent in tickets.ancestors(p, tid):  # nearest first
        leaves = _leaves(p, parent["id"])
        if parent.get(REVIEWED) or not any(x.get("files") for x in leaves):
            continue
        if all(x["status"] == "done" for x in leaves):
            return parent
        return None  # a nearer parent still has work: the ones above it wait
    return None


def due_in(p: dict, sid: str) -> list[dict]:
    """The feature's parents that are due for their review (`due`), deepest first."""
    out: dict[str, dict] = {}
    for t in tickets.for_feature(p, sid):
        if t["status"] == "done" and tickets.is_leaf(p, t) and (parent := due(p, t["id"])) is not None:
            out.setdefault(parent["id"], parent)
    return list(out.values())


def files_of(p: dict, parent: dict) -> list[str]:
    """What its leaves changed: their declared files and the files of their done_when tests."""
    out: list[str] = []
    for t in _leaves(p, parent["id"]):
        out += [*(t.get("files") or []), *(str(x).split("::")[0] for x in t.get("done_when") or [])]
    return list(dict.fromkeys(out))


def owner(p: dict, parent: dict, finding: str) -> dict | None:
    """The leaf whose files the finding names (the last one, when several do)."""
    named = [t for t in _leaves(p, parent["id"]) if any(f and f in finding for f in t.get("files") or [])]
    return named[-1] if named else None


def review(pid: str, stop_ev, parent_id: str, specify: Callable[[str, dict], str | None]) -> bool:
    """Review the parent. `specify(finding, parent)`: a new leaf under the parent for a finding no leaf owns; returns
    its id (None: it could not, the finding goes to the parent's thread for the user). Returns whether it passed."""
    p = store.load(pid)
    parent = tickets.get(p, parent_id)
    if parent is None:
        return True
    changed = files_of(p, parent)
    runner.step(pid, "review", f"QA: reviewing {parent_id} now that its sub-tasks are done")
    info = "All sub-tasks passed their checks: " + ", ".join(t["id"] for t in _leaves(p, parent_id))
    verdict = TicketQA(pid, parent_id, changed, info, should_stop=stop_ev.is_set, meter=runner.meter(p)).verdict()
    runner.check(stop_ev)
    if verdict.get("passed") or verdict.get("no_verdict"):
        store.mutate(pid, lambda p: _mark(p, parent_id, True))
        store.emit(pid, "info", f"{parent_id} passed its review ({len(changed)} files)")
        return True
    finding = "\n".join(x for x in (verdict.get("evidence", ""),
                                    f"Fix: {verdict['fix_instructions']}" if verdict.get("fix_instructions") else "",
                                    f"Missing: {verdict['missing']}" if verdict.get("missing") else "") if x)
    finding = finding or "the parent's review found it not done"
    leaf = owner(p, parent, finding)
    if leaf is not None:
        def back(p: dict) -> None:  # its escalation ladder decides how far it goes (loop/features.py _climb)
            tickets.qa_fail(p, leaf["id"], [finding], f"review of {parent_id}")
            _mark(p, parent_id, False)
        store.mutate(pid, back)
        store.emit(pid, "warn", f"{parent_id} failed its review: {leaf['id']} reopened with the finding")
        return False
    new = specify(finding, parent)
    def note(p: dict) -> None:
        tickets.comment(p, parent_id, "qa", f"Review of {parent_id}: FAIL.\n{finding}", kind="finding")
        _mark(p, parent_id, False)
    store.mutate(pid, note)
    store.emit(pid, "warn", f"{parent_id} failed its review: " + (f"new leaf {new} for the finding" if new else
                                                                  "no leaf owns the finding: it waits on the parent"))
    return False
