"""The tickets of a project (pure functions over the project dict, no LLM, no I/O): the work no stub stands for. Code
makes them (the skeleton, a requirement stubs cannot stand for, a bug for what a gate found) or the user.

  READY -> IN_PROGRESS -> REVIEW -> QA -> DONE
  BLOCKED (waits for the user's answer) · FAILED (out of attempts, waits for the user) · CANCELLED

- Workers take READY tickets one at a time by priority (A, B, C), bugs first. A run ends in REVIEW, or back in READY
  until the ticket is out of retries. QA checks at once: DONE, or READY again with priority A and the findings as
  comments (the same ticket, never a new one).
- What the story's gates find goes back to the done tickets that answer for it, or becomes a bug.
- Every failure is recorded and counted for the ticket's whole life. Out of its budget the ticket is FAILED; only the
  user, or a cause that was corrected, grants a new one.

What is said on a ticket is in ticket_thread.py, why it fails in ticket_failures.py, its states in domain/tickets.py.
"""
from typing import Any

from ..domain import budgets
from ..domain import tickets as machine
from ..domain.tickets import all_, need, now, number
from . import ticket_failures as failures
from . import ticket_thread as thread

TYPES = ("story", "task", "bug")
PRIORITIES = ("A", "B", "C")
DEFAULT_PRIORITY = thread.DEFAULT_PRIORITY
CODE = "loopsmith"  # who made or changed a ticket when neither an agent nor the user did
REOPENED = "reopened after it was done"
KEEPS_FAILING = 2  # failures since its last budget from which a ticket lets the others of its story go first
QA_DUE = "stopped before QA's verdict: its worker had finished, QA follows"
get = machine.get


def for_feature(p: dict, sid: str) -> list[dict]:
    return [t for t in all_(p) if t["feature"] == sid]


# ---- making and editing one

def add(p: dict, feature: str, title: str, kind: str = "task", description: str = "",
        acceptance: list[str] | None = None, requirements: list[str] | None = None, by: str = CODE, key: str = "",
        priority: str = DEFAULT_PRIORITY) -> dict:
    """A new ticket, READY. key: what it is for ("skeleton", "build:REQ-3", "gate:run"), so code makes it once."""
    known = {r["id"] for r in p.get("requirements") or []}
    t: dict[str, Any] = {
        "id": f"TKT-{max((number(t) for t in all_(p)), default=0) + 1}", "feature": feature,
        "type": kind if kind in TYPES else "task", "title": title.strip()[:200], "description": description.strip(),
        "acceptance": [str(a) for a in acceptance or [] if str(a).strip()],
        "requirements": [r for r in requirements or [] if r in known], "key": key, "status": "ready",
        "priority": priority if priority in PRIORITIES else DEFAULT_PRIORITY, "reopens": 0, "comments": [],
        "created_by": by, "assignee": "", "attempts": 0, "waiting_on": "",
        "history": [{"t": now(), "status": "ready", "by": by, "note": "created"}]}
    all_(p).append(t)
    return t


def edit(p: dict, tid: str, by: str, title: str | None = None, description: str | None = None,
         acceptance: list[str] | None = None, priority: str | None = None) -> dict:
    """Change what a waiting ticket says (None leaves a field as it is). The history notes which fields changed."""
    t = need(p, tid)
    if t["status"] not in machine.WAITING:
        raise ValueError(f"{tid} is {t['status'].replace('_', ' ')}: leave a remark, or stop its run to edit it")
    new: dict[str, Any] = {}
    if title is not None:
        if not title.strip():
            raise ValueError("a ticket needs a title")
        new["title"] = title.strip()[:200]
    if description is not None:
        new["description"] = description.strip()
    if acceptance is not None:
        new["acceptance"] = [str(a).strip() for a in acceptance if str(a).strip()]
    if priority is not None:
        if priority not in PRIORITIES:
            raise ValueError(f"unknown priority {priority!r}: use {', '.join(PRIORITIES)}")
        new["priority"] = priority
    if changed := [k for k, v in new.items() if t.get(k) != v]:
        t.update({k: new[k] for k in changed})
        t["history"].append({"t": now(), "status": t["status"], "by": by, "note": f"edited: {', '.join(changed)}"})
    return t


