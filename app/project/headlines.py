"""What a project's card on the Projects screen says: its lanes in work and the one or two things that matter most
(pure function over the project dict, no LLM, no I/O)."""
from . import clarify

IDLE = ("idle", "draft", "stopped", "")


def _failing(p: dict) -> str:
    """'REQ-2 failing in F2', or '' when nothing fails."""
    ids = [r["id"] for r in p.get("requirements") or [] if r.get("result") and not r["result"].get("passed")]
    if not ids:
        return ""
    if len(ids) > 1:
        return f"{ids[0]} and {len(ids) - 1} more failing"
    lanes = [f["id"] for f in (p.get("plan") or {}).get("features") or [] if ids[0] in (f.get("requirements") or [])]
    return f"{ids[0]} failing" + (f" in {lanes[-1]}" if lanes else "")


def _question(p: dict) -> dict | None:
    asked = [c for c in clarify.pending(p) if c["status"] == "open"]
    if not asked:
        return None
    c = asked[0]
    ticket = next((t for t in p.get("tickets") or [] if t["id"] == c["ref"]), None)
    return {"by": c["by"], "text": f"asks a question that blocks {(ticket or {}).get('feature') or c['ref']}"}


def _state(p: dict) -> str:
    """One sentence about the project when nothing fails and nobody asks."""
    status, total = p.get("status") or "", len(p.get("requirements") or [])
    if status == "done":
        return "Everything is verified"
    if status == "awaiting_approval":
        return (p.get("approval") or {}).get("title") or "Waits for your approval"
    if status in IDLE:
        return "Start the loop when the stories are ready" if total else "Describe the product in a chat"
    return p.get("phase_detail") or ""


def of(p: dict, limit: int = 2) -> dict:
    """{"lanes": features in work, "lines": [{"tone": "bad" | "idle" | "", "by": agent or "", "text"}]}."""
    lines = []
    if text := _failing(p):
        lines.append({"tone": "bad", "by": "", "text": text})
    if q := _question(p):
        lines.append({"tone": "", **q})
    if p.get("status") in ("needs_attention", "error") and p.get("phase_detail"):
        lines.insert(0, {"tone": "bad", "by": "", "text": p["phase_detail"]})
    if not lines and (text := _state(p)):
        lines.append({"tone": "idle", "by": "", "text": text})
    return {"lanes": len(p.get("lanes") or {}), "lines": lines[:limit]}
