"""Project lifecycle, human approval points and the decision log (the orchestrator's state; no LLM).

Lifecycle:  IDEA -> DISCOVERY -> REQUIREMENTS -> PLANNING -> IMPLEMENTATION -> QA -> COMPLETED
A project moves back when new information, failed validation or user feedback requires it.

Approval points (settings APPROVE_*): when one is on, the loop stops at it with status "awaiting_approval" and a
pending request. Approve -> the decision is logged and the loop resumes. Reject (with feedback) -> logged, and the
project goes back to the stage that has to change. An approval is bound to a fingerprint of the approved
artifact, so a changed artifact needs approval again.
"""
import hashlib
import json
import time

from ..core import config

STAGES = ("idea", "discovery", "requirements", "planning", "implementation", "qa", "completed")
GATES = {  # gate -> (setting, title, stage the project returns to on rejection)
    "concept": ("APPROVE_CONCEPT", "Approve the product concept", "discovery"),
    "requirements": ("APPROVE_REQUIREMENTS", "Approve the user stories", "requirements"),
    "architecture": ("APPROVE_ARCHITECTURE", "Approve the architecture and feature plan", "planning"),
    "scope": ("APPROVE_SCOPE", "Approve a scope change", "requirements"),
    "acceptance": ("APPROVE_ACCEPTANCE", "Accept the final implementation", "implementation"),
}


def _now() -> float:
    return round(time.time(), 1)


def stage(p: dict) -> str:
    return p.get("stage") or "idea"


def log(p: dict, kind: str, text: str, by: str = "orchestrator", ref: str = "") -> dict:
    """Append to the decision log: approval, rejection, stage, decision (agents), request."""
    entry = {"t": _now(), "stage": stage(p), "kind": kind, "by": by, "text": text[:2000], "ref": ref}
    p.setdefault("decisions", []).append(entry)
    return entry


def set_stage(p: dict, new: str, reason: str, by: str = "orchestrator") -> bool:
    """Move the project to a lifecycle stage; logs real changes. Returns whether it changed."""
    if new not in STAGES:
        raise ValueError(f"unknown stage {new!r}")
    old = stage(p)
    if old == new:
        return False
    p["stage"] = new
    back = STAGES.index(new) < STAGES.index(old)
    log(p, "stage", f"{old} -> {new}{' (back)' if back else ''}: {reason}", by)
    return True


def fingerprint(p: dict, gate: str) -> str:
    """What an approval covers. A different fingerprint later means the artifact changed."""
    if gate == "concept":
        data = p.get("concept") or {}
    elif gate in ("requirements", "scope"):
        data = [[r["id"], r["title"], r.get("acceptance_criteria"), r.get("kind")] for r in p["requirements"]] + \
            [[s["id"], s.get("story"), s.get("requirements")] for s in p.get("stories") or []]
    elif gate == "architecture":
        plan = p.get("plan") or {}
        features = [[s["id"], s["requirements"]] for s in plan.get("features") or []]
        data = [plan.get("stack"), plan.get("contract"), features]
    else:  # acceptance: the verified state
        data = [p.get("iteration"), [[r["id"], (r.get("result") or {}).get("passed")] for r in p["requirements"]]]
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def enabled(gate: str) -> bool:
    return bool(config.value(GATES[gate][0]))


def approved(p: dict, gate: str) -> bool:
    return (p.get("approvals") or {}).get(gate, {}).get("fingerprint") == fingerprint(p, gate)


def needs(p: dict, gate: str) -> bool:
    """True when this approval point is on and the current artifact is not approved yet."""
    return enabled(gate) and not approved(p, gate)


def request(p: dict, gate: str, summary: str) -> dict:
    """Open an approval request (the caller then stops the loop)."""
    req = {"gate": gate, "title": GATES[gate][1], "summary": summary[:6000], "fingerprint": fingerprint(p, gate),
           "requested": _now(), "stage": stage(p)}
    p["approval"] = req
    log(p, "request", f"{req['title']}", ref=gate)
    return req


def decide(p: dict, approve: bool, feedback: str = "", by: str = "user") -> dict:
    """Resolve the pending request. Returns it (with 'approved' and 'feedback')."""
    req = p.get("approval")
    if not req:
        raise RuntimeError("no approval is pending")
    gate = req["gate"]
    p["approval"] = None
    if approve:
        p.setdefault("approvals", {})[gate] = {"fingerprint": fingerprint(p, gate), "at": _now(), "by": by}
        log(p, "approval", f"{req['title']}: approved" + (f". {feedback}" if feedback else ""), by, gate)
    else:
        (p.get("approvals") or {}).pop(gate, None)
        log(p, "rejection", f"{req['title']}: rejected. {feedback or '(no feedback)'}", by, gate)
        set_stage(p, GATES[gate][2], f"{gate} rejected", by)
    return {**req, "approved": approve, "feedback": feedback}


def markdown(p: dict) -> str:
    lines = [f"# Decisions: {p['name']}", "", f"Stage: **{stage(p)}**", ""]
    for d in p.get("decisions") or []:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(d["t"]))
        lines.append(f"- {when} · {d['stage']} · {d['kind']} · {d['by']}: {d['text']}")
    return "\n".join(lines) + "\n"