def set_branch(p: dict, tid: str, branch: str) -> dict:
    """Link the ticket to the git branch its work is done on: its story's branch."""
    t = need(p, tid)
    t["branch"] = branch
    return t


# ---- its way

def set_status(p: dict, tid: str, status: str, by: str, note: str = "") -> dict:
    t = need(p, tid)
    machine.check(t, status)
    if status == "in_progress":
        t["assignee"] = by
    if t["status"] == status and not note:
        return t
    t["status"] = status
    t["history"].append({"t": now(), "status": status, "by": by, "note": note[:500]})
    return t


def _rank(t: dict) -> tuple:
    """Priority A first (what QA sent back), then bugs, then in the order they were made; a ticket that keeps failing
    goes after the ones that have not."""
    return (budgets.since_grant(t, "failures") >= KEEPS_FAILING,
            PRIORITIES.index(t.get("priority") or DEFAULT_PRIORITY), t["type"] != "bug", number(t))


def ready(p: dict, sid: str) -> list[dict]:
    return sorted((t for t in for_feature(p, sid) if t["status"] == "ready"), key=_rank)


def awaiting_qa(p: dict, sid: str) -> list[dict]:
    """Tickets a worker finished that QA has not decided on yet."""
    return [t for t in for_feature(p, sid) if t["status"] in ("review", "qa")]


def take(p: dict, sid: str, worker: str) -> dict | None:
    """The next READY ticket, for `worker`. None while one of the story waits for QA's verdict, and when none is
    ready."""
    if awaiting_qa(p, sid) or not (r := ready(p, sid)):
        return None
    return set_status(p, r[0]["id"], "in_progress", worker)


def requeue_orphans(p: dict, sid: str) -> list[str]:
    """Tickets a stopped run left in work have no worker any more: READY again (the branch keeps the work). One whose
    worker had finished goes back marked `qa_due`: QA follows without another worker run (qa_resume)."""
    out = []
    for t in for_feature(p, sid):
        if t["status"] in ("in_progress", "review", "qa"):
            due = t["status"] != "in_progress"
            if due:
                t["qa_due"] = True
            set_status(p, t["id"], "ready", CODE, QA_DUE if due else "run stopped; taken again")
            out.append(t["id"])
    return out


def qa_resume(p: dict, tid: str) -> dict | None:
    """REVIEW again, for QA, when the ticket's worker had finished before a stop (requeue_orphans); else None."""
    if not need(p, tid).pop("qa_due", None):
        return None
    return set_status(p, tid, "review", CODE, "its worker had finished when the run was stopped")


def submit(p: dict, tid: str, worker: str, report: dict | None = None) -> dict:
    """The worker is done with the ticket: it goes to QA (REVIEW until QA picks it up)."""
    t = set_status(p, tid, "review", worker, (report or {}).get("summary", "")[:300])
    thread.attach_report(p, tid, worker, report)
    return t


