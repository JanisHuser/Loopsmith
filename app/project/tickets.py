"""Ticket pool of the feature build (pure functions over the project dict, no LLM, no I/O).

Task lifecycle:   BACKLOG -> READY -> ASSIGNED -> IN_PROGRESS -> REVIEW -> QA -> DONE
QA failure:       QA -> BACKLOG (priority A, findings as comments) -> READY -> ...   (the same ticket, never a new one)
Additional:       BLOCKED (a dependency failed / waits for the user) · FAILED (out of retries, feature ended)
                  · CANCELLED

Tree: any ticket can have a parent, whatever its type, at any depth (`parent`). The type only says what kind of work
it is. Leaves are the work: a worker only takes a ticket without open children. A ticket with children (a container)
takes its status from them: IN_PROGRESS while one of them is being worked on, REVIEW once all are built, DONE once
all passed QA.

Comments (`comments`): a thread on the ticket. The user and the agents write there. Agents work with a ticket only
through tools (app/agents/task_tools.py): read_task, read_comments, write_comment. A worker's finish report is posted
to the thread as its comment (kind "report"), its periodic status updates as plain comments, a QA failure as QA's
comment (kind "finding"); there is no separate report or findings store.

User story (`story`): every ticket belongs to the user story it serves. A sub-task belongs to its parent's story; a
ticket without one gets the story that holds its requirements, else the first story of its feature (`story_for`).
Only tickets of a feature without stories (F0, the architecture; plans made without stories) have none.

Dependencies (`depends_on`, shown as "blocked by"): only the DIRECT prerequisites (app/project/ticket_deps.py). A
dependency is met once its ticket is DONE. Links (`links`) are other typed references (relates_to, regression_of,
caused_by, duplicates).

Priority (`priority`): A, B (default) or C. READY tickets are taken by priority, bugs first within one priority.

- The Scrum Master writes a feature's tickets into the BACKLOG; a ticket is READY once all its dependencies are DONE.
  A worker never starts a ticket before that.
- A worker takes the next READY leaf (ASSIGNED), works on it on the feature's branch (IN_PROGRESS) and submits it
  (REVIEW). A run that does not finish goes back to READY until it is out of retries (FAILED).
- QA checks every submitted ticket right away (QA). While it does, no worker starts another ticket of that feature.
  PASS -> DONE (its commit stays on the feature's branch). FAIL -> QA's findings are posted as comments
  and the ticket goes back to the BACKLOG with priority A; its worker (or the next one) works on it again.
- Once the feature's tickets are done, QA verifies the feature as a whole; what fails goes back to the done tickets
  that serve it (priority A) or, when no ticket owns it (a gate, a regression of an earlier feature), becomes a bug.
- A feature whose requirements pass while a ticket is not DONE is not finished: it waits for the user, and so do the
  features that build on it (FEATURE_ON_FAIL=stop). Only when it is skipped or carried over, whatever is not DONE is
  FAILED (it stays visible on the board).

Failure budget: every failure of a ticket is recorded (`failures`: a worker run that did not finish, a QA failure, the
feature's QA sending it back) and counts against its lifetime budget (TICKET_MAX_FAILURES). Nothing resets that count:
not a QA pass, not a diagnosis. Out of budget, the ticket is FAILED and waits for the user; only the user grants a new
budget (`granted`, recorded in its history): by handing it to a worker, continuing the feature that stopped for them,
or reopening it. A FAILED ticket never goes back to the backlog by itself.

After a diagnosis no limit (retries, QA failures, budget) ends the ticket before the workers had DIAGNOSED_RUNS runs to
follow it: a supervisor's plan is never thrown away after a single try. That is at most DIAGNOSED_RUNS - 1 failures
past the budget.
"""
import re
import time
from collections.abc import Callable
from typing import Any

from ..domain import budgets, ladder, leaves
from ..domain import tickets as machine
from ..workspace import relocated
from . import ticket_deps

TYPES = ("story", "task", "chore", "bug")
STATES = ("backlog", "ready", "assigned", "in_progress", "review", "qa", "done",
          "blocked", "failed", "cancelled", "reopened")  # reopened: older projects only (migrated to backlog)
LINK_TYPES = ("relates_to", "regression_of", "caused_by", "duplicates")
PRIORITIES = ("A", "B", "C")
DEFAULT_PRIORITY = "B"
BUILT = ("review", "qa", "done")  # a worker finished it
TERMINAL = ("done", "failed", "cancelled")
WORKING = ("assigned", "in_progress")


def _now() -> float:
    return round(time.time(), 1)


def all_(p: dict) -> list[dict]:
    return p.setdefault("tickets", [])


FAMILY_NOTE = ("dropped the dependency on {deps}: its own parent or sub-task, which it could never wait for (a "
               "parent is done when its sub-tasks are)")
CIRCLE_NOTE = "dropped the dependency on {dep}: {circle} waited for each other, so none of them could ever start"


def migrate(p: dict) -> None:
    """Older projects: tree, link and priority fields, REWORK/REOPENED became BACKLOG with priority A, report and
    findings moved into the thread, every ticket on its user story, dependencies on tickets that no longer exist
    dropped, and one dependency of every circle of tickets that wait for each other (_open_circles)."""
    known = {t["id"] for t in all_(p)}
    for t in sorted(all_(p), key=lambda t: len(ancestors(p, t["id"]))):  # parents first: sub-tasks take their story
        t.setdefault("story", "")
        if not t["story"]:
            t["story"] = story_for(p, t.get("feature", ""), t.get("requirements") or [], t.get("parent", ""))
        if gone := [d for d in t.get("depends_on") or [] if d not in known]:
            t["depends_on"] = [d for d in t["depends_on"] if d in known]
            t.setdefault("history", []).append({"t": _now(), "status": t["status"], "by": "scrum-master",
                                                "note": f"dropped dependencies on missing tickets {', '.join(gone)}"})
    for t in all_(p):
        t.setdefault("parent", "")
        t.setdefault("links", [])
        t.setdefault("reopens", 0)
        t.setdefault("comments", [])
        t.setdefault("priority", DEFAULT_PRIORITY)
        if t["status"] in ("rework", "reopened"):  # QA failures go back to the backlog with priority A now
            t["status"], t["priority"] = "backlog", "A"
        _legacy_to_comments(t)
    _tidy_splits(p)
    _scope_splits(p)
    _grant_reopened(p)
    _name_repairs(p)
    _open_circles(p)  # last: whatever the repairs above left


def _name_repairs(p: dict) -> None:
    """A lane halt's repair ticket that is still open and does not say what it repairs (made before `repairs` was
    recorded, loop/lanehalt._repair_ticket) gets it from the halt it was made for: the tests the halt's tickets
    failed on, which its finish is held to (loop/finish_gate.repairs)."""
    for s in (p.get("plan") or {}).get("features") or []:
        for h in s.get("halts") or []:
            for t in for_feature(p, s["id"]):
                made_for = {x.get("ticket") for x in t.get("links") or [] if x.get("type") == "relates_to"}
                if (t.get("created_by") == "supervisor" and t["title"].startswith("Repair:") and "repairs" not in t
                        and t["status"] not in ("done", "cancelled") and h.get("keys")
                        and made_for == set(h.get("tickets") or [])):
                    t["repairs"] = list(h["keys"])


REOPENED = "reopened after it was done"


def _reopened_before(t: dict) -> bool:
    return any(g["why"].startswith(REOPENED) for g in budgets.grants(t))


def _grant_reopened(p: dict) -> None:
    """Tickets that were reopened after they were DONE before qa_fail gave them a new budget for it: the failures on
    their way to DONE still counted, so the recipe manager's TKT-21 (two failed runs, then done) had one run after
    feature QA sent it back and was FAILED "4 times on the escalation ladder". They get that grant now, where the
    counters stood when they were done; one the ladder gave up on for it goes back to the backlog."""
    for t in all_(p):
        done = [float(h["t"]) for h in t.get("history") or [] if h.get("status") == "done"]
        if not done or t["status"] in ("done", "cancelled") or _reopened_before(t):
            continue
        if any(g["t"] >= done[0] for g in budgets.grants(t)):  # the user's, later: the limits count from there
            continue
        before = [f for f in t.get("failures") or [] if float(f["t"]) < done[0]]
        if not before:
            continue
        budgets.grant(t, "scrum-master", f"{REOPENED}: its earlier failures are behind it",
                      {"failures": len(before), "runs": sum(f.get("kind") != "qa" for f in before)})
        t["granted"] = max(int(t.get("granted") or 0), len(before))
        t["diagnosed"] = max(int(t.get("diagnosed") or 0), len(before))
        last = (t["history"][-1].get("note") or "") if t["status"] == "failed" else ""
        if "on the escalation ladder" in last and ladder.on_ladder(t) and ladder.step(t) != "user":
            set_status(p, t["id"], "backlog", "scrum-master",
                       f"its failures before it was done no longer count: {ladder.step(t)} is next")


