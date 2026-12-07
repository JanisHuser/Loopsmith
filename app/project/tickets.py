"""Ticket pool of the sprint build (pure functions over the project dict, no LLM, no I/O).

Task lifecycle:   BACKLOG -> READY -> ASSIGNED -> IN_PROGRESS -> REVIEW -> QA -> DONE
QA failure:       QA -> REOPENED -> IN_PROGRESS (fixer) -> QA -> ...   (the same ticket, never a new one)
Additional:       BLOCKED (a dependency failed / waits for the user) · FAILED (out of retries, sprint ended) · CANCELLED

Tree: any ticket can have a parent, whatever its type, at any depth (`parent`). The type only says what kind of work
it is. Leaves are the work: a worker only takes a ticket without open children. A ticket with children (a container)
takes its build status from them: IN_PROGRESS while one of them is being worked on, REVIEW once all are delivered.
It is DONE only when all its children are.

Comments (`comments`): a thread on the ticket. The user and the agents write there. Agents work with a ticket only
through tools (app/agents/task_tools.py): read_task, read_comments, write_comment. A worker's finish report is posted to the
thread as its comment (kind "report"), a QA failure as QA's comment (kind "finding"); there is no separate report
or findings store.

Links (`links`): typed references to other tickets (relates_to, regression_of, caused_by, duplicates). Ordering
constraints stay in `depends_on` (shown as "blocked by").

- The Scrum Master writes a sprint's tickets into the BACKLOG; a ticket is READY once its dependencies are
  delivered (REVIEW, QA or DONE).
- A worker takes the next READY leaf (ASSIGNED), works on it (IN_PROGRESS) and submits it (REVIEW). A run that
  does not finish goes back to READY until it is out of retries (FAILED).
- When the sprint's tickets are built, the Scrum Master forwards them as one package to QA.
- QA judges per user story (requirement): PASS -> the tickets serving it are DONE; FAIL -> the topmost tickets that
  serve it are REOPENED with the QA finding attached, and a fixer works on them. Their sub-tasks stay as they are.
  A failure no ticket of the sprint owns (a gate, a regression of an earlier sprint) becomes a bug ticket, linked to
  the earlier ticket when there is one. Tickets without a story are DONE once the functional gates pass.
- When the sprint ends, whatever is not DONE is FAILED (it stays visible on the board).
"""
import time
from typing import Any

TYPES = ("story", "task", "chore", "bug")
STATES = ("backlog", "ready", "assigned", "in_progress", "review", "qa", "done",
          "blocked", "failed", "cancelled", "reopened")
LINK_TYPES = ("relates_to", "regression_of", "caused_by", "duplicates")
DELIVERED = ("review", "qa", "done")  # satisfies a dependency
TERMINAL = ("done", "failed", "cancelled")
REOPENABLE = ("review", "qa", "done", "reopened")  # what a QA failure sends back
WORKING = ("assigned", "in_progress", "reopened")


def _now() -> float:
    return round(time.time(), 1)


def all_(p: dict) -> list[dict]:
    return p.setdefault("tickets", [])


def migrate(p: dict) -> None:
    """Older projects: tree and link fields, REWORK became REOPENED, report and findings moved into the thread."""
    for t in all_(p):
        t.setdefault("parent", "")
        t.setdefault("links", [])
        t.setdefault("reopens", 0)
        t.setdefault("comments", [])
        if t["status"] == "rework":
            t["status"] = "reopened"
        _legacy_to_comments(t)


