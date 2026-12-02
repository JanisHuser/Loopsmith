"""Ticket pool of the sprint build (pure functions over the project dict, no LLM, no I/O).

Task lifecycle:   BACKLOG -> READY -> ASSIGNED -> IN_PROGRESS -> REVIEW -> QA -> DONE
Additional:       BLOCKED (a dependency failed) · FAILED (out of retries / QA rounds) · CANCELLED · REWORK

- The Scrum Master writes a sprint's tickets into the BACKLOG; a ticket is READY once its dependencies are
  delivered (REVIEW, QA or DONE).
- A worker takes the next READY ticket (ASSIGNED), works on it (IN_PROGRESS) and submits it (REVIEW). A run that
  does not finish goes back to READY until it is out of retries (FAILED).
- When the sprint's tickets are built, the Scrum Master forwards them as one package to QA.
- QA judges per user story (requirement): PASS -> the story's tickets are DONE; FAIL -> they go to REWORK and QA files
  a bug ticket with the defect (one per failure key, reopened while it keeps failing). Tickets without a story are
  DONE once the functional gates pass.
- When the sprint ends, whatever is not DONE is FAILED (it stays visible on the board).
"""
import time
from typing import Any

TYPES = ("story", "task", "chore", "bug")
STATES = ("backlog", "ready", "assigned", "in_progress", "review", "qa", "done",
          "blocked", "failed", "cancelled", "rework")
DELIVERED = ("review", "qa", "done")  # satisfies a dependency
TERMINAL = ("done", "failed", "cancelled")


def _now() -> float:
    return round(time.time(), 1)


def all_(p: dict) -> list[dict]:
    return p.setdefault("tickets", [])


def get(p: dict, tid: str) -> dict | None:
    return next((t for t in all_(p) if t["id"] == tid), None)


def for_sprint(p: dict, sid: str) -> list[dict]:
    return [t for t in all_(p) if t["sprint"] == sid]


def _num(t: dict) -> int:
    return int(t["id"].split("-")[1])


def add(p: dict, sprint: str, title: str, kind: str = "task", description: str = "",
        acceptance: list[str] | None = None, requirements: list[str] | None = None,
        depends_on: list[str] | None = None, by: str = "scrum-master", key: str = "", story: str = "") -> dict:
    tickets = all_(p)
    n = max((_num(t) for t in tickets), default=0) + 1
    known = {t["id"] for t in tickets}
    req_ids = {r["id"] for r in p.get("requirements") or []}
    t: dict[str, Any] = {
        "id": f"TKT-{n}", "sprint": sprint, "type": kind if kind in TYPES else "task", "title": title.strip()[:200],
        "description": description.strip(), "acceptance": [str(a) for a in acceptance or [] if str(a).strip()],
        "requirements": [r for r in requirements or [] if r in req_ids],
        "story": story if story in {s["id"] for s in p.get("stories") or []} else "",
        "depends_on": [d for d in depends_on or [] if d in known], "status": "backlog", "key": key,
        "created_by": by, "assignee": "", "attempts": 0, "report": None, "waiting_on": "",
        "history": [{"t": _now(), "status": "backlog", "by": by, "note": "created"}]}
    tickets.append(t)
    return t


def set_status(p: dict, tid: str, status: str, by: str, note: str = "") -> dict:
    t = get(p, tid)
    if t is None:
        raise KeyError(tid)
    if status not in STATES:
        raise ValueError(f"unknown status {status!r}")
    if t["status"] == status and not note:
        return t
    t["status"] = status
    if status in ("assigned", "in_progress"):
        t["assignee"] = by
    t["history"].append({"t": _now(), "status": status, "by": by, "note": note[:500]})
    return t


def refresh(p: dict, sid: str) -> None:
    """BACKLOG -> READY once dependencies are delivered; BLOCKED while one of them failed or was cancelled."""
    status = {t["id"]: t["status"] for t in all_(p)}
    for t in for_sprint(p, sid):
        if t["status"] not in ("backlog", "blocked") or t.get("waiting_on"):  # waiting for the user's answer
            continue
        deps = [status.get(d) for d in t["depends_on"]]
        if any(s in ("failed", "cancelled") for s in deps):
            if t["status"] != "blocked":
                set_status(p, t["id"], "blocked", "scrum-master", "a dependency failed")
        elif all(s in DELIVERED for s in deps):
            set_status(p, t["id"], "ready", "scrum-master", "dependencies delivered" if deps else "")


def ready(p: dict, sid: str) -> list[dict]:
    """READY tickets of a sprint: bugs first, then in creation order."""
    refresh(p, sid)
    out = [t for t in for_sprint(p, sid) if t["status"] == "ready"]
    return sorted(out, key=lambda t: (t["type"] != "bug", _num(t)))


def requeue_orphans(p: dict, sid: str) -> list[str]:
    """Tickets a stopped run left ASSIGNED or IN_PROGRESS have no worker any more: back to READY."""
    out = []
    for t in for_sprint(p, sid):
        if t["status"] in ("assigned", "in_progress"):
            set_status(p, t["id"], "ready", "scrum-master", "worker stopped; taken again")
            out.append(t["id"])
    return out