def _open_circles(p: dict) -> None:
    """Tickets that wait for each other can never start (ticket_deps.waits): a sub-task that names its parent in
    depends_on, a parent that names its sub-task, or a longer circle. One dependency of each is dropped
    (ticket_deps.cut), with a note in the ticket's history. Nothing sets such a dependency any more (add,
    set_depends, set_parent); this repairs data that has one."""
    every = all_(p)
    while found := ticket_deps.cut(every):
        owner, dep, circle = found
        t = _need(p, owner)
        t["depends_on"] = [d for d in t["depends_on"] if d != dep]
        note = (FAMILY_NOTE.format(deps=dep) if dep in ticket_deps.family(every, owner)
                else CIRCLE_NOTE.format(dep=dep, circle=" → ".join(circle)))
        t.setdefault("history", []).append({"t": _now(), "status": t["status"], "by": "scrum-master", "note": note})


def _tidy_splits(p: dict) -> None:
    """Follow-up tickets an older split made from a small model's field lines, not started yet: one called "Title"
    gets the title it described; one called "Files" (or a list of paths) is folded into the follow-up before it and
    cancelled, and whatever waited on it waits on that one (follow_ups now builds them right)."""
    by_id = {t["id"]: t for t in all_(p)}
    for t in sorted(all_(p), key=_num):
        if not t.get("split_from") or t["status"] not in ("backlog", "ready", "blocked"):
            continue
        name = t["title"].strip().lower().rstrip(":")
        what = t["description"].split("\n\n(Split off ")[0].strip()
        if name in _TITLE_FIELDS and what and not _pathlike(what):
            t["title"] = what.splitlines()[0][:100]
            t["history"].append({"t": _now(), "status": t["status"], "by": "scrum-master",
                                 "note": "titled from its description (the split named it only \"Title\")"})
            continue
        if name not in _DETAIL_FIELDS and not _pathlike(t["title"]):
            continue
        before = next((by_id[d] for d in t["depends_on"] if by_id.get(d, {}).get("split_from") == t["split_from"]),
                      None)
        if before is None or before["status"] not in ("backlog", "ready", "blocked"):
            continue
        head, sep, tail = before["description"].partition("\n\n(Split off ")
        before["description"] = f"{head}\nFiles: {what}{sep}{tail}"
        for x in all_(p):
            if t["id"] in x["depends_on"]:
                x["depends_on"] = [before["id"] if d == t["id"] else d for d in x["depends_on"]]
        src = by_id.get(t["split_from"])
        if src and t["id"] in (src.get("split") or []):
            src["split"] = [d for d in src["split"] if d != t["id"]]
        t["status"] = "cancelled"
        t["history"].append({"t": _now(), "status": "cancelled", "by": "scrum-master",
                             "note": f"not a ticket: its files belong to {before['id']} (the split's field lines)"})


def _scope_splits(p: dict) -> None:
    """Follow-up tickets an older split made that are not their feature's work (foreign_scope), or that a run on the
    leaf model split off (_leaf_split), not started yet: the recipe manager's walking skeleton got F1 to F4 again as
    follow-ups of its repository tickets. They are cancelled; whatever waited on one waits on what it waited on."""
    by_id = {t["id"]: t for t in all_(p)}
    gone: dict[str, dict] = {}
    for t in sorted(all_(p), key=_num):
        if not t.get("split_from") or t["status"] not in ("backlog", "ready", "blocked"):
            continue
        what = f"{t.get('title', '')}\n{str(t.get('description') or '').split(chr(10) * 2 + '(Split off ')[0]}"
        if why := foreign_scope(p, t, what, skip=(t["split_from"],)):
            why = f"not this ticket's work: {why}"
        elif _leaf_split(t):
            why = (f"split off by a run on the leaf model that had failed on {t['split_from']}: its to-do list, not "
                   f"a ticket. {t['split_from']} is built as a whole")
        else:
            continue
        gone[t["id"]] = t
        t["status"] = "cancelled"
        t["history"].append({"t": _now(), "status": "cancelled", "by": "scrum-master", "note": why})
        if (src := by_id.get(t["split_from"])) and t["id"] in (src.get("split") or []):
            src["split"] = [d for d in src["split"] if d != t["id"]]
            if not src["split"]:  # nothing of the split is left: it may be split again, by a run that may
                del src["split"]
                src["description"] = str(src.get("description") or "").split("\n\nSPLIT: this ticket now covers")[0]

    def through(d: str, seen: set[str]) -> list[str]:
        if d not in gone:
            return [d]
        seen.add(d)
        return [x for dep in gone[d].get("depends_on") or [] if dep not in seen for x in through(dep, seen)]
    for x in all_(p):
        if x["status"] != "cancelled" and any(d in gone for d in x.get("depends_on") or []):
            deps = [r for d in x["depends_on"] for r in through(d, set()) if r != x["id"]]
            x["depends_on"] = list(dict.fromkeys(deps))


def _leaf_split(t: dict) -> bool:
    """A follow-up a run on the leaf model split off and nobody started yet (builder.split_ticket refuses those now:
    the recipe manager's 8B leaves made eleven of them, "Re-run tests and verify", "Ensure PostgreSQL is running")."""
    return (str(t.get("created_by") or "").startswith("leaf:") and not t.get("attempts")
            and all(h.get("status") in ("backlog", "ready", "blocked") for h in t.get("history") or []))


_REQ_ID = re.compile(r"\bREQ-\d+(?:\.\d+)?\b")
# What the feature's gates check, never a ticket's own rest: TKT-13 (shopping list repository) split off "Fix structure,
# quality, lint, and ensure directories exist", which rewrote the app's modules and broke working endpoints
_GATE_WORK = re.compile(r"\blint(?:s|ing|er|ers)?\b|\b(?:ruff|flake8|pylint|mypy|eslint)\b|\bcode quality\b|"
                        r"\b(?:quality|structure) gates?\b|\bfix(?:es|ing)? (?:the )?(?:structure|quality)\b", re.I)
_FEATURE_ID = re.compile(r"\bF\d+\b")


def _other_feature(features: list[dict], own: str, text: str) -> str:
    """Which feature other than `own` the text names: by id (F2), or by its goal copied, its name with what follows
    ("Purchase Tracking: Mark items as purchased ..." was split off F0's TKT-16) or the whole goal. A mention of the
    name alone in a sentence is no copy. '' when none."""
    for fid in _FEATURE_ID.findall(text):
        if fid != own and any(f["id"] == fid for f in features):
            return f"{fid} is a feature of its own"
    low = text.lower()
    for f in features:
        goal = str(f.get("goal") or "").strip()
        name = goal.split(":", 1)[0].strip()
        copied = len(name) >= 12 and re.search(rf"(?:^|\n)\s*{re.escape(name.lower())}\s*(?::|\n|$)", low)
        if f["id"] != own and (copied or (len(goal) >= 12 and goal.lower() in low)):
            return f"\"{name}\" is {f['id']}, a feature of its own"
    return ""


def foreign_scope(p: dict, t: dict, text: str, skip: tuple[str, ...] = ()) -> str:
    """Why `text`, work split off ticket `t` (or a follow-up of it), belongs to another feature or ticket: it names a
    requirement only other features have (by id, or by its title), another feature (_other_feature), what the gates
    check (_GATE_WORK), or a file an open ticket of the feature owns (not `t`'s own, nor those of `skip`): that one
    builds it. '' when it names none of these."""
    own = t.get("feature", "")
    features = (p.get("plan") or {}).get("features") or []
    owners: dict[str, list[str]] = {}
    for f in features:
        for r in f.get("requirements") or []:
            owners.setdefault(r, []).append(f["id"])

    def other(req: str) -> str:
        built_by = owners.get(req.split(".")[0], [])
        return built_by[0] if built_by and own not in built_by else ""
    for req in _REQ_ID.findall(text):
        if by := other(req):
            return f"{req} is {by}'s"
    if why := _other_feature(features, own, text):
        return why
    if _GATE_WORK.search(text):
        return ("lint, code quality and structure are the feature's gates' to check (a gate that blocks makes a "
                "ticket of its own)")
    low = text.lower()
    for r in p.get("requirements") or []:
        title = str(r.get("title") or "").strip().lower()
        if len(title) >= 12 and title in low and (by := other(r["id"])):
            return f"\"{r.get('title')}\" is {r['id']}, {by}'s"
    for x in for_feature(p, own):
        if x["id"] in (t["id"], *skip) or x["status"] in ("done", "cancelled"):  # a done one's files may change
            continue
        for path in x.get("files") or []:
            if path and not path.endswith("/") and re.search(rf"(?<![\w/.-]){re.escape(path)}(?![\w/-])", text):
                return f"{path} is {x['id']}'s"
    return ""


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


def feature_stories(p: dict, fid: str) -> list[str]:
    """The user stories the plan puts in feature `fid` (only stories that exist)."""
    known = {s["id"] for s in p.get("stories") or []}
    feature: dict = next((x for x in (p.get("plan") or {}).get("features") or [] if x["id"] == fid), {})
    return [s for s in feature.get("stories") or [] if s in known]