def _legacy_to_comments(t: dict) -> None:
    """Older tickets kept the worker report and QA's findings apart from the thread: post them as comments, in time
    order, and drop the old fields."""
    rep, findings = t.pop("report", None), t.pop("findings", None) or []
    added = [{"t": f.get("t") or _now(), "by": "qa", "text": finding_text(f.get("round", 0), f.get("key", ""),
                                                                           f.get("text", "")), "kind": "finding"}
             for f in findings if f.get("text")]
    text = report_text(rep)
    if text:
        delivered = [h for h in t.get("history") or [] if h.get("status") in ("review", "qa")]
        h = delivered[-1] if delivered else {}
        added.append({"t": h.get("t") or _now(), "by": h.get("by") or t.get("assignee") or "worker",
                      "text": "Report: " + text, "kind": "report"})
    if not added:
        return
    t["comments"] = sorted(t["comments"] + added, key=lambda c: c["t"])
    for i, c in enumerate(t["comments"], 1):
        c["id"] = i


def get(p: dict, tid: str) -> dict | None:
    return next((t for t in all_(p) if t["id"] == tid), None)


def _need(p: dict, tid: str) -> dict:
    t = get(p, tid)
    if t is None:
        raise KeyError(tid)
    return t


def for_sprint(p: dict, sid: str) -> list[dict]:
    return [t for t in all_(p) if t["sprint"] == sid]


def _num(t: dict) -> int:
    return int(t["id"].split("-")[1])


# --------------------------------------------------------------------------- tree
def children(p: dict, tid: str) -> list[dict]:
    return [t for t in all_(p) if t.get("parent") == tid]


def _open_children(p: dict, tid: str) -> list[dict]:
    return [c for c in children(p, tid) if c["status"] != "cancelled"]


def is_leaf(p: dict, t: dict) -> bool:
    return not _open_children(p, t["id"])


def ancestors(p: dict, tid: str) -> list[dict]:
    """Parent first, root last. Stops at a cycle (set_parent prevents them; data written by hand may not)."""
    out: list[dict] = []
    seen = {tid}
    t = get(p, tid)
    while t and t.get("parent") and t["parent"] not in seen:
        seen.add(t["parent"])
        t = get(p, t["parent"])
        if t:
            out.append(t)
    return out


def descendants(p: dict, tid: str) -> list[dict]:
    out: list[dict] = []
    todo, seen = [tid], {tid}
    while todo:
        for c in children(p, todo.pop()):
            if c["id"] not in seen:
                seen.add(c["id"])
                out.append(c)
                todo.append(c["id"])
    return out


def depth(p: dict, tid: str) -> int:
    return len(ancestors(p, tid))


def set_parent(p: dict, tid: str, parent: str, by: str = "user") -> dict:
    """Move a ticket under `parent` ('' makes it top level). Refuses cycles."""
    t = _need(p, tid)
    parent = (parent or "").strip()
    if parent:
        if parent == tid:
            raise ValueError("a ticket cannot be its own parent")
        if get(p, parent) is None:
            raise ValueError(f"unknown ticket {parent}")
        if parent in {d["id"] for d in descendants(p, tid)}:
            raise ValueError(f"{parent} is below {tid}: that would make a cycle")
    if t.get("parent", "") != parent:
        t["parent"] = parent
        t["history"].append({"t": _now(), "status": t["status"], "by": by,
                             "note": f"moved under {parent}" if parent else "moved to the top level"})
    return t


# --------------------------------------------------------------------------- links
def link(p: dict, tid: str, kind: str, other: str) -> dict:
    t = _need(p, tid)
    if kind not in LINK_TYPES:
        raise ValueError(f"unknown link type {kind!r}")
    if other == tid or get(p, other) is None:
        raise ValueError(f"cannot link {tid} to {other!r}")
    if not any(x["type"] == kind and x["ticket"] == other for x in t["links"]):
        t["links"].append({"type": kind, "ticket": other})
    return t


def unlink(p: dict, tid: str, kind: str, other: str) -> dict:
    t = _need(p, tid)
    t["links"] = [x for x in t["links"] if not (x["type"] == kind and x["ticket"] == other)]
    return t


def incoming(p: dict, tid: str) -> list[dict]:
    """Links other tickets have to this one: [{type, ticket}] with ticket = the other ticket."""
    return [{"type": x["type"], "ticket": t["id"]} for t in all_(p) for x in t.get("links") or [] if x["ticket"] == tid]


