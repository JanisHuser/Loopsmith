"""Clarification requests from agents to the user (pure functions over the project dict, no LLM, no I/O).

Workers must report missing information instead of making critical assumptions, and QA answers NEEDS REVIEW when
it cannot verify a story. Both become clarification requests:
  - with an assumption: non-blocking. The agent goes on with the stated assumption; the user can correct it.
  - without: blocking. A ticket waits in BLOCKED until the user answers; a story stays unverified.
The answer is attached to the ticket (description) or the story (clarifications, shown in every agent brief).
"""
import time
from typing import Any

from . import decisions, tickets


def _now() -> float:
    return round(time.time(), 1)


def all_(p: dict) -> list[dict]:
    return p.setdefault("clarifications", [])


def pending(p: dict) -> list[dict]:
    """Requests waiting for the user: blocking ones first, then assumptions to check."""
    return sorted((c for c in all_(p) if c["status"] in ("open", "assumed")), key=lambda c: c["status"] != "open")


def open_for(p: dict, kind: str, ref: str) -> dict | None:
    return next((c for c in all_(p) if c["kind"] == kind and c["ref"] == ref and c["status"] == "open"), None)


def ask(p: dict, kind: str, ref: str, question: str, by: str, assumption: str = "") -> dict:
    """kind: 'ticket' or 'story'. Returns the request (an open one for the same ref is reused)."""
    if kind not in ("ticket", "story"):
        raise ValueError(f"unknown kind {kind!r}")
    if not assumption and (existing := open_for(p, kind, ref)):
        return existing
    n = len(all_(p)) + 1
    c: dict[str, Any] = {"id": f"CLR-{n}", "kind": kind, "ref": ref, "question": question.strip()[:2000],
         "assumption": assumption.strip()[:1000], "by": by, "status": "assumed" if assumption else "open",
         "answer": "", "asked": _now(), "answered": None}
    all_(p).append(c)
    if assumption:
        decisions.log(p, "assumption", f"{ref}: {question} → assumed: {assumption}", by, c["id"])
    else:
        decisions.log(p, "clarification", f"{ref}: {question}", by, c["id"])
        if kind == "ticket" and tickets.get(p, ref):
            t = tickets.set_status(p, ref, "blocked", by, f"waiting for {c['id']}: {question[:200]}")
            t["waiting_on"] = c["id"]
    return c


def answer(p: dict, cid: str, text: str, by: str = "user") -> dict:
    c = next((c for c in all_(p) if c["id"] == cid), None)
    if c is None:
        raise KeyError(cid)
    if c["status"] == "answered":
        raise RuntimeError(f"{cid} is already answered")
    text = text.strip()
    if not text:
        raise ValueError("the answer is empty")
    corrected = c["status"] == "assumed"
    c.update(status="answered", answer=text[:4000], answered=_now())
    note = f"Q: {c['question']}\nA: {text}"
    if c["kind"] == "ticket" and (t := tickets.get(p, c["ref"])):
        t["description"] = f"{t['description']}\n\nClarification ({cid}):\n{note}".strip()
        if t.get("waiting_on") == cid:
            t["waiting_on"] = ""
            tickets.set_status(p, t["id"], "ready", by, f"{cid} answered")
        elif corrected and t["status"] == "done":  # what was built on the assumption is built again
            tickets.set_status(p, t["id"], "ready", by, f"the assumption {cid} was corrected")
            t["priority"] = "A"
            for f in (p.get("plan") or {}).get("features") or []:
                if f["id"] == t["feature"] and f["status"] == "done":
                    f["status"] = "active"
    elif c["kind"] == "story":
        for r in p["requirements"]:
            if r["id"] == c["ref"]:
                r.setdefault("clarifications", []).append({"q": c["question"], "a": text})
                r["passed_review"] = False  # judge it again with the answer
    decisions.log(p, "clarification", f"{c['ref']}: answered {cid}: {text[:300]}", by, cid)
    return c


def withdraw(p: dict, cid: str, why: str, by: str = "qa") -> dict:
    """An open request nobody needs an answer to any more (QA can judge the story again): it no longer waits for
    the user."""
    c = next((c for c in all_(p) if c["id"] == cid), None)
    if c is None:
        raise KeyError(cid)
    if c["status"] != "open":
        return c
    c.update(status="withdrawn", answer=why.strip()[:1000], answered=_now())
    decisions.log(p, "clarification", f"{c['ref']}: {cid} withdrawn: {why[:300]}", by, cid)
    return c


DECIDED = 15  # of the user's answers, every run is told the latest


def decided(p: dict) -> str:
    """What the user answered so far, for every agent: an answer to one ticket holds for the others too."""
    rows = [f"- {c['question']} → {c['answer']}" for c in all_(p) if c["status"] == "answered"][-DECIDED:]
    return "\n\nDecided by the user (holds everywhere):\n" + "\n".join(rows) if rows else ""


def story_lines(r: dict) -> str:
    items = r.get("clarifications") or []
    return "\n".join(["  Clarifications from the user:"] + [f"    - Q: {x['q']}\n      A: {x['a']}" for x in items]) \
        if items else ""