def story_for(p: dict, fid: str, requirements: list[str], parent: str = "") -> str:
    """The user story a ticket belongs to when none is given: its parent's; else the story holding one of its
    requirements (a story of its feature first); else the first story of its feature; '' when the feature has no
    stories (the architecture, plans without stories)."""
    up = get(p, parent) if parent else None
    if up and up.get("story"):
        return up["story"]
    mine = feature_stories(p, fid)
    sts = sorted(p.get("stories") or [], key=lambda s: s["id"] not in mine)
    holder = next((s["id"] for r in requirements for s in sts if r in (s.get("requirements") or [])), "")
    return holder or (mine[0] if mine else "")


def for_feature(p: dict, sid: str) -> list[dict]:
    return [t for t in all_(p) if t["feature"] == sid]


UNSTARTED = ("backlog", "ready", "blocked")
PLANNER = "scrum-master"
CODE = "loopsmith"  # who made a ticket no agent planned: the skeleton, a requirement only a reviewer can judge


def supersede(p: dict, sid: str, why: str) -> list[str]:
    """Cancel the tickets the Scrum Master planned for a feature and nobody started: the feature is built from stubs.
    Returns their ids. A ticket somebody worked on stays, and so does one QA, a supervisor or code made."""
    gone = [t for t in for_feature(p, sid)
            if t["status"] in UNSTARTED and not t.get("attempts") and t.get("created_by") == PLANNER]
    for t in gone:
        _cancel(t, why)
    return [t["id"] for t in gone] + hollow(p, sid, why)


def hollow(p: dict, sid: str, why: str) -> list[str]:
    """Cancel the planner's containers of a feature whose sub-tasks are all cancelled, and return them. Such a
    container is a leaf again, so a worker would be given what the planner once split: the recipe manager's TKT-22
    stayed when its six sub-tasks were superseded, waited for a failed ticket and held its story's failing
    requirement back from everyone ("still being built")."""
    out: list[str] = []
    while True:
        gone = [t for t in for_feature(p, sid)
                if t["status"] not in TERMINAL and t.get("created_by") == PLANNER and not t.get("attempts")
                and children(p, t["id"]) and not _open_children(p, t["id"])]
        if not gone:
            return out
        for t in gone:
            _cancel(t, why)
        out += [t["id"] for t in gone]


def _cancel(t: dict, why: str) -> None:
    t["status"] = "cancelled"
    t["history"].append({"t": _now(), "status": "cancelled", "by": CODE, "note": why})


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
        moved = {tid, *(d["id"] for d in descendants(p, tid))}
        above = {parent, *(a["id"] for a in ancestors(p, parent))}
        if clash := [f"{x['id']} depends on {d}" for x in all_(p) for d in x.get("depends_on") or []
                     if (x["id"] in moved and d in above) or (x["id"] in above and d in moved)]:
            raise ValueError(f"{tid} cannot move under {parent}: {', '.join(clash)}, and a ticket never waits for its "
                             f"own parent or sub-task (a parent is done when its sub-tasks are). Remove that "
                             f"dependency first")
        if circle := ticket_deps.closes(all_(p), tid, parent=parent):
            raise ValueError(f"{tid} cannot move under {parent}: {' → '.join(circle)} would wait for each other and "
                             f"never start (a sub-task waits for what its parent waits for, a parent for its "
                             f"sub-tasks). Remove one of those dependencies first")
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
         acceptance: list[str] | None = None, kind: str | None = None, story: str | None = None) -> dict:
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
    if story is not None:
        story = story.strip().upper()
        if story not in {s["id"] for s in p.get("stories") or []}:
            raise ValueError(f"unknown user story {story!r}: every ticket belongs to a user story")
        new["story"] = story
    changed = [k for k, v in new.items() if t.get(k) != v]
    if changed:
        t.update({k: new[k] for k in changed})
        t["history"].append({"t": _now(), "status": t["status"], "by": by, "note": f"edited: {', '.join(changed)}"})
    return t


# --------------------------------------------------------------------------- comments
def comment(p: dict, tid: str, by: str, text: str, kind: str = "") -> dict:
    """Add a comment to the ticket's thread. Returns the comment.
    kind: "" (a remark), "report" (a worker's finish report), "checkpoint" (a worker's summary of its changes and
    next steps, written near its step limit or when its context was full), "finding" (what QA found) or
    "diagnosis" (the supervisor's, when the ticket kept failing for the same reason)."""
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


def latest_checkpoint(t: dict) -> str:
    """The text of the ticket's latest checkpoint comment, '' when it has none or a diagnosis or a remark of the user
    came after it: its next steps are what the supervisor found to be wrong, or what the user corrected."""
    c = next((c for c in reversed(t.get("comments") or [])
              if c.get("kind") in ("checkpoint", "diagnosis") or _is_remark(c)), None)
    return c["text"].removeprefix("Checkpoint:").strip() if c and c.get("kind") == "checkpoint" else ""


STARTS_CLEAN = ("The earlier runs on this ticket, on the smaller model, did not get it to pass, and their changes "
                "were DISCARDED: nothing of what the comments and failures before this one describe exists any more "
                "(no file they wrote, no test they named). You start from the feature branch as it is now.\n"
                "Next steps:\n1. Read the ticket and the files it names as they are now.\n"
                "2. Build the ticket from its description: its tests first, then the code, with small edits to what "
                "exists.")


def started_clean(t: dict) -> bool:
    """The ticket's newest checkpoint says its earlier work was discarded (loop/leafwork.py): what failed before is
    gone with it."""
    return latest_checkpoint(t).startswith(STARTS_CLEAN[:60])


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
    newest = {c["kind"]: c["id"] for c in thread if c.get("kind") in SUPERSEDED}
    rows = [f"[{c['id']}] {c['by']}" + (f" ({c['kind']})" if c.get("kind") else "") + f": {_thread_body(c, newest)}"
            for c in thread[-last:]]
    if len(thread) > last:
        rows.insert(0, f"({len(thread) - last} earlier comment(s) not shown)")
    return (f"COMMENTS ON {t['id']} (oldest first; a later comment outranks an earlier one, a remark of the user "
            "outranks them all):\n" + "\n".join(rows))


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


# --------------------------------------------------------------------------- lifecycle
def add(p: dict, feature: str, title: str, kind: str = "task", description: str = "",
        acceptance: list[str] | None = None, requirements: list[str] | None = None,
        depends_on: list[str] | None = None, by: str = "scrum-master", key: str = "", story: str = "",
        parent: str = "", links: list[dict] | None = None, priority: str = DEFAULT_PRIORITY,
        criteria: list[str] | None = None, files: list[str] | None = None, interface: str = "",
        done_when: list[str] | None = None) -> dict:
    """A new ticket in the BACKLOG. depends_on keeps only known tickets, only the direct ones and none the ticket
    would wait for in a circle (its own parent, or a ticket that waits for its parent). A story that is not
    given (or unknown) is repaired: the parent's, the one holding its requirements, else its feature's first.
    A leaf's spec (domain/leaves.py): the criterion ids it delivers, the non-test files it changes, the signatures it
    implements and the unit tests it writes first ("path::name"); older tickets have none of them."""
    tickets = all_(p)
    n = max((_num(t) for t in tickets), default=0) + 1
    known = {t["id"] for t in tickets}
    req_ids = {r["id"] for r in p.get("requirements") or []}
    parent = parent if parent in known else ""
    deps = [d for d in depends_on or [] if d in known  # never one it would wait for in a circle (its own parent)
            and not ticket_deps.closes(tickets, f"TKT-{n}", deps=[d], parent=parent)]
    t: dict[str, Any] = {
        "id": f"TKT-{n}", "feature": feature, "type": kind if kind in TYPES else "task", "title": title.strip()[:200],
        "description": description.strip(), "acceptance": [str(a) for a in acceptance or [] if str(a).strip()],
        "requirements": [r for r in requirements or [] if r in req_ids],
        "story": story if story in {s["id"] for s in p.get("stories") or []} else "",  # repaired below
        "depends_on": ticket_deps.direct(tickets, deps),
        "status": "backlog", "key": key, "priority": priority if priority in PRIORITIES else DEFAULT_PRIORITY,
        "parent": parent,
        "links": [{"type": x["type"], "ticket": x["ticket"]} for x in links or []
                  if x.get("type") in LINK_TYPES and x.get("ticket") in known],
        "reopens": 0, "comments": [],
        "criteria": _strs(criteria), "files": _strs(files), "interface": str(interface or "").strip(),
        "done_when": _strs(done_when),
        "created_by": by, "assignee": "", "attempts": 0, "waiting_on": "",
        "history": [{"t": _now(), "status": "backlog", "by": by, "note": "created"}]}
    if not t["story"]:
        t["story"] = story_for(p, feature, t["requirements"], t["parent"])
    tickets.append(t)
    return t


def _strs(xs: list[str] | None) -> list[str]:
    return list(dict.fromkeys(str(x).strip() for x in xs or [] if str(x).strip()))


SPLIT_MAX = 4  # follow-up tickets of one split