# --------------------------------------------------------------------------- edits
def edit(p: dict, tid: str, by: str, title: str | None = None, description: str | None = None,
         acceptance: list[str] | None = None, kind: str | None = None) -> dict:
    """Change what a ticket says (None leaves a field as it is). The history notes which fields changed."""
    t = _need(p, tid)
    new: dict[str, Any] = {}
    if title is not None:
        if not title.strip():
            raise ValueError("a ticket needs a title")
        new["title"] = title.strip()[:200]
    if description is not None:
        new["description"] = description.strip()
    if acceptance is not None:
        new["acceptance"] = [str(a).strip() for a in acceptance if str(a).strip()]
    if kind is not None:
        if kind not in TYPES:
            raise ValueError(f"unknown ticket type {kind!r}")
        new["type"] = kind
    changed = [k for k, v in new.items() if t.get(k) != v]
    if changed:
        t.update({k: new[k] for k in changed})
        t["history"].append({"t": _now(), "status": t["status"], "by": by, "note": f"edited: {', '.join(changed)}"})
    return t


# --------------------------------------------------------------------------- comments
def comment(p: dict, tid: str, by: str, text: str, kind: str = "") -> dict:
    """Add a comment to the ticket's thread. Returns the comment.
    kind: "" (a remark), "report" (a worker's finish report) or "finding" (what QA found)."""
    t = _need(p, tid)
    text = text.strip()
    if not text:
        raise ValueError("empty comment")
    thread = t.setdefault("comments", [])
    c = {"id": len(thread) + 1, "t": _now(), "by": by, "text": text[:4000]}
    if kind:
        c["kind"] = kind
    thread.append(c)
    return c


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


def finding_text(round_no: int, key: str, text: str) -> str:
    return f"QA round {round_no}: {key} FAILS.\n{text.strip()}"


def attach_report(p: dict, tid: str, by: str, rep: dict | None) -> dict | None:
    """Post the worker's finish report as the worker's comment. Returns the comment (None for an empty report)."""
    text = report_text(rep)
    return comment(p, tid, by, "Report: " + text, kind="report") if text else None


def thread_text(t: dict, last: int = 20) -> str:
    """The comment thread as an agent reads it (read_comments)."""
    thread = t.get("comments") or []
    if not thread:
        return f"{t['id']} has no comments yet."
    rows = [f"[{c['id']}] {c['by']}" + (f" ({c['kind']})" if c.get("kind") else "") + f": {c['text']}"
            for c in thread[-last:]]
    if len(thread) > last:
        rows.insert(0, f"({len(thread) - last} earlier comment(s) not shown)")
    return f"COMMENTS ON {t['id']} (oldest first):\n" + "\n".join(rows)


# --------------------------------------------------------------------------- lifecycle
def add(p: dict, sprint: str, title: str, kind: str = "task", description: str = "",
        acceptance: list[str] | None = None, requirements: list[str] | None = None,
        depends_on: list[str] | None = None, by: str = "scrum-master", key: str = "", story: str = "",
        parent: str = "", links: list[dict] | None = None) -> dict:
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
        "parent": parent if parent in known else "",
        "links": [{"type": x["type"], "ticket": x["ticket"]} for x in links or []
                  if x.get("type") in LINK_TYPES and x.get("ticket") in known],
        "reopens": 0, "comments": [],
        "created_by": by, "assignee": "", "attempts": 0, "waiting_on": "",
        "history": [{"t": _now(), "status": "backlog", "by": by, "note": "created"}]}
    tickets.append(t)
    return t


def set_branch(p: dict, tid: str, branch: str) -> dict:
    """Link the ticket to the git branch its work is done on (kept once set, so renaming the ticket does not move
    its work to another branch)."""
    t = _need(p, tid)
    t["branch"] = t.get("branch") or branch
    return t