def retry(p: dict, tid: str, worker: str, reason: str, max_retries: int, max_failures: int = 0,
          supervise: bool = False) -> dict:
    """A worker run that did not finish: READY again, or FAILED when out of retries or out of its failure budget.
    `reason` (what refused its finish, or why it stopped) is recorded as the failure. supervise: a ticket that is stuck
    gets a diagnosis before its retries end; the budget is final. Neither ends a ticket whose workers still follow a
    diagnosis."""
    t = need(p, tid)
    budgets.spend(t, "runs")
    failures.record_failure(t, "run", reason)
    reason = reason.strip().splitlines()[0][:200] if reason.strip() else "no result"
    if failures.out_of_budget(t, max_failures):
        return give_up(p, tid, CODE, f"{reason}; failed {failures.failures_counted(t)} times in all")
    t["attempts"] += 1
    note = f"retry {t['attempts']}/{max_retries}: {reason}"
    if t["attempts"] > max_retries:
        if failures.following_diagnosis(t):
            note = f"next run on the supervisor's diagnosis: {reason}"
        elif supervise and failures.needs_diagnosis(t):
            note = f"out of retries, diagnosis first: {reason}"
        else:
            return set_status(p, tid, "failed", CODE, f"gave up after {t['attempts']} attempts: {reason}")
    return set_status(p, tid, "ready", CODE, note)


def give_up(p: dict, tid: str, by: str, why: str) -> dict:
    """FAILED for good: the ticket waits for the user (hand_over grants it a new budget)."""
    return set_status(p, tid, "failed", by, f"gave up: {why}. Waits for you: give it to a worker to try again")


# ---- a new budget

def _new_budget(t: dict, by: str, why: str) -> None:
    """Its retries, QA failures and diagnoses start again; the failures so far stay recorded, and so does the grant
    (domain/budgets.py)."""
    budgets.grant(t, by, why)
    t["attempts"], t["qa_fails"], t["judge_fails"] = 0, 0, 0
    t["granted"] = t["diagnosed"] = len(t.get("failures") or [])
    t["diagnoses"] = []


def hand_over(p: dict, tid: str, worker: str) -> dict:
    """The user gives a ticket to a worker now, not while another ticket of its story waits for QA. A question it
    waited on no longer holds it back; a FAILED one gets a new failure budget."""
    t = need(p, tid)
    if busy := [x["id"] for x in awaiting_qa(p, t["feature"]) if x["id"] != tid]:
        raise ValueError(f"{', '.join(busy)} of the same story waits for QA: try again once QA decided")
    t["waiting_on"] = ""
    note = "given to the worker by the user"
    if t["status"] == "failed":
        _new_budget(t, "user", note)
        note += ": a new failure budget"
    return set_status(p, tid, "in_progress", worker, note)


def revive_one(p: dict, tid: str, by: str, why: str) -> dict:
    """A FAILED ticket goes on with a new failure budget; any other is left as it is."""
    t = need(p, tid)
    if t["status"] == "failed":
        _new_budget(t, by, why)
        set_status(p, tid, "ready", by, f"{why}: a new failure budget")
    return t


def revive(p: dict, key: str, why: str) -> list[str]:
    """What failed on `key` was not the tickets' fault and is corrected now: those FAILED on it go on. Returns them."""
    out = [t["id"] for t in all_(p) if t["status"] == "failed"
           and key in {t.get("key"), *((t.get("failures") or [{}])[-1].get("keys") or [])}]
    for tid in out:
        revive_one(p, tid, CODE, why)
    return out


def reopen_failed(p: dict, sid: str, why: str) -> list[str]:
    """The user goes on with a story: its FAILED tickets go on first, with a new failure budget. Returns them."""
    out = needing_rework(p, sid)
    for tid in out:
        need(p, tid)["priority"] = "A"
        revive_one(p, tid, "user", why)
    return out


# ---- QA

def qa_start(p: dict, tid: str) -> dict:
    return set_status(p, tid, "qa", "qa", "QA checks the ticket")


def qa_pass(p: dict, tid: str, label: str) -> dict:
    t = set_status(p, tid, "done", "qa", f"PASS ({label})")
    t["qa_fails"] = 0
    return t


def judge_sent_back(p: dict, tid: str) -> int:
    """The QA agent found the ticket not done although its checks pass; returns how often since the ticket was last
    given to a worker (it is asked TICKET_JUDGE_ROUNDS times, then the checks decide)."""
    t = need(p, tid)
    t["judge_fails"] = int(t.get("judge_fails") or 0) + 1
    return int(t["judge_fails"])