_TITLE_FIELDS = ("title", "name", "ticket", "summary")
_DETAIL_FIELDS = ("files", "file", "description", "what", "details", "done when", "done_when", "acceptance", "tests",
                  "test", "interface", "notes", "depends on", "criteria")
_FOLLOW_UP_FORM = ('one line per follow-up ticket, "Title: what to do, in which files" (e.g. "Vendor repository: CRUD '
                   'for vendors in src/repositories/vendor.py")')


def _pathlike(text: str) -> bool:
    """A list of paths ("src/a.py, app/"), not a title."""
    tokens = [x.strip() for x in text.split(",") if x.strip()]
    return bool(tokens) and all(" " not in x and ("/" in x or re.search(r"\.\w{1,5}$", x)) for x in tokens)


def follow_ups(rest: list[str]) -> list[tuple[str, str]]:
    """The follow-up tickets of a split as (title, what to do). Each is a line "Title: what to do"; a small model's
    field lines are put together ("Title: X", then "Files: ..." or "Description: ..." for the same ticket), and a
    bare list of paths belongs to the ticket before it. A line that cannot be a ticket's title is refused with the
    form to use, never made into a ticket called "Title" or "src/a.py"."""
    out: list[list] = []
    for raw in rest:
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", raw).strip()
        if not line:
            continue
        label, sep, value = line.partition(":")
        name, value = label.strip().lower(), value.strip()
        if sep and name in _TITLE_FIELDS:
            if not value or _pathlike(value):
                raise ValueError(f"rest: {line!r} names no title. Write {_FOLLOW_UP_FORM}")
            out.append([value, []])
        elif (sep and name in _DETAIL_FIELDS) or _pathlike(line):
            if not out:
                raise ValueError(f"rest: {line!r} belongs to no follow-up ticket. Write {_FOLLOW_UP_FORM}")
            out[-1][1].append(line if sep and name in _DETAIL_FIELDS else f"Files: {line}")
        elif sep and label.strip() and len(label) <= 100:
            out.append([label.strip(), [value] if value else []])
        else:
            out.append([line, []])
    for title, _ in out:
        if title.lower().rstrip(":") in (*_TITLE_FIELDS, *_DETAIL_FIELDS):
            raise ValueError(f"rest: {title!r} is not a title. Write {_FOLLOW_UP_FORM}")
    return [(title, "\n".join(details)) for title, details in out]


def split(p: dict, tid: str, keep: list[str], rest: list[str], by: str) -> list[dict]:
    """The worker of `tid` keeps a part of it (`keep`, its new "done when" notes) and hands the rest to follow-up
    tickets ("Title: what to do"), built in order after it. They serve the same requirements, so those are verified
    once the last of them is done (ticket_qa.completes), and whatever depended on `tid` depends on the last one."""
    t = _need(p, tid)
    keep, rest = [k.strip() for k in keep if k.strip()], [r.strip() for r in rest if r.strip()]
    if t.get("split") or t.get("split_from"):
        raise ValueError(f"{tid} was split already: finish it, or load the skill `debugging` if it keeps failing")
    if not is_leaf(p, t) or t.get("key", "").startswith(("gate:", "attack:")):
        raise ValueError(f"{tid} cannot be split: a failing gate or an exploit is fixed as a whole")
    if not keep or not rest:
        raise ValueError("say what this ticket keeps (keep) and name at least one follow-up ticket (rest)")
    parts = follow_ups(rest)
    if len(parts) > SPLIT_MAX:
        raise ValueError(f"at most {SPLIT_MAX} follow-up tickets: combine some")
    for title, what in parts:
        if why := foreign_scope(p, t, f"{title}\n{what}"):
            raise ValueError(f"the follow-up \"{title}\" is not {tid}'s work: {why}. Split off only the rest of what "
                             f"{tid} itself asks for; the other feature or ticket builds the rest")
    waiting = [x for x in all_(p) if tid in x["depends_on"]]
    made: list[dict] = []
    for title, what in parts:
        about = f"{what or title}\n\n(Split off {tid}: {t['title']})"
        new = add(p, t["feature"], title, t["type"], about, requirements=t["requirements"],
                  depends_on=[(made or [t])[-1]["id"]], by=by, story=t["story"], parent=t["parent"],
                  links=[{"type": "relates_to", "ticket": tid}], priority=t["priority"])
        new["split_from"] = tid
        made.append(new)
    for x in waiting:
        set_depends(p, x["id"], [*x["depends_on"], made[-1]["id"]], by)
    ids = ", ".join(m["id"] for m in made)
    t["split"] = [m["id"] for m in made]
    t["acceptance"] = keep
    t["description"] += f"\n\nSPLIT: this ticket now covers only its \"done when\" notes. The rest is in {ids}."
    comment(p, tid, by, "Split: this ticket keeps:\n" + "\n".join(f"- {k}" for k in keep) + f"\nThe rest: {ids}.")
    refresh(p, t["feature"])
    return made


def set_depends(p: dict, tid: str, deps: list[str], by: str = "user") -> dict:
    """Replace the ticket's dependencies. Unknown tickets and cycles are refused; indirect ones are dropped."""
    t = _need(p, tid)
    deps = [str(d).strip().upper() for d in deps if str(d).strip()]
    for d in deps:
        if get(p, d) is None:
            raise ValueError(f"unknown ticket {d}")
    if own := [d for d in deps if d in ticket_deps.family(all_(p), tid)]:
        raise ValueError(f"{tid} cannot depend on {', '.join(own)}: its own parent or sub-task (a parent is done "
                         f"when its sub-tasks are, and a sub-task waits for what its parent waits for)")
    if circle := ticket_deps.closes(all_(p), tid, deps=deps):
        raise ValueError(f"{tid} cannot depend on {', '.join(deps)}: that would make a cycle, {' → '.join(circle)} "
                         f"would wait for each other and never start (a sub-task waits for what its parent waits "
                         f"for, a parent for its sub-tasks)")
    new = ticket_deps.direct(all_(p), deps)
    if new != t["depends_on"]:
        t["depends_on"] = new
        t["history"].append({"t": _now(), "status": t["status"], "by": by,
                             "note": f"depends on {', '.join(new)}" if new else "no dependencies"})
    return t


def set_priority(p: dict, tid: str, priority: str, by: str = "user") -> dict:
    t = _need(p, tid)
    if priority not in PRIORITIES:
        raise ValueError(f"unknown priority {priority!r}")
    if t.get("priority") != priority:
        t["priority"] = priority
        t["history"].append({"t": _now(), "status": t["status"], "by": by, "note": f"priority {priority}"})
    return t


def set_branch(p: dict, tid: str, branch: str) -> dict:
    """Link the ticket to the git branch its work is done on: its feature's branch."""
    t = _need(p, tid)
    t["branch"] = branch
    return t


def set_status(p: dict, tid: str, status: str, by: str, note: str = "") -> dict:
    t = _need(p, tid)
    if status not in STATES:
        raise ValueError(f"unknown status {status!r}")
    if t["status"] == status and not note:
        return t
    if is_leaf(p, t):  # a container's status follows its children (rollup)
        machine.check(t, status)
    t["status"] = status
    if status in ("assigned", "in_progress"):
        t["assignee"] = by
    t["history"].append({"t": _now(), "status": status, "by": by, "note": note[:500]})
    return t


def rollup(p: dict, sid: str) -> None:
    """Containers follow their children: IN_PROGRESS once one of them started, REVIEW once all are built, DONE once
    all passed QA. Deepest first, so a change travels up the whole tree."""
    mine = sorted(for_feature(p, sid), key=lambda t: -depth(p, t["id"]))
    for t in mine:
        kids = _open_children(p, t["id"])
        if not kids or t["status"] in ("failed", "cancelled"):
            continue
        sts = [c["status"] for c in kids]
        if all(s == "done" for s in sts):
            if t["status"] != "done":
                set_status(p, t["id"], "done", "qa", "all sub-tasks passed QA")
        elif all(s in BUILT for s in sts):
            if t["status"] != "review":
                set_status(p, t["id"], "review", "scrum-master", "all sub-tasks built")
        elif t["status"] != "in_progress" and (any(s not in ("backlog", "ready", "blocked") for s in sts)
                                               or t["status"] in ("done", "review")):
            set_status(p, t["id"], "in_progress", "scrum-master", "sub-tasks in progress")


def refresh(p: dict, sid: str) -> None:
    """BACKLOG -> READY once every dependency is DONE; BLOCKED while one of them failed or was cancelled, or while it
    sits on a dependency cycle or waits for one (and back to BACKLOG when that changes)."""
    every = all_(p)
    cyclic = ticket_deps.on_cycle(every)
    for t in for_feature(p, sid):
        if t["status"] not in ("backlog", "ready", "blocked") or t.get("waiting_on"):  # waiting for the user's answer
            continue
        deps = {"depends_on": inherited_deps(p, t)}
        if cycle := _cycle_note(p, t, deps["depends_on"], cyclic):
            if t["status"] != "blocked":
                set_status(p, t["id"], "blocked", "scrum-master", cycle)
        elif ticket_deps.broken(every, deps):
            if t["status"] != "blocked":
                set_status(p, t["id"], "blocked", "scrum-master", "a dependency failed")
        elif waits := ticket_deps.unmet(every, deps):
            if t["status"] != "backlog":
                set_status(p, t["id"], "backlog", "scrum-master", f"waits for {', '.join(waits)}")
        elif t["status"] != "ready":
            set_status(p, t["id"], "ready", "scrum-master", "dependencies done" if t["depends_on"] else "")
    rollup(p, sid)