def set_status(p: dict, tid: str, status: str, by: str, note: str = "") -> dict:
    t = _need(p, tid)
    if status not in STATES:
        raise ValueError(f"unknown status {status!r}")
    if t["status"] == status and not note:
        return t
    t["status"] = status
    if status in ("assigned", "in_progress"):
        t["assignee"] = by
    t["history"].append({"t": _now(), "status": status, "by": by, "note": note[:500]})
    return t


def rollup(p: dict, sid: str) -> None:
    """Containers that were never reopened follow their children: IN_PROGRESS once one of them started, REVIEW
    once all are delivered. Deepest first, so a change travels up the whole tree. After a reopen, QA and the fixer
    drive the container itself."""
    mine = sorted(for_sprint(p, sid), key=lambda t: -depth(p, t["id"]))
    for t in mine:
        kids = _open_children(p, t["id"])
        if not kids or t["reopens"] or t["status"] not in ("backlog", "ready", "in_progress", "review"):
            continue
        sts = [c["status"] for c in kids]
        if all(s in DELIVERED for s in sts):
            if t["status"] != "review":
                set_status(p, t["id"], "review", "scrum-master", "all sub-tasks delivered")
        elif any(s not in ("backlog", "ready", "blocked") for s in sts) and t["status"] != "in_progress":
            set_status(p, t["id"], "in_progress", "scrum-master", "sub-tasks in progress")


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
    rollup(p, sid)


def ready(p: dict, sid: str) -> list[dict]:
    """READY leaves of a sprint: bugs first, then in creation order."""
    refresh(p, sid)
    out = [t for t in for_sprint(p, sid) if t["status"] == "ready" and is_leaf(p, t)]
    return sorted(out, key=lambda t: (t["type"] != "bug", _num(t)))


def requeue_orphans(p: dict, sid: str) -> list[str]:
    """Tickets a stopped run left ASSIGNED or IN_PROGRESS have no worker any more: back to READY (REOPENED when a
    fixer was working on a QA finding). Containers are left to rollup."""
    out = []
    for t in for_sprint(p, sid):
        if t["status"] in ("assigned", "in_progress") and (is_leaf(p, t) or t["reopens"]):
            back = "reopened" if t["reopens"] else "ready"
            set_status(p, t["id"], back, "scrum-master", "worker stopped; taken again")
            out.append(t["id"])
    return out


def take(p: dict, sid: str, worker: str) -> dict | None:
    """Assign the next READY leaf to `worker`. Waiting dependencies never deadlock a sprint: when nothing is ready
    and nothing is being worked on, the oldest BACKLOG leaf is taken anyway."""
    r = ready(p, sid)
    if not r:
        busy = any(t["status"] in ("assigned", "in_progress") and is_leaf(p, t) for t in for_sprint(p, sid))
        waiting = [t for t in for_sprint(p, sid) if t["status"] == "backlog" and is_leaf(p, t)]
        if busy or not waiting:
            return None
        set_status(p, waiting[0]["id"], "ready", "scrum-master", "dependencies not delivered; taken anyway")
        r = [waiting[0]]
    return set_status(p, r[0]["id"], "assigned", worker)


def hand_over(p: dict, tid: str, worker: str) -> dict:
    """The user gives a ticket to a worker now, whatever its status. Only leaves: a ticket with open sub-tasks is
    built through them. A question the ticket waited on no longer holds it back."""
    t = _need(p, tid)
    if not is_leaf(p, t):
        raise ValueError(f"{tid} has sub-tasks: give those to the worker")
    t["waiting_on"] = ""
    return set_status(p, tid, "assigned", worker, "given to the worker by the user")


def submit(p: dict, tid: str, worker: str, report: dict | None = None) -> dict:
    t = set_status(p, tid, "review", worker, (report or {}).get("summary", "")[:300])
    attach_report(p, tid, worker, report)
    return t


def retry(p: dict, tid: str, worker: str, reason: str, max_retries: int) -> dict:
    """A worker run that did not finish: back to READY, or FAILED when out of retries."""
    t = _need(p, tid)
    t["attempts"] += 1
    if t["attempts"] > max_retries:
        return set_status(p, tid, "failed", "scrum-master", f"gave up after {t['attempts']} attempts: {reason}")
    return set_status(p, tid, "ready", "scrum-master", f"retry {t['attempts']}/{max_retries}: {reason}")


