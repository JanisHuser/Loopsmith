"""What is said on a ticket (`comments`): remarks of the user and the agents, a worker's reports and checkpoints, QA's
findings, the supervisor's diagnoses; and how agents read it. A later comment outranks an earlier one, a remark of the
user outranks them all.
"""
from ..domain.tickets import need, now

DEFAULT_PRIORITY = "B"


def comment(p: dict, tid: str, by: str, text: str, kind: str = "") -> dict:
    """Add a comment to the ticket's thread. Returns the comment.
    kind: "" (a remark), "report" (a worker's finish report), "checkpoint" (a worker's summary of its changes and
    next steps, written near its step limit or when its context was full), "finding" (what QA found) or
    "diagnosis" (the supervisor's, when the ticket kept failing for the same reason)."""
    t = need(p, tid)
    text = text.strip()
    if not text:
        raise ValueError("empty comment")
    thread = t.setdefault("comments", [])
    c = {"id": len(thread) + 1, "t": now(), "by": by, "text": text[:4000]}
    if kind:
        c["kind"] = kind
    thread.append(c)
    return c


def _is_remark(c: dict) -> bool:
    return c.get("by") == "user" and not c.get("kind")


def latest_checkpoint(t: dict) -> str:
    """The text of the ticket's latest checkpoint comment, '' when it has none or a diagnosis or a remark of the user
    came after it: its next steps are what the supervisor found to be wrong, or what the user corrected."""
    c = next((c for c in reversed(t.get("comments") or [])
              if c.get("kind") in ("checkpoint", "diagnosis") or _is_remark(c)), None)
    return c["text"].removeprefix("Checkpoint:").strip() if c and c.get("kind") == "checkpoint" else ""


def latest_diagnosis(t: dict) -> str:
    """The supervisor's latest diagnosis, '' when the user remarked on the ticket after it (latest_remark)."""
    c = next((c for c in reversed(t.get("comments") or []) if c.get("kind") == "diagnosis" or _is_remark(c)), None)
    return c["text"] if c and c.get("kind") == "diagnosis" else ""


def latest_remark(t: dict) -> str:
    """The user's newest remark on the ticket when no finding, diagnosis or checkpoint came after it: what the next
    worker is held to before anything older in the thread. '' otherwise (it was read and worked on since).
    Asked for the run that has just started (features._instruction). A remark made while a run was in flight is not
    worked on by what that run writes after it: it stands for the first run that starts after it. The recipe
    manager's TKT-137 got the three causes of its ten failing tests as a note five minutes into a run; that run's
    checkpoint came after the note, so the next run's task did not carry it, and after 240 steps two of the three
    causes were untouched."""
    thread = t.get("comments") or []
    c = next((c for c in reversed(thread)
              if _is_remark(c) or c.get("kind") in ("finding", "diagnosis", "checkpoint")), None)
    if c and _is_remark(c):
        return c["text"]
    remark = next((c for c in reversed(thread) if _is_remark(c)), None)
    if remark is None:
        return ""
    at = float(remark.get("t") or 0)
    history = t.get("history") or []
    before = [h for h in history if float(h.get("t") or 0) < at]  # in the same tenth of a second: not in flight
    in_flight = bool(before) and before[-1].get("status") == "in_progress"
    started = sum(h.get("status") == "in_progress" and float(h.get("t") or 0) > at for h in history)
    return remark["text"] if in_flight and started <= 1 else ""


def report_text(rep: dict | None) -> str:
    """A worker's finish report as comment text."""
    rep = rep or {}
    parts = [str(rep.get("summary") or "").strip()]
    lists = (("Files changed", "files_changed"), ("Tests run", "tests_run"), ("Known limitations", "known_limitations"),
             ("Open issues", "open_issues"))
    if rep.get("test_results"):
        parts.append(f"Test results: {rep['test_results']}")
    for label, key in lists:
        if rep.get(key):
            parts.append(f"{label}:\n" + "\n".join(f"- {x}" for x in rep[key]))
    return "\n\n".join(x for x in parts if x)


def attach_report(p: dict, tid: str, by: str, rep: dict | None) -> dict | None:
    """Post the worker's finish report as the worker's comment. Returns the comment (None for an empty report)."""
    text = report_text(rep)
    return comment(p, tid, by, "Report: " + text, kind="report") if text else None


SUPERSEDED = ("finding", "diagnosis", "report", "checkpoint")  # kinds of which only the newest comment is current


SUPERSEDED_SHOWN = 200  # characters of an older one that are still shown


def _thread_body(c: dict, newest: dict[str, int]) -> str:
    """The comment's text as the thread shows it: in full, but only the start of a finding, diagnosis, report or
    checkpoint that a newer one of its kind replaced. A ticket that failed QA five times had five findings and a
    diagnosis in its thread, 4000 characters each, and its workers followed the oldest plan as readily as the
    newest."""
    by = newest.get(c.get("kind") or "")
    if by is None or by == c["id"]:
        return c["text"]
    start = " ".join(c["text"][:SUPERSEDED_SHOWN].split())
    return f"{start}{'…' if len(c['text']) > SUPERSEDED_SHOWN else ''} (replaced by [{by}])"


def thread_text(t: dict, last: int = 20) -> str:
    """The comment thread as an agent reads it (read_comments)."""
    thread = t.get("comments") or []
    if not thread:
        return f"{t['id']} has no comments yet."
    newest = {c["kind"]: c["id"] for c in thread if c.get("kind") in SUPERSEDED}
    rows = [f"[{c['id']}] {c['by']}" + (f" ({c['kind']})" if c.get("kind") else "") + f": {_thread_body(c, newest)}"
            for c in thread[-last:]]
    if len(thread) > last:
        rows.insert(0, f"({len(thread) - last} earlier comment(s) not shown)")
    return (f"COMMENTS ON {t['id']} (oldest first; a later comment outranks an earlier one, a remark of the user "
            "outranks them all):\n" + "\n".join(rows))


def pointer(t: dict) -> str:
    """What an agent's task says about its ticket: only which one, and how to read it."""
    return (f"TICKET {t['id']} ({t['type']}): {t['title']}\n"
            f"Start by reading the ticket with read_task and its comment thread with read_comments: they hold what "
            f"to build, the latest QA finding and remarks from the user and teammates. Answer remarks addressed to "
            f"you and leave notes for whoever comes next with write_comment.")


def brief(t: dict, p: dict | None = None) -> str:
    """The ticket as read_task shows it. The comment thread is not included: agents read it with read_comments."""
    reopened = f", failed QA {t['reopens']}x" if t.get("reopens") else ""
    lines = [f"TICKET {t['id']} ({t['type']}, priority {t.get('priority') or DEFAULT_PRIORITY}{reopened}): "
             f"{t['title']}"]
    if t["description"]:
        lines += ["", t["description"]]
    if t["acceptance"]:
        lines += ["", "Done when:", *[f"- {a}" for a in t["acceptance"]]]
    if t["requirements"]:
        names = {r["id"]: r["title"] for r in (p or {}).get("requirements") or []}
        lines += ["", "Requirements: " + ", ".join(f"{r} {names.get(r, '')}".strip() for r in t["requirements"])]
    n = len(t.get("comments") or [])
    lines += ["", f"Comments: {n} — read them with read_comments." if n else "Comments: none yet."]
    return "\n".join(lines)