def _cycle_note(p: dict, t: dict, deps: list[str], cyclic: set[str]) -> str:
    """Why the ticket can never start because of a dependency cycle ('' when it is not caught in one)."""
    if not cyclic:
        return ""
    if t["id"] in cyclic:
        return "dependency cycle: " + " → ".join(ticket_deps.cycle_path(all_(p), t["id"]))
    stuck = sorted(cyclic & ({*deps} | ticket_deps.reachable(all_(p), deps)), key=lambda i: int(i.split("-")[1]))
    return f"waits for a dependency cycle ({', '.join(stuck)})" if stuck else ""


def inherited_deps(p: dict, t: dict) -> list[str]:
    """The ticket's dependencies and those of its ancestors: a sub-task waits for what its parent waits for."""
    return list(dict.fromkeys([*t.get("depends_on", []), *(d for a in ancestors(p, t["id"]) for d in a["depends_on"])]))


KEEPS_FAILING = 2  # failures since its last budget from which a ticket lets the others of its feature go first


def _rank(t: dict) -> tuple:
    """A ticket that keeps failing goes after the ones that have not: the recipe manager's F6 gave its three places
    to TKT-55, TKT-64 and TKT-72 (priority A, 14 failures between them) for an afternoon while 25 tickets that had
    never run stayed ready."""
    return (budgets.since_grant(t, "failures") >= KEEPS_FAILING,
            PRIORITIES.index(t.get("priority") or DEFAULT_PRIORITY), t["type"] != "bug", _num(t))


def ready(p: dict, sid: str) -> list[dict]:
    """READY leaves of a feature: priority A first (what QA sent back), then bugs, then in creation order; the ones
    that keep failing (KEEPS_FAILING) after all of those, in the same order."""
    refresh(p, sid)
    out = [t for t in for_feature(p, sid) if t["status"] == "ready" and is_leaf(p, t)]
    return sorted(out, key=_rank)


def awaiting_qa(p: dict, sid: str) -> list[dict]:
    """Leaves of the feature a worker finished that QA has not decided on yet."""
    return [t for t in for_feature(p, sid) if t["status"] in ("review", "qa") and is_leaf(p, t)]


def waiting(p: dict, sid: str) -> list[dict]:
    """Leaves that cannot be started: their dependencies are not DONE (or never will be)."""
    refresh(p, sid)
    return [t for t in for_feature(p, sid) if t["status"] in ("backlog", "blocked") and is_leaf(p, t)]


def requeue_orphans(p: dict, sid: str) -> list[str]:
    """Tickets a stopped run left ASSIGNED or IN_PROGRESS have no worker any more: back to the BACKLOG (built
    again; the feature's branch keeps the work). Tickets left in REVIEW or QA have no QA verdict, but their worker
    had finished: they go back marked `qa_due`, and when they are taken QA follows without another worker run
    (qa_resume). The recipe manager's vendor bug waited for QA at two restarts and was built again each time, a run
    of the builder model for work that was done. Containers are left to rollup."""
    out = []
    for t in for_feature(p, sid):
        if t["status"] in ("assigned", "in_progress", "review", "qa", "reopened") and is_leaf(p, t):
            if t["status"] in ("review", "qa"):
                t["qa_due"] = True
                set_status(p, t["id"], "backlog", "scrum-master", QA_DUE)
            else:
                set_status(p, t["id"], "backlog", "scrum-master", "run stopped; taken again")
            out.append(t["id"])
    refresh(p, sid)
    return out


QA_DUE = "stopped before QA's verdict: its worker had finished, QA follows"


def qa_resume(p: dict, tid: str) -> dict | None:
    """The ticket's worker had finished when a stop came before QA's verdict (requeue_orphans): REVIEW again, for
    QA, and the mark is gone. None when the ticket is not marked."""
    t = _need(p, tid)
    if not t.pop("qa_due", None):
        return None
    return set_status(p, tid, "review", "scrum-master", "its worker had finished when the run was stopped")


def qa_not_due(p: dict, tid: str) -> None:
    """The work QA was due for is gone (the leaf's clone started over): a worker builds it again."""
    _need(p, tid).pop("qa_due", None)


def take(p: dict, sid: str, worker: str, first: Callable[[dict], bool] | None = None) -> dict | None:
    """Assign the next READY leaf to `worker`. None while a ticket of the feature waits for its QA verdict (the
    feature is locked until QA decided) and when nothing is ready: a ticket whose dependencies are not DONE is
    never started. `first`: the ready tickets it holds true for go before the others (in their order)."""
    if awaiting_qa(p, sid):
        return None
    r = ready(p, sid)
    if first is not None:
        r = sorted(r, key=lambda t: not first(t))
    return set_status(p, r[0]["id"], "assigned", worker) if r else None


def take_many(p: dict, sid: str, running: list[dict], n: int, worker: str | Callable[[dict], str],
              first: Callable[[dict], bool] | None = None) -> list[dict]:
    """Assign up to `n` READY leaves of the feature that may run beside the running ones and each other
    (domain/leaves.may_run_beside: disjoint files, a leaf with a shared file or an old-style ticket alone), in the
    order of `take`. `running` are the leaves being built now; the feature's leaves that are ASSIGNED, IN_PROGRESS or
    wait for QA count as running too (their work is not on the feature branch yet). The lock is per leaf: a spec'd
    leaf waiting for QA blocks only what shares its files, an old-style ticket waiting for QA the whole feature, as
    in `take`. A ticket that must run alone and cannot start yet stops the taking: the running ones drain and it
    goes next. `worker`: the worker's name, or a function giving it for a ticket. The caller passes
    n = LEAF_PARALLEL minus the leaves running."""
    if n <= 0:
        return []
    qa = awaiting_qa(p, sid)
    if any(not leaves.is_spec(t) for t in qa):
        return []
    busy = {t["id"]: t for t in running}
    busy.update({t["id"]: t for t in for_feature(p, sid)
                 if t["status"] in (*WORKING, "review", "qa") and is_leaf(p, t)})
    r = ready(p, sid)
    if first is not None:
        r = sorted(r, key=lambda t: not first(t))
    out: list[dict] = []
    for t in r:
        if len(out) >= n:
            break
        if t["id"] in busy:
            continue
        if not leaves.may_run_beside(t, list(busy.values())):
            if leaves.alone(t):  # it waits until nothing runs: nothing after it starts meanwhile, so it gets its turn
                break
            continue
        name = worker(t) if callable(worker) else worker
        out.append(set_status(p, t["id"], "assigned", name))
        busy[t["id"]] = t
    return out


def _new_budget(t: dict, by: str, why: str) -> None:
    """Its retries, QA failures and diagnoses start again; the failures so far stay recorded, and so does the grant
    (domain/budgets.py)."""
    budgets.grant(t, by, why)
    t["attempts"], t["qa_fails"], t["judge_fails"] = 0, 0, 0
    t["granted"] = t["diagnosed"] = len(t.get("failures") or [])
    t["diagnoses"] = []


def revive_one(p: dict, tid: str, by: str, why: str) -> dict:
    """A FAILED ticket whose failure had a cause outside it (a halted lane's shared failure, loop/lanehalt.py) gets a
    new failure budget and goes back to the BACKLOG: once the cause is repaired it is worth building again. Other
    tickets are left as they are."""
    t = _need(p, tid)
    if t["status"] == "failed":
        _new_budget(t, by, why)
        set_status(p, tid, "backlog", by, why)
        refresh(p, t["feature"])
    return t


def hand_over(p: dict, tid: str, worker: str) -> dict:
    """The user gives a ticket to a worker now. Only leaves (a ticket with open sub-tasks is built through them),
    only once its dependencies are DONE, and not while another ticket of its feature waits for QA. A question the
    ticket waited on no longer holds it back; a FAILED ticket gets a new failure budget (its retries, QA failures and
    diagnoses start again; the failures so far stay recorded)."""
    t = _need(p, tid)
    if not is_leaf(p, t):
        raise ValueError(f"{tid} has sub-tasks: give those to the worker")
    if cycle := _cycle_note(p, t, inherited_deps(p, t), ticket_deps.on_cycle(all_(p))):
        raise ValueError(f"{tid} can never start: {cycle}. Change its dependencies first")
    if waits := ticket_deps.unmet(all_(p), {"depends_on": inherited_deps(p, t)}):
        raise ValueError(f"{tid} depends on {', '.join(waits)}, which {'is' if len(waits) == 1 else 'are'} not done")
    if busy := [x["id"] for x in awaiting_qa(p, t["feature"]) if x["id"] != tid]:
        raise ValueError(f"{', '.join(busy)} of the same feature waits for QA: try again once QA decided")
    t["waiting_on"] = ""
    if t["status"] == "failed":
        _new_budget(t, "user", "given to the worker by the user")
        return set_status(p, tid, "assigned", worker, "given to the worker by the user: a new failure budget")
    return set_status(p, tid, "assigned", worker, "given to the worker by the user")