def qa_fail(p: dict, tid: str, findings: list[str], label: str, max_fails: int = 0, by: str = "qa",
            max_failures: int = 0, supervise: bool = False) -> dict:
    """QA failed: one comment per finding, then READY with priority A, so a worker takes it before anything else.
    After `max_fails` failures in a row, or once its failure budget is used up, FAILED instead (0 = no limit). A ticket
    that was DONE is reopened with a new budget, the first time: the failures on its way to DONE are behind it.
    supervise: a stuck one gets a diagnosis before `max_fails` ends it; the budget is final. Neither ends a ticket whose
    workers still follow a diagnosis."""
    t = need(p, tid)
    if t["status"] == "done" and not any(g["why"].startswith(REOPENED) for g in budgets.grants(t)):
        _new_budget(t, by, f"{REOPENED} ({label})")
    failures.record_failure(t, "qa", "\n".join(findings or []))
    for f in findings or ["QA failed without details"]:
        thread.comment(p, tid, by, f"QA ({label}): FAIL.\n{f.strip()}", kind="finding")
    t["reopens"] += 1
    t["qa_fails"] = t.get("qa_fails", 0) + 1
    t["priority"], t["attempts"] = "A", 0
    if failures.out_of_budget(t, max_failures):
        return set_status(p, tid, "failed", by, f"FAIL ({label}): failed {failures.failures_counted(t)} times in all. "
                                                f"Waits for you: give it to a worker to try again")
    if (max_fails and t["qa_fails"] > max_fails and not failures.following_diagnosis(t)
            and not (supervise and failures.needs_diagnosis(t))):
        return set_status(p, tid, "failed", by, f"FAIL ({label}): failed QA {t['qa_fails']} times in a row")
    return set_status(p, tid, "ready", by, f"FAIL ({label}): worked on next")


# ---- what the gates of a story find

def owners(p: dict, sid: str, key: str) -> list[dict]:
    """The tickets of the story that serve requirement `key`. Failed and cancelled ones own nothing."""
    return [t for t in for_feature(p, sid) if key in t["requirements"] and t["status"] not in ("failed", "cancelled")]


def file_bug(p: dict, sid: str, key: str, title: str, description: str, requirements: list[str],
             label: str, max_fails: int = 0, max_failures: int = 0, supervise: bool = False) -> dict:
    """A failure no open ticket of the story owns (a gate, a requirement built from stubs or by an earlier story): one
    bug per failure key per story, priority A, sent back again while it keeps failing, within the same limits as any
    ticket. A FAILED bug stays FAILED (the finding is added to its thread)."""
    t = next((t for t in for_feature(p, sid) if t["type"] == "bug" and t["key"] == key), None)
    if t is None:
        t = add(p, sid, title, "bug", description, requirements=requirements, by="qa", key=key, priority="A")
        thread.comment(p, t["id"], "qa", f"QA ({label}): FAIL.\n{description.strip()}", kind="finding")
        return t
    t["description"] = description.strip()
    if t["status"] == "failed":
        thread.comment(p, t["id"], "qa", f"QA ({label}): still FAILS.\n{description.strip()}", kind="finding")
    elif t["status"] in ("done", "review", "qa"):
        return qa_fail(p, t["id"], [description], label, max_fails, max_failures=max_failures, supervise=supervise)
    return t