def to_qa(p: dict, sid: str) -> list[str]:
    """The Scrum Master forwards everything submitted (REVIEW) to QA as one implementation package."""
    rollup(p, sid)
    out = []
    for t in for_sprint(p, sid):
        if t["status"] == "review":
            set_status(p, t["id"], "qa", "scrum-master", "implementation package to QA")
            out.append(t["id"])
    return out


# --------------------------------------------------------------------------- QA
def owners(p: dict, sid: str, key: str) -> list[dict]:
    """The topmost tickets of the sprint that serve requirement `key` (none of their ancestors serves it too).
    Failed and cancelled tickets own nothing."""
    serving = [t for t in for_sprint(p, sid) if key in t["requirements"] and t["status"] not in ("failed", "cancelled")]
    ids = {t["id"] for t in serving}
    return [t for t in serving if not any(a["id"] in ids for a in ancestors(p, t["id"]))]


def reopen(p: dict, tid: str, key: str, text: str, round_no: int, by: str = "qa") -> dict:
    """QA failure: the ticket goes back, with what QA found as QA's comment."""
    t = _need(p, tid)
    comment(p, tid, by, finding_text(round_no, key, text), kind="finding")
    t["reopens"] += 1
    return set_status(p, tid, "reopened", by, f"FAIL in QA round {round_no}: {key}")


def file_bug(p: dict, sid: str, key: str, title: str, description: str, requirements: list[str],
             round_no: int) -> dict:
    """A failure no ticket of the sprint owns (a gate, a regression of an earlier sprint): one bug per failure key per
    sprint, reopened while it keeps failing. A regression links the latest earlier ticket that served it."""
    t = next((t for t in for_sprint(p, sid) if t["type"] == "bug" and t["key"] == key), None)
    if t is None:
        earlier = [x for x in all_(p) if x["sprint"] != sid and key in x["requirements"]]
        links = [{"type": "regression_of", "ticket": max(earlier, key=_num)["id"]}] if earlier else []
        t = add(p, sid, title, "bug", description, requirements=requirements, by="qa", key=key, links=links)
        return set_status(p, t["id"], "ready", "qa", f"defect found in QA round {round_no}")
    t["description"] = description.strip()
    if t["status"] not in ("ready", "assigned", "in_progress"):
        set_status(p, t["id"], "ready", "qa", f"still failing in QA round {round_no}")
    return t


def apply_qa(p: dict, sid: str, passed: set[str], failed: set[str], gates_ok: bool, round_no: int,
             details: dict[str, str] | None = None) -> None:
    """QA verdicts per story. passed/failed: requirement ids (and gate:<kind> keys); details: what failed, per key.
    A failing requirement reopens its owners; a ticket whose requirements all pass is DONE, a container only once
    all its children are. Bug keys not in `failed` (and gates when gates_ok) count as fixed."""
    details = details or {}
    reopened: set[str] = set()
    for key in sorted(k for k in failed if not k.startswith("gate:")):
        for t in owners(p, sid, key):
            if t["status"] in REOPENABLE and t["type"] != "bug":
                reopen(p, t["id"], key, details.get(key, f"{key} fails QA"), round_no)
                reopened.add(t["id"])
    for t in sorted(for_sprint(p, sid), key=lambda t: -depth(p, t["id"])):  # children before their parents
        if t["id"] in reopened or t["status"] not in ("qa", "review", "reopened"):
            continue
        if t["type"] == "bug" and t["key"]:
            if t["key"] not in failed and (gates_ok or not t["key"].startswith("gate:")):
                set_status(p, t["id"], "done", "qa", f"PASS in QA round {round_no}")
            continue
        reqs = set(t["requirements"])
        if reqs & failed:
            continue  # a sub-task of a reopened owner: it waits for the next round
        kids_done = all(c["status"] == "done" for c in _open_children(p, t["id"]))
        if kids_done and ((reqs and reqs <= passed) or (not reqs and gates_ok)):
            set_status(p, t["id"], "done", "qa", f"PASS in QA round {round_no}")