def reopen_failed(p: dict, sid: str, why: str) -> list[str]:
    """The user goes on with a feature: its FAILED leaves go back to the BACKLOG with priority A and a new failure
    budget. Returns them."""
    out = needing_rework(p, sid)
    for tid in out:
        t = _need(p, tid)
        _new_budget(t, "user", why)
        t["priority"] = "A"
        set_status(p, tid, "backlog", "user", f"{why}: a new failure budget")
    refresh(p, sid)
    return out


def revive(p: dict, key: str, why: str) -> list[str]:
    """What failed on `key` was not the tickets' fault and is corrected now: those FAILED on it go back to READY with a
    new failure budget. Returns them."""
    out = []
    for t in all_(p):
        last = (t.get("failures") or [{}])[-1]
        if t["status"] == "failed" and key in {t.get("key"), *last.get("keys", [])}:
            _new_budget(t, "scrum-master", why)
            set_status(p, t["id"], "ready", "scrum-master", f"{why}: a new failure budget")
            out.append(t["id"])
    return out


def submit(p: dict, tid: str, worker: str, report: dict | None = None) -> dict:
    """The worker is done with the ticket: it goes to QA (REVIEW until QA picks it up)."""
    t = set_status(p, tid, "review", worker, (report or {}).get("summary", "")[:300])
    attach_report(p, tid, worker, report)
    return t


def retry(p: dict, tid: str, worker: str, reason: str, max_retries: int, max_failures: int = 0,
          supervise: bool = False, kind: str = "run") -> dict:
    """A worker run that did not finish: back to READY, or FAILED when out of retries or out of its failure budget.
    `reason` (what refused its finish, or why it stopped) is recorded as the failure, of `kind` ("run", or
    "contradiction" when the ticket and a check cannot both hold). supervise: a ticket that is stuck gets a diagnosis
    before its retries end (_needs_diagnosis); the budget is final. Neither ends a ticket whose workers still follow a
    diagnosis (following_diagnosis)."""
    t = _need(p, tid)
    budgets.spend(t, "runs")
    record_failure(t, kind, reason)
    reason = reason.strip().splitlines()[0][:200] if reason.strip() else "no result"
    if out_of_budget(t, max_failures):
        return give_up(p, tid, "scrum-master", f"{reason}; failed {failures_counted(t)} times in all")
    t["attempts"] += 1
    if t["attempts"] > max_retries and following_diagnosis(t):
        return set_status(p, tid, "ready", "scrum-master", f"next run on the supervisor's diagnosis: {reason}")
    if t["attempts"] > max_retries:
        if supervise and _needs_diagnosis(t):
            return set_status(p, tid, "ready", "scrum-master", f"out of retries, diagnosis first: {reason}")
        return set_status(p, tid, "failed", "scrum-master", f"gave up after {t['attempts']} attempts: {reason}")
    return set_status(p, tid, "ready", "scrum-master", f"retry {t['attempts']}/{max_retries}: {reason}")


# --------------------------------------------------------------------------- failures
# What a failure is about, so "the same reason again" can be told apart from progress: failing tests, failing
# acceptance checks, missing modules, the gates, a step limit.
_FAIL_KEYS = (
    (re.compile(r"^(?:FAILED|ERROR)\s+(\S+)", re.M), "{}"),  # pytest's summary lines
    (re.compile(r"\b(REQ-\d+)\b[^\n]*\bFAIL"), "{}"),  # an acceptance check / requirement
    (re.compile(r"No module named '([\w.]+)'"), "missing:{}"),
    (re.compile(r"Cannot find (?:module|package) '([^']+)'"), "missing:{}"),
    (re.compile(r"(?<![\w:])missing:([\w.]+)"), "missing:{}"),  # a summary that names its keys (no progress)
    (re.compile(r"the playbooks \([\w+]+\) failed|(?<![\w:])env:playbooks"), "env:playbooks"),  # the sandbox's setup
    (re.compile(r"own unit tests FAIL|\btests: FAIL\b"), "gate:tests"),
    (re.compile(r"\bdependencies: FAIL\b"), "gate:dependencies"),  # not installed, or installed by hand only
    (re.compile(r"FAILS verification in the run phase|\brun: FAIL\b"), "gate:run"),
    (re.compile(r"\bExploit (X-\d+) still works"), "attack:{}"),
    (re.compile(r"step limit \(\d+\) reached"), "step limit"),
)


def failure_keys(text: str) -> list[str]:
    """What a failure text is about (see _FAIL_KEYS), sorted."""
    keys = set()
    for rx, fmt in _FAIL_KEYS:
        for m in rx.finditer(text or ""):
            keys.add(fmt.format(*m.groups()) if m.groups() else fmt)
    return sorted(keys)


def failures_counted(t: dict) -> int:
    """Failures that count against the ticket's budget: all of them since the user last granted it one."""
    return len(t.get("failures") or []) - int(t.get("granted") or 0)


def out_of_budget(t: dict, max_failures: int) -> bool:
    """The ticket used up its failure budget (`max_failures` 0 = no limit) and no worker follows a diagnosis."""
    return max_failures > 0 and failures_counted(t) >= max_failures and not following_diagnosis(t)


DIAGNOSED_RUNS = 3  # worker runs a diagnosis is good for, whatever limit the ticket reaches meanwhile


def following_diagnosis(t: dict) -> bool:
    """The ticket was diagnosed (since its budget was last granted) and failed fewer than DIAGNOSED_RUNS times since."""
    at = int(t.get("diagnosed") or 0)
    return at > int(t.get("granted") or 0) and len(t.get("failures") or []) - at < DIAGNOSED_RUNS


def give_up(p: dict, tid: str, by: str, why: str) -> dict:
    """FAILED for good: the ticket waits for the user (hand_over grants it a new budget)."""
    t = set_status(p, tid, "failed", by, f"gave up: {why}. Waits for you: give it to a worker to try again")
    refresh(p, t["feature"])
    return t


def record_failure(t: dict, kind: str, text: str) -> dict:
    """Note a failure of the ticket: QA's ("qa"), a worker run that did not finish ("run"), or one that ended on a
    contradiction between the ticket and a check ("contradiction", domain/ladder.py sends it to the user)."""
    budgets.spend(t, "failures")
    f = {"t": _now(), "kind": kind, "keys": failure_keys(text), "summary": (text or "").strip()[:300]}
    t.setdefault("failures", []).append(f)
    return f


def stuck(t: dict, after: int) -> list[str]:
    """What the ticket's last `after` failures since its last diagnosis have in common: it keeps failing for the
    same reason. [] when it does not (or `after` is 0). A ticket that would be FAILED before it gets that far is
    diagnosed on fewer (_needs_diagnosis)."""
    recent = (t.get("failures") or [])[t.get("diagnosed", 0):]
    if after > 0 and t.get("last_chance"):
        after = min(after, LAST_CHANCE_FAILURES)
    if after <= 0 or len(recent) < after:
        return []
    common = set(recent[-after]["keys"])
    for f in recent[-after + 1:]:
        common &= set(f["keys"])
    return sorted(common)


LAST_CHANCE_FAILURES = 2  # the fewest failures that can show a pattern


def _needs_diagnosis(t: dict) -> bool:
    """Whether a ticket that is out of retries (or QA failures) goes to the supervisor instead of FAILED: its last
    failures share a reason and nobody looked into it yet. The retry limits are lower than the supervisor's
    threshold, so it would never get one otherwise. After the diagnosis it has DIAGNOSED_RUNS runs."""
    if not stuck(t, LAST_CHANCE_FAILURES):
        return False
    t["last_chance"] = True
    return True


def diagnosed(p: dict, tid: str, by: str, text: str, keys: list[str] | None = None) -> dict:
    """The supervisor's diagnosis of a stuck ticket on `keys`: posted to its thread; the count of same-reason
    failures starts again (the failure budget does not)."""
    t = _need(p, tid)
    t["diagnosed"] = len(t.get("failures") or [])
    t["diagnoses"] = sorted({*(t.get("diagnoses") or []), *(keys or [])})
    t.pop("last_chance", None)
    return comment(p, tid, by, text, kind="diagnosis")


def diagnosed_before(t: dict, keys: list[str]) -> list[str]:
    """Which of `keys` the supervisor already diagnosed on this ticket: stuck on them again means its plan did not
    work, and another diagnosis would not either. A gate only counts when nothing more precise is known: other tests
    failing in the same gate are progress."""
    precise = {k for k in keys if not k.startswith("gate:")}
    return sorted((precise or set(keys)) & set(t.get("diagnoses") or []))