def feature_findings(p: dict, sid: str, found: dict[str, str], requirements: dict[str, list[str]],
                     label: str, max_fails: int = 0, max_failures: int = 0, supervise: bool = False,
                     concerned: dict[str, list[str]] | None = None, titles: dict[str, str] | None = None) -> list[str]:
    """The gates of the story failed: each failing requirement goes back to the done tickets that built it (priority
    A), only to those in `concerned` (requirement -> tickets the reviewer named) when it names any of them; a failure no
    ticket owns (a gate, an exploit, a requirement built from stubs) becomes a bug (named by `titles`, when it is in
    there). Returns the tickets sent back (not those that are FAILED now: they wait for the user)."""
    out: list[str] = []
    for key in sorted(found):
        mine = [t for t in owners(p, sid, key) if t["type"] != "bug"] if not key.startswith("gate:") else []
        if any(t["status"] != "done" for t in mine):
            continue  # still being built: QA judges it again when it is done
        named = [t for t in mine if t["id"] in (concerned or {}).get(key, [])]
        for t in named or mine:
            if qa_fail(p, t["id"], [found[key]], label, max_fails, max_failures=max_failures,
                       supervise=supervise)["status"] != "failed":
                out.append(t["id"])
        if mine:
            continue
        what = key.replace("gate:", "the ") + (" gate" if key.startswith("gate:") else "")
        bug = file_bug(p, sid, key, (titles or {}).get(key) or f"{what} fails QA", found[key],
                       requirements.get(key) or [], label, max_fails, max_failures, supervise)
        if bug["status"] != "failed":
            out.append(bug["id"])
    return list(dict.fromkeys(out))


# ---- the end of a story

def needing_rework(p: dict, sid: str) -> list[str]:
    """The story's tickets that FAILED: work it did not finish, even when its requirements pass."""
    return [t["id"] for t in for_feature(p, sid) if t["status"] == "failed"]


def unfinished(p: dict, sid: str) -> list[str]:
    """The story's tickets that are neither DONE nor cancelled. While there are any, the story is not finished."""
    return [t["id"] for t in for_feature(p, sid) if t["status"] not in ("done", "cancelled")]


def settle_verified(p: dict, sid: str, passed: set[str], label: str) -> list[str]:
    """The gates of the story passed: a FAILED ticket whose requirements (or, without any, its failure key) all pass is
    DONE now, although its workers ran out of attempts: the code does what the ticket was for. So is an open bug for a
    failure key that passes now. A failed ticket tied to nothing that was verified still waits for the user. Returns
    the tickets closed."""
    out = []
    for t in for_feature(p, sid):
        bug = t["type"] == "bug" and t.get("key") in passed and t["status"] in machine.WAITING
        if t["status"] != "failed" and not bug:
            continue
        covers = [t["key"]] if bug else list(t["requirements"]) or ([t["key"]] if t.get("key") else [])
        if not covers or not set(covers) <= passed:
            continue
        what = ", ".join(covers)
        why = "its own attempts ran out" if t["status"] == "failed" else "it was still open"
        thread.comment(p, t["id"], "qa", f"QA ({label}): {what} pass{'es' if len(covers) == 1 else ''} the story's "
                                         f"gates, so this ticket is done although {why}.")
        set_status(p, t["id"], "done", "qa", f"PASS ({label}): {what} verified")
        t["qa_fails"] = 0
        out.append(t["id"])
    return out


def close_feature(p: dict, sid: str) -> list[str]:
    """The story ends: whatever is not DONE (or cancelled) is FAILED."""
    out = [t["id"] for t in for_feature(p, sid) if t["status"] not in machine.ENDED]
    for tid in out:
        set_status(p, tid, "failed", CODE, f"story ended in {need(p, tid)['status']}")
    return out


def discard(p: dict, sid: str) -> None:
    """The user throws the design of a story away: what its tickets were for is made anew."""
    for t in for_feature(p, sid):
        if t["status"] != "cancelled":
            set_status(p, t["id"], "cancelled", "user", "the story is designed anew")
        t["key"] = ""


def listing(p: dict, sid: str | None = None) -> str:
    """One line per ticket."""
    return "\n".join(f"{t['id']} [{t['status']}] {t['type']}: {t['title']}"
                     + (f" ({', '.join(t['requirements'])})" if t["requirements"] else "")
                     for t in all_(p) if sid is None or t["feature"] == sid) or "(none)"