def close_sprint(p: dict, sid: str) -> list[str]:
    """Sprint end: whatever is not DONE (or cancelled) is FAILED."""
    out = []
    for t in for_sprint(p, sid):
        if t["status"] not in TERMINAL:
            set_status(p, t["id"], "failed", "scrum-master", f"sprint ended in {t['status']}")
            out.append(t["id"])
    return out


# --------------------------------------------------------------------------- text for agents
def brief(t: dict, p: dict | None = None) -> str:
    """The ticket as read_task shows it: where it sits in the tree (with p) and its sub-tasks. The comment thread
    (reports, QA findings, remarks) is not included: agents read it with read_comments."""
    reopened = f", reopened {t['reopens']}x" if t.get("reopens") else ""
    lines = [f"TICKET {t['id']} ({t['type']}{reopened}): {t['title']}"]
    if p is not None:
        up = ancestors(p, t["id"])
        if up:
            lines.append("Part of: " + " > ".join(f"{a['id']} {a['title']}" for a in reversed(up)))
    if t["description"]:
        lines += ["", t["description"]]
    if t["acceptance"]:
        lines += ["", "Done when:", *[f"- {a}" for a in t["acceptance"]]]
    if t["requirements"]:
        lines += ["", f"User stories: {', '.join(t['requirements'])}"]
    if p is not None and (kids := children(p, t["id"])):
        lines += ["", "Sub-tasks:", *[f"- {c['id']} [{c['status']}] {c['title']}" for c in kids]]
    n = len(t.get("comments") or [])
    lines += ["", f"Comments: {n} — read them with read_comments." if n else "Comments: none yet."]
    return "\n".join(lines)


def pointer(t: dict) -> str:
    """What an agent's task says about its ticket: only which one, and how to read it."""
    return (f"TICKET {t['id']} ({t['type']}): {t['title']}\n"
            f"Start by reading the ticket with read_task and its comment thread with read_comments: they hold what "
            f"to build, the latest QA finding and remarks from the user and teammates. Answer remarks addressed to "
            f"you and leave notes for whoever comes next with write_comment.")


def listing(p: dict, sid: str | None = None) -> str:
    """One line per ticket, sub-tasks indented under their parent."""
    rows = [t for t in all_(p) if sid is None or t["sprint"] == sid]
    ids = {t["id"] for t in rows}

    def line(t: dict, level: int) -> list[str]:
        out = ["  " * level + f"{t['id']} [{t['status']}] {t['type']}: {t['title']}"
               + (f" ({', '.join(t['requirements'])})" if t["requirements"] else "")
               + (f" after {', '.join(t['depends_on'])}" if t["depends_on"] else "")]
        for c in children(p, t["id"]):
            if c["id"] in ids and level < 50:
                out += line(c, level + 1)
        return out

    tops = [t for t in rows if t.get("parent", "") not in ids]
    return "\n".join(x for t in tops for x in line(t, 0)) or "(none)"


def get_feature_tickets(feature_id: str) -> list[dict]:
    """Get all tickets belonging to a feature (sprint)."""
    return [t for t in all() if t.get("sprint") == feature_id]


def update_status(ticket_id: str, status: str, comment: str = "") -> dict | None:
    """Update ticket status and optionally add a comment."""
    ticket = get(ticket_id)
    if not ticket:
        return None
    
    # Update the status
    updated_ticket = update(ticket_id, status=status)
    
    # Add comment if provided
    if comment:
        add_comment(ticket_id, comment)
    
    return updated_ticket


def get_all_tickets_by_status(status: str) -> list[dict]:
    """Get all tickets with a specific status."""
    return [t for t in all() if t.get("status") == status]