def latest_diagnosis(t: dict) -> str:
    """The supervisor's latest diagnosis, '' when the user remarked on the ticket after it (latest_remark)."""
    c = next((c for c in reversed(t.get("comments") or []) if c.get("kind") == "diagnosis" or _is_remark(c)), None)
    return c["text"] if c and c.get("kind") == "diagnosis" else ""


def _is_remark(c: dict) -> bool:
    return c.get("by") == "user" and not c.get("kind")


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


# --------------------------------------------------------------------------- QA
def qa_start(p: dict, tid: str) -> dict:
    return set_status(p, tid, "qa", "qa", "QA checks the ticket")


def qa_pass(p: dict, tid: str, label: str) -> dict:
    """QA passed: the ticket is DONE (its branch is merged into the feature); containers follow."""
    t = set_status(p, tid, "done", "qa", f"PASS ({label})")
    t["qa_fails"] = 0
    rollup(p, t["feature"])
    return t


MERGE_SHOWN = 4000  # of what failed on the feature branch: the failing check and what the app logged with it


def merge_back(p: dict, tid: str, why: str) -> dict:
    """A leaf passed in its own clone but did not merge onto its feature branch (a conflict, or red there beside
    the leaves merged meanwhile): back to the BACKLOG with priority A, the output in its thread. It costs no attempt
    and no failure: the next run continues in its clone with the feature branch merged in."""
    comment(p, tid, "scrum-master", f"Merging onto the feature branch failed, built again on its new head:\n"
                                    f"{why.strip()[-MERGE_SHOWN:]}", kind="finding")
    t = set_status(p, tid, "backlog", "scrum-master", "did not merge onto the feature branch: built again")
    t["priority"] = "A"
    refresh(p, t["feature"])
    return t


def judge_sent_back(p: dict, tid: str) -> int:
    """The QA agent found the ticket not done although its checks pass; returns how often since the ticket was last
    given to a worker (ticket_qa: it is asked TICKET_JUDGE_ROUNDS times, then the checks decide)."""
    t = _need(p, tid)
    t["judge_fails"] = int(t.get("judge_fails") or 0) + 1
    return int(t["judge_fails"])


def qa_fail(p: dict, tid: str, findings: list[str], label: str, max_fails: int = 0, by: str = "qa",
            max_failures: int = 0, supervise: bool = False) -> dict:
    """QA failed: one comment per finding on the ticket, then back to the BACKLOG with priority A, so a worker takes
    it before anything else. After `max_fails` failures in a row, or once its failure budget (`max_failures`) is
    used up, the ticket is FAILED instead (0 = no limit). A ticket that was DONE is reopened with a new budget, the
    first time. supervise: a stuck one gets a diagnosis before `max_fails`
    ends it; the budget is final. Neither ends a ticket whose workers still follow a diagnosis."""
    t = _need(p, tid)
    if t["status"] == "done" and not _reopened_before(t):
        # The failures on its way to DONE are behind it: without this a ticket that needed three runs to get there
        # has one run to answer a finding of feature QA. Once: a ticket sent back again and again still runs out.
        _new_budget(t, by, f"{REOPENED} ({label})")
    record_failure(t, "qa", "\n".join(findings or []))
    for f in findings or ["QA failed without details"]:
        comment(p, tid, by, f"QA ({label}): FAIL.\n{f.strip()}", kind="finding")
    t["reopens"] += 1
    t["qa_fails"] = t.get("qa_fails", 0) + 1
    t["priority"] = "A"
    t["attempts"] = 0
    if out_of_budget(t, max_failures):
        set_status(p, tid, "failed", by, f"FAIL ({label}): failed {failures_counted(t)} times in all. Waits for "
                                         f"you: give it to a worker to try again")
    elif (max_fails and t["qa_fails"] > max_fails and not following_diagnosis(t)
          and not (supervise and _needs_diagnosis(t))):
        set_status(p, tid, "failed", by, f"FAIL ({label}): failed QA {t['qa_fails']} times in a row")
    else:
        set_status(p, tid, "backlog", by, f"FAIL ({label}): back to the backlog with priority A")
    refresh(p, t["feature"])
    return t


def owners(p: dict, sid: str, key: str) -> list[dict]:
    """The leaves of the feature that serve requirement `key`, or serve it through an ancestor (the work on it is in
    the leaves). Failed and cancelled tickets own nothing."""
    serving = {t["id"] for t in for_feature(p, sid) if key in t["requirements"]}
    return [t for t in for_feature(p, sid) if is_leaf(p, t) and t["status"] not in ("failed", "cancelled")
            and (t["id"] in serving or any(a["id"] in serving for a in ancestors(p, t["id"])))]


def file_bug(p: dict, sid: str, key: str, title: str, description: str, requirements: list[str],
             label: str, max_fails: int = 0, max_failures: int = 0, supervise: bool = False) -> dict:
    """A failure no open ticket of the feature owns (a gate, a regression of an earlier feature): one bug per
    failure key per feature, priority A, sent back again while it keeps failing, within the same limits as any
    ticket. A FAILED bug stays FAILED (the finding is added to its thread). A regression links the latest earlier
    ticket that served it."""
    t = next((t for t in for_feature(p, sid) if t["type"] == "bug" and t["key"] == key), None)
    if t is None:
        earlier = [x for x in all_(p) if x["feature"] != sid and key in x["requirements"]]
        links = [{"type": "regression_of", "ticket": max(earlier, key=_num)["id"]}] if earlier else []
        t = add(p, sid, title, "bug", description, requirements=requirements, by="qa", key=key, links=links,
                priority="A")
        comment(p, t["id"], "qa", f"QA ({label}): FAIL.\n{description.strip()}", kind="finding")
        refresh(p, sid)
        return t
    t["description"] = description.strip()
    if t["status"] == "failed":
        comment(p, t["id"], "qa", f"QA ({label}): still FAILS.\n{description.strip()}", kind="finding")
    elif t["status"] in ("done", "review", "qa"):
        return qa_fail(p, t["id"], [description], label, max_fails, max_failures=max_failures,
                       supervise=supervise)
    return t


def feature_findings(p: dict, sid: str, failures: dict[str, str], requirements: dict[str, list[str]],
                     label: str, max_fails: int = 0, max_failures: int = 0, supervise: bool = False,
                     concerned: dict[str, list[str]] | None = None,
                     titles: dict[str, str] | None = None,
                     own: Callable[[str, dict], str | None] | None = None) -> list[str]:
    """Feature verification failed: each failing requirement goes back to its done leaves (their worker built it;
    one comment each, priority A), only to those in `concerned` (requirement -> tickets the reviewer named) when it
    names any of them; a failure no ticket owns (a gate, an exploit, an earlier feature's story) becomes a bug (named by
    `titles`, when it is in there).
    own(requirement, ticket): the finding about the ticket's own criteria of it; "" when none of its criteria fail,
    None when the check does not say which criteria fail (or the ticket has none). Where it names an owner, the
    requirement goes back to the tickets whose criteria fail, each with its own finding, and the others stay done:
    the recipe manager's REQ-2 went back to eight tickets with one text, which made its eleven failing tests a failure
    "shared" by all of them and halted the lane.
    Returns the tickets sent back (not those that are FAILED now: they wait for the user)."""
    out: list[str] = []
    for key in sorted(failures):
        text = failures[key]
        mine = [t for t in owners(p, sid, key) if t["type"] != "bug"] if not key.startswith("gate:") else []
        if any(t["status"] not in ("done",) for t in mine):
            continue  # still being built: QA judges it again when it is done
        if mine:
            named = [t for t in mine if t["id"] in (concerned or {}).get(key, [])]
            theirs = {t["id"]: own(key, t) for t in named or mine} if own is not None else {}
            held = any(theirs.values())  # someone's own criteria fail: the tickets whose criteria pass stay done
            for t in named or mine:
                if held and theirs[t["id"]] == "":
                    continue
                if qa_fail(p, t["id"], [(theirs.get(t["id"]) if held else "") or text], label, max_fails,
                           max_failures=max_failures, supervise=supervise)["status"] != "failed":
                    out.append(t["id"])
            continue
        what = key.replace("gate:", "the ") + (" gate" if key.startswith("gate:") else "")
        bug = file_bug(p, sid, key, (titles or {}).get(key) or f"{what} fails QA", text, requirements.get(key) or [],
                       label, max_fails, max_failures, supervise)
        if bug["status"] != "failed":
            out.append(bug["id"])
    return list(dict.fromkeys(out))


def needing_rework(p: dict, sid: str) -> list[str]:
    """The feature's leaves that FAILED: work it did not finish, even when its requirements pass."""
    return [t["id"] for t in for_feature(p, sid) if t["status"] == "failed" and is_leaf(p, t)]