def take(p: dict, sid: str, worker: str) -> dict | None:
    """Assign the next READY ticket to `worker`. Waiting dependencies never deadlock a sprint: when nothing is ready
    and nothing is being worked on, the oldest BACKLOG ticket is taken anyway."""
    r = ready(p, sid)
    if not r:
        busy = any(t["status"] in ("assigned", "in_progress") for t in for_sprint(p, sid))
        waiting = [t for t in for_sprint(p, sid) if t["status"] == "backlog"]
        if busy or not waiting:
            return None
        set_status(p, waiting[0]["id"], "ready", "scrum-master", "dependencies not delivered; taken anyway")
        r = [waiting[0]]
    return set_status(p, r[0]["id"], "assigned", worker)


def submit(p: dict, tid: str, worker: str, report: dict | None = None) -> dict:
    t = set_status(p, tid, "review", worker, (report or {}).get("summary", "")[:300])
    t["report"] = report
    return t


def retry(p: dict, tid: str, worker: str, reason: str, max_retries: int) -> dict:
    """A worker run that did not finish: back to READY, or FAILED when out of retries."""
    t = get(p, tid)
    if t is None:
        raise KeyError(tid)
    t["attempts"] += 1
    if t["attempts"] > max_retries:
        return set_status(p, tid, "failed", "scrum-master", f"gave up after {t['attempts']} attempts: {reason}")
    return set_status(p, tid, "ready", "scrum-master", f"retry {t['attempts']}/{max_retries}: {reason}")


def to_qa(p: dict, sid: str) -> list[str]:
    """The Scrum Master forwards everything submitted (REVIEW) to QA as one implementation package."""
    out = []
    for t in for_sprint(p, sid):
        if t["status"] == "review":
            set_status(p, t["id"], "qa", "scrum-master", "implementation package to QA")
            out.append(t["id"])
    return out


def file_bug(p: dict, sid: str, key: str, title: str, description: str, requirements: list[str],
             round_no: int) -> dict:
    """QA: one bug per failure key per sprint; a bug that came back from a fix but still fails is reopened."""
    t = next((t for t in for_sprint(p, sid) if t["type"] == "bug" and t["key"] == key), None)
    if t is None:
        t = add(p, sid, title, "bug", description, requirements=requirements, by="qa", key=key)
        return set_status(p, t["id"], "ready", "qa", f"defect found in QA round {round_no}")
    t["description"] = description.strip()
    if t["status"] not in ("ready", "assigned", "in_progress"):
        set_status(p, t["id"], "ready", "qa", f"still failing in QA round {round_no}")
    return t


def apply_qa(p: dict, sid: str, passed: set[str], failed: set[str], gates_ok: bool, round_no: int) -> None:
    """QA verdicts per story. passed/failed: requirement ids; bug keys not in `failed` (and gates when gates_ok)
    count as fixed."""
    for t in for_sprint(p, sid):
        if t["status"] not in ("qa", "rework", "review"):
            continue
        if t["type"] == "bug":
            fixed = t["key"] not in failed and (gates_ok or not t["key"].startswith("gate:"))
            if fixed:
                set_status(p, t["id"], "done", "qa", f"PASS in QA round {round_no}")
            continue
        reqs = set(t["requirements"])
        if reqs & failed:
            set_status(p, t["id"], "rework", "qa", f"FAIL in QA round {round_no}: {', '.join(sorted(reqs & failed))}")
        elif (reqs and reqs <= passed) or (not reqs and gates_ok):
            set_status(p, t["id"], "done", "qa", f"PASS in QA round {round_no}")


def close_sprint(p: dict, sid: str) -> list[str]:
    """Sprint end: whatever is not DONE (or cancelled) is FAILED."""
    out = []
    for t in for_sprint(p, sid):
        if t["status"] not in TERMINAL:
            set_status(p, t["id"], "failed", "scrum-master", f"sprint ended in {t['status']}")
            out.append(t["id"])
    return out


def brief(t: dict) -> str:
    """The ticket as a worker sees it."""
    lines = [f"TICKET {t['id']} ({t['type']}): {t['title']}"]
    if t["description"]:
        lines += ["", t["description"]]
    if t["acceptance"]:
        lines += ["", "Done when:", *[f"- {a}" for a in t["acceptance"]]]
    if t["requirements"]:
        lines += ["", f"User stories: {', '.join(t['requirements'])}"]
    return "\n".join(lines)


def listing(p: dict, sid: str | None = None) -> str:
    rows = [t for t in all_(p) if sid is None or t["sprint"] == sid]
    return "\n".join(f"{t['id']} [{t['status']}] {t['type']}: {t['title']}"
                     + (f" ({', '.join(t['requirements'])})" if t["requirements"] else "")
                     + (f" after {', '.join(t['depends_on'])}" if t["depends_on"] else "") for t in rows) or "(none)"