def settle_verified(p: dict, sid: str, passed: set[str], label: str) -> list[str]:
    """The feature's verification passed: a FAILED leaf whose requirements (or, without any, its failure key) all
    pass in it is DONE now. Its workers ran out of attempts, but the code does what the ticket was for, and the
    requirement's QA is the measure, not the ticket's own. So is an open bug QA filed for a failure key that passes now
    (a requirement or a gate): what it reported is gone. A failed ticket tied to nothing that was verified still
    waits for the user. Returns the tickets closed."""
    out = []
    for t in for_feature(p, sid):
        if not is_leaf(p, t) or t["status"] in ("done", "cancelled", *WORKING):
            continue
        bug = t["type"] == "bug" and t.get("key") in passed
        if t["status"] != "failed" and not bug:
            continue
        covers = [t["key"]] if bug else list(t["requirements"]) or ([t["key"]] if t.get("key") else [])
        if not covers or not set(covers) <= passed:
            continue
        what = ", ".join(covers)
        why = "its own attempts ran out" if t["status"] == "failed" else "it was still open"
        comment(p, t["id"], "qa", f"QA ({label}): {what} pass{'es' if len(covers) == 1 else ''} the feature's "
                                  f"verification, so this ticket is done although {why}.")
        set_status(p, t["id"], "done", "qa", f"PASS ({label}): {what} verified")
        t["qa_fails"] = 0
        out.append(t["id"])
    if out:
        rollup(p, sid)
        refresh(p, sid)
    return out


def unfinished(p: dict, sid: str) -> list[str]:
    """The feature's leaves that are neither DONE nor cancelled: FAILED, blocked by one that is, or waiting for the
    user. While there are any, the feature is not finished."""
    return [t["id"] for t in for_feature(p, sid) if t["status"] not in ("done", "cancelled") and is_leaf(p, t)]


def close_feature(p: dict, sid: str) -> list[str]:
    """Feature end: whatever is not DONE (or cancelled) is FAILED."""
    out = []
    for t in for_feature(p, sid):
        if t["status"] not in TERMINAL:
            set_status(p, t["id"], "failed", "scrum-master", f"feature ended in {t['status']}")
            out.append(t["id"])
    return out


# --------------------------------------------------------------------------- text for agents
def brief(t: dict, p: dict | None = None) -> str:
    """The ticket as read_task shows it: where it sits in the tree (with p) and its sub-tasks. The comment thread
    (reports, QA findings, remarks) is not included: agents read it with read_comments."""
    reopened = f", failed QA {t['reopens']}x" if t.get("reopens") else ""
    lines = [f"TICKET {t['id']} ({t['type']}, priority {t.get('priority') or DEFAULT_PRIORITY}{reopened}): "
             f"{t['title']}"]
    if p is not None:
        up = ancestors(p, t["id"])
        if up:
            lines.append("Part of: " + " > ".join(f"{a['id']} {a['title']}" for a in reversed(up)))
    if t["description"]:
        lines += ["", t["description"]]
    if t["acceptance"]:
        lines += ["", "Done when:", *[f"- {a}" for a in t["acceptance"]]]
    serves = []
    if t.get("story"):
        st = next((s for s in (p or {}).get("stories") or [] if s["id"] == t["story"]), None)
        serves.append(f"User story: {t['story']}" + (f" {st['title']}" if st else ""))
    if t["requirements"]:
        serves.append(f"Requirements: {', '.join(t['requirements'])}")
    if serves:
        lines += ["", *serves]
    lines += _others_lines(t, p)
    lines += _spec_lines(t)
    if t.get("depends_on"):
        status = {x["id"]: x["status"] for x in all_(p)} if p is not None else {}
        lines += ["", "Depends on: " + ", ".join(f"{d} [{status.get(d, '?')}]" for d in t["depends_on"])]
    if p is not None and (kids := children(p, t["id"])):
        lines += ["", "Sub-tasks:", *[f"- {c['id']} [{c['status']}] {c['title']}" for c in kids]]
    n = len(t.get("comments") or [])
    lines += ["", f"Comments: {n} — read them with read_comments." if n else "Comments: none yet."]
    return "\n".join(lines)


OTHERS_SHOWN = 12


def _others_lines(t: dict, p: dict | None) -> list[str]:
    """The other tickets that serve the ticket's requirements, so worker, QA and supervisor see where the ticket ends.
    The recipe manager's search ticket served REQ-1 like the import tickets of a later feature: QA failed it five
    times for the missing imports, the supervisor planned them into it, and the worker built them there."""
    if p is None or not t["requirements"]:
        return []
    family = {t["id"], *(x["id"] for x in ancestors(p, t["id"])), *(x["id"] for x in descendants(p, t["id"]))}
    mine = set(t["requirements"])
    rows = [x for x in all_(p) if x["id"] not in family and mine & set(x["requirements"]) and is_leaf(p, x)
            and x["status"] not in ("cancelled", "failed")]
    if not rows:
        return []
    shown = [f"- {x['id']} [{x['status']}{', ' + x['feature'] if x.get('feature') != t.get('feature') else ''}] "
             f"{x['title']}" for x in rows[:OTHERS_SHOWN]]
    more = [f"- and {len(rows) - OTHERS_SHOWN} more"] if len(rows) > OTHERS_SHOWN else []
    return ["", f"Other tickets build the rest of {', '.join(sorted(mine))}. Their work is NOT this ticket's: do not "
                "build it here, and its absence is no reason to fail this ticket (a finding or plan in the comments "
                "that asks for it no longer applies):", *shown, *more]


RELOCATED = "relocated"  # {"app": "src/app"}: directories this ticket's text named and where they really are


def relocate(p: dict, sid: str, where: dict[str, str]) -> list[str]:
    """Point the open tickets of feature `sid` to where the plan's directories are in the repository (`where`, from
    workspace/relocated.moved): their files, and the paths in their title, description, interface and done_when
    tests. The ids of the tickets it changed."""
    changed = []
    for t in for_feature(p, sid) if where else []:
        if t["status"] not in machine.OPEN:
            continue
        before = [t.get(k) for k in ("files", "title", "description", "interface", "done_when")]
        if t.get("files"):
            t["files"] = [relocated.path(str(x), where) for x in t["files"]]
        for k in ("title", "description", "interface"):
            if isinstance(t.get(k), str):
                t[k] = relocated.text(t[k], where)
        if t.get("done_when"):
            t["done_when"] = [relocated.text(str(x), where) for x in t["done_when"]]
        if before != [t.get(k) for k in ("files", "title", "description", "interface", "done_when")]:
            t[RELOCATED] = {**(t.get(RELOCATED) or {}), **where}
            changed.append(t["id"])
    return changed


def relocated_note(t: dict) -> str:
    """What a worker is told about directories the plan placed elsewhere, "" when there are none."""
    where = t.get(RELOCATED) or {}
    if not where:
        return ""
    rows = "; ".join(f"the plan's `{top}/` is `{home}/`" for top, home in where.items())
    tops = ", ".join(f"`{top}/`" for top in where)
    homes = ", ".join(f"`{home}/`" for home in where.values())
    return (f"WHERE THE CODE IS: in this repository {rows}. The ticket's paths say so already; where a comment or "
            f"the plan still names {tops}, read and write the same path below {homes}. "
            f"Never create a top-level {tops}: the app that runs would not see it. Look at what is there first "
            f"(list_files) and extend it.")


def _spec_lines(t: dict) -> list[str]:
    """A leaf's spec, the parts it has."""
    out = []
    if t.get("criteria"):
        out.append(f"Criteria: {', '.join(t['criteria'])}")
    if t.get("files"):
        out.append(f"Files: {', '.join(t['files'])}")
    if t.get("interface"):
        out += ["Interface:", t["interface"]]
    if t.get("done_when"):
        out += ["Done when tests (write them first):", *[f"- {d}" for d in t["done_when"]]]
    return ["", *out] if out else []


def pointer(t: dict) -> str:
    """What an agent's task says about its ticket: only which one, and how to read it."""
    return (f"TICKET {t['id']} ({t['type']}): {t['title']}\n"
            f"Start by reading the ticket with read_task and its comment thread with read_comments: they hold what "
            f"to build, the latest QA finding and remarks from the user and teammates. Answer remarks addressed to "
            f"you and leave notes for whoever comes next with write_comment.")


def listing(p: dict, sid: str | None = None) -> str:
    """One line per ticket, sub-tasks indented under their parent."""
    rows = [t for t in all_(p) if sid is None or t["feature"] == sid]
    ids = {t["id"] for t in rows}

    def line(t: dict, level: int) -> list[str]:
        prio = f" prio {t['priority']}" if t.get("priority", DEFAULT_PRIORITY) != DEFAULT_PRIORITY else ""
        out = ["  " * level + f"{t['id']} [{t['status']}{prio}] {t['type']}: {t['title']}"
               + (f" [{t['story']}]" if t.get("story") else "")
               + (f" ({', '.join(t['requirements'])})" if t["requirements"] else "")
               + (f" after {', '.join(t['depends_on'])}" if t["depends_on"] else "")]
        for c in children(p, t["id"]):
            if c["id"] in ids and level < 50:
                out += line(c, level + 1)
        return out

    tops = [t for t in rows if t.get("parent", "") not in ids]
    return "\n".join(x for t in tops for x in line(t, 0)) or "(none)"
