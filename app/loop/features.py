"""Feature-based build: F0 builds the skeleton of the whole system, then the features are built side by side, each
as soon as the features it builds on (`after`) are finished, as many at once as the work queue has workers.

Every feature runs as a job in a lane of its own (app/loop/workqueue.py), in a clone of its own with a sandbox of its
own (app/workspace/clones.py): nothing it runs can touch another feature's files or the main checkout.

F0 builds the walking skeleton of the complete system from the contract (layout, interfaces, wiring, test harness,
run commands). Each feature F1..Fn then, on top of it, on branch loopsmith-ai/feature-<n>/<goal> in its clone:
  1. writes the acceptance checks for its own requirements (against the real architecture; they go to main at once),
  2. the Scrum Master plans it into tickets (only direct dependencies linked),
  3. a worker takes the next READY ticket (all dependencies DONE, priority A first) and builds it on the feature's
     branch: one branch per feature, every ticket is a commit on it ("<ticket id>: <title>"). QA checks it right
     away (app/loop/ticket_qa.py); meanwhile no other ticket of the feature is started. PASS: the ticket is DONE.
     FAIL: QA's findings are posted on the ticket and it goes back to the backlog with priority A (so it is fixed
     next, on top of its own work). Then the next ticket. A spec'd leaf (a ticket that names its files) climbs its
     escalation ladder instead of the retry limits (app/domain/ladder.py): the leaf model twice, the builder model,
     the supervisor's diagnosis, the user,
  4. once no ticket can be started, development (features finished meanwhile) is merged in and QA verifies the
     feature as a whole (its requirements and those of finished features). Once that passes the exploiter attacks it
     (app/loop/attack.py); every exploit that works becomes a bug. What fails goes back to the tickets that
     built it (priority A) or becomes a bug, and the workers go on. At most FEATURE_MAX_ITERATIONS such rounds; what
     still fails is carried over or stops the feature for the user (no new feature starts until they continue).
     A round that would judge what the failed round before it judged (no ticket worked on, the same code and
     checks) is not run: the feature ends there, with what its tickets wait for,
     Requirements that pass are not enough: with a ticket that is not DONE the feature stops for the user just the
     same, so nothing is built on half of it,
  5. when it ends (done or carried over), is collected into main, merged into development and delivered to the remote
     (app/loop/delivery.py). Nothing else reaches the remote. Each finished feature starts the features waiting
     for it (schedule()).
After the last feature the whole-project loop runs as hardening (pipeline.after_features): what fails there becomes
priority-A bugs that the workers fix the same way, in a clone of the last feature. There is no separate fixer: every
change is a worker's ticket, checked by QA.

The rules of the feature plan (normalize, assign_new, scope, ready, ...) are in app/project/feature_plan.py; the
ticket rules in app/project/tickets.py. This module drives the features (kept as plan["features"] in the data).
"""
import hashlib
import json
import threading
from collections.abc import Callable
from functools import partial

from ..agents.scrum_master import ScrumMaster
from ..agents.briefs import existing_code
from ..agents.builder import is_contradiction
from ..core import config, guidance, store, swap
from ..domain import ladder
from ..project import clarify, exploits, filed, tickets
from ..project.feature_plan import (FUNCTIONAL_GATES, assign_new, carry_over, held_elsewhere, later_criteria, number,
                                    pending, ready, scope, summary, task_instruction)
from ..project.feature_plan import ARCH_ID
from ..workspace import branches, clones, leafclones, relocated, ticketwork, treeguard
from . import (acceptance, attack, build, delivery, fixing, lanehalt, leafmodel, parent_review, pipeline, runner,
               stubstory, supervision, ticket_qa, verify)

Merge = Callable[[], tuple[bool, str]]  # a leaf's merge onto its feature branch: (merged, why not)

_schedule_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def worker(sid: str) -> str:
    """The worker name of a feature's lane."""
    return f"worker-{sid}"


def _save_feature(pid: str, sid: str, **fields) -> dict:
    def change(p: dict) -> dict:
        for s in p["plan"]["features"]:
            if s["id"] == sid:
                s.update(fields)
        return p
    return store.mutate(pid, change)


def _feature(p: dict, sid: str) -> dict:
    return next(s for s in p["plan"]["features"] if s["id"] == sid)


def start(pid: str) -> None:
    """Begin (or continue) the features: plan new stories into features, then schedule what may start. Called from
    the loop job; the features run as jobs of their own once it ended."""
    def prepare(p: dict) -> None:
        assign_new(p["plan"], [r["id"] for r in p["requirements"]], p.get("stories") or [])
        if halted := p.pop("halted", None):  # the user continued after a feature stopped for them
            tickets.reopen_failed(p, halted, "continued by the user")
    store.mutate(pid, prepare)
    schedule(pid)


def schedule(pid: str) -> list[str]:
    """Launch a lane job for every feature that may start now; when none is pending or running any more, launch the
    hardening. Nothing starts while a feature waits for the user. Returns the features launched."""
    with _guard:
        lock = _schedule_locks.setdefault(pid, threading.Lock())
    with lock:
        p = store.load(pid)
        if p.get("halted"):
            return []
        running = runner.lanes_running(pid)
        todo = ready(p["plan"], running)
        if stubstory.on(p):  # stubs are designed in a story's clone: such a story runs alone
            todo = stubstory.turn(p, todo, running)
        for f in todo:
            _launch(pid, f["id"])
        running |= {f["id"] for f in todo}
        if running:
            store.update(pid, status="building", phase_detail=f"Features running: {', '.join(sorted(running))}")
        elif not pending(p["plan"]) and not runner.is_running(pid):
            store.update(pid, built=True, max_iterations=p["iteration"] + config.MAX_ITERATIONS)
            store.emit(pid, "feature", f"Features finished:\n{summary(p['plan'])}\nHardening: verifying the whole "
                                       f"project")
            runner.launch(pid, pipeline.after_features)
        return [f["id"] for f in todo]


def after_given(pid: str) -> None:
    """A ticket the user gave to a worker ran in its feature's lane. While the build is on, schedule() counted that job
    as the feature running and did not start the lane; it may now (F0's lane never started when a ticket was given
    while the build was still planning, and the project showed "building" with nothing running)."""
    p = store.load(pid)
    if p.get("status") == "building" and not p.get("halted"):
        schedule(pid)


def _launch(pid: str, sid: str) -> None:
    outcome: dict = {}

    def run_feature_job(pid: str, stop_ev) -> None:
        outcome["ok"] = run_feature(pid, stop_ev, sid)

    def done() -> None:
        if outcome.get("ok"):  # stopped, failed or waiting for the user: nothing new starts from here
            schedule(pid)

    runner.launch(pid, run_feature_job, lane=sid, on_done=done)


def run_feature(pid: str, stop_ev, sid: str) -> bool:
    """One feature, in its clone (made now, or the one a stopped run left). False when it failed QA and waits for
    the user."""
    feature = _feature(store.load(pid), sid)
    branch = feature_branch(feature)
    clones.ensure(pid, sid, branch)
    _save_feature(pid, sid, branch=branch)
    with store.in_feature(pid, sid):
        build.remirror(pid, f"bookkeeping on {branch}")
        ok = _run_feature(pid, stop_ev, sid)
    if not ok:
        label = f"Feature {sid}"
        store.mutate(pid, lambda p: p.update(halted=sid, status="needs_attention",
                                             phase_detail=(p.get("lanes") or {}).get(sid, {}).get("detail")
                                             or f"{label} fails QA: waiting for you"))
    return ok


def _run_feature(pid: str, stop_ev, sid: str) -> bool:
    """One feature, inside its lane (store.in_feature). False when it failed QA and waits for the user."""
    p = _save_feature(pid, sid, status="active")
    feature = _feature(p, sid)
    label = f"Feature {sid}: {feature['goal']}"
    store.emit(pid, "feature", f"{label} started", feature=sid)
    from_stubs = stubstory.applies(p, feature)  # designed as stubs and filled, instead of planned into tickets
    if from_stubs:
        stubstory.design(pid, stop_ev, feature, label)
    if stubstory.on(p):  # no planner: code makes the tickets no stub stands for
        stubstory.planned(pid, feature, label)
    branch = feature_branch(feature) if stubstory.on(p) else _plan(pid, stop_ev, feature, label)
    if feature["requirements"]:  # locked before a worker takes the first ticket
        acceptance.ensure_checks(pid, stop_ev, only=set(feature["requirements"]))
    if from_stubs:
        stubstory.fill(pid, stop_ev, sid, label)
    if not _rounds(pid, stop_ev, sid, label, branch):
        return False  # the clone and its branch stay; the next run continues there
    feature = _feature(store.load(pid), sid)
    _mark_done(pid)
    delivery.end_feature(pid, branch, f"Feature {sid} {feature['status']}")
    plan_ahead(pid, stop_ev)  # one model at a time: the next feature is planned while the planning model is loaded
    store.emit(pid, "feature", f"{label}: {feature['status']}"
               + (f" · carried over: {', '.join(feature['carried'])}" if feature["carried"] else ""), feature=sid)
    return True


def _mark_done(pid: str) -> None:
    """The requirement files of what passed say `done` (project/filed.py). Written where the feature was built, so
    it reaches development with the feature's merge."""
    if marked := filed.done(store.load(pid), store.workspace(pid)):
        store.emit(pid, "info", f"Done, as their files now say: {', '.join(marked)}")


def feature_branch(feature: dict) -> str:
    """The feature's branch (recorded on the feature once it started)."""
    return feature.get("branch") or branches.feature_branch(number(feature), feature.get("goal", ""))


def ahead(plan: dict, running: set[str]) -> list[dict]:
    """The features to plan now: those running or free to start, and at most PLAN_AHEAD of the pending ones after them
    (in plan order)."""
    now = {f["id"] for f in ready(plan, running)} | {f["id"] for f in pending(plan)
                                                      if f["id"] in running or f["status"] == "active"}
    out, later = [], max(0, int(config.PLAN_AHEAD))
    for f in pending(plan):
        if f["id"] in now:
            out.append(f)
        elif later:
            later -= 1
            out.append(f)
    return out


def plan_ahead(pid: str, stop_ev) -> None:
    """One model at a time (LLM_SWAP): the features that may start now and the next PLAN_AHEAD are planned into
    tickets and their requirements get their locked checks, on the planning and test models, before their leaves are
    built on the leaf model; so the leaf model's turns are long. Runs again when a feature ends (_run_feature)."""
    if not swap.enabled():
        return
    p = store.load(pid)
    todo = ahead(p["plan"], runner.lanes_running(pid))
    with store.on_main(pid):  # the Scrum Master reads what is merged so far; the checks' copy is main's
        for feature in todo:
            if not stubstory.on(p):  # a project built from stubs has no planner: only its checks are written ahead
                _plan(pid, stop_ev, feature, f"Feature {feature['id']}: {feature['goal']}")
        acceptance.ensure_checks(pid, stop_ev, only={r for f in todo for r in f["requirements"]})


def _plan(pid: str, stop_ev, feature: dict, label: str) -> str:
    """Feature planning (Scrum Master) when it has no tickets yet. Returns the feature branch (checked out in the
    feature's clone)."""
    sid = feature["id"]
    p = store.load(pid)
    if not tickets.for_feature(p, sid):
        runner.phase(pid, "planning", f"{label} · planning")
        runner.step(pid, "feature_planning", f"Scrum Master: planning feature {sid} into tickets")
        ScrumMaster(pid, feature, should_stop=stop_ev.is_set, meter=runner.meter(p)).plan()
        if stop_ev.is_set():
            raise runner.Stopped()
    return feature_branch(feature)


def work_tickets(pid: str, stop_ev, sid: str, label: str, branch: str) -> int:
    """Workers take the feature's tickets one by one until none can be started (dependencies not DONE, out of
    retries, waiting for the user), each on the feature's branch `branch` (checked out in the current workspace) and
    checked by QA before the next one starts. Returns how many ran."""
    store.mutate(pid, lambda p: tickets.requeue_orphans(p, sid))  # a resumed run: nobody works on those any more
    _relocate(pid, sid, label)
    n = 0
    from . import leafwork  # it imports this module
    while config.LEAF_PARALLEL > 1:  # leaves side by side, each in a clone of its own (loop/leafwork.py)
        n += leafwork.run(pid, stop_ev, sid, label, branch)
        if not _reviews_due(pid, stop_ev, sid):
            break
    while config.LEAF_PARALLEL <= 1:
        while (t := store.mutate(pid, lambda p: tickets.take(p, sid, worker(sid), first=on_loaded(pid)))) is not None:
            _work(pid, stop_ev, sid, t, label, branch)
            n += 1
            if (halt := lanehalt.found(pid, sid))[0]:  # tickets fail for the same reason: fix that first
                lanehalt.settle(pid, stop_ev, sid, label, *halt)
        if not _reviews_due(pid, stop_ev, sid):  # reviews held back for the model turn: they may reopen tickets
            break

    def tidy(p: dict) -> dict:
        for task in p["plan"]["tasks"]:
            if task.get("feature") == sid and all(t["status"] == "done" for t in tickets.for_feature(p, sid)):
                task["done"] = True
        return p
    p = store.mutate(pid, tidy)
    if waiting := tickets.waiting(p, sid):
        store.emit(pid, "info", f"{label}: {len(waiting)} ticket(s) wait for their dependencies: "
                   + ", ".join(f"{t['id']} (after {', '.join(tickets.inherited_deps(p, t))})" for t in waiting))
    store.git_commit(pid, f"feature {sid}: tickets worked")
    return n


def _relocate(pid: str, sid: str, label: str) -> None:
    """Tickets written from the plan may name a directory the code is not in (the plan's `app/` was built as
    `src/app/`): point the feature's open tickets to where it is, before a worker starts a second app beside it."""
    named = [f for t in tickets.for_feature(store.load(pid), sid) for f in t.get("files") or []]
    where = relocated.moved(store.main_workspace(pid), named)
    if where and (changed := store.mutate(pid, lambda p: tickets.relocate(p, sid, where))):
        store.emit(pid, "info", f"{label}: " + "; ".join(f"the plan's {a}/ is {b}/ in the repository"
                                                          for a, b in where.items())
                   + f". {len(changed)} ticket(s) now name their files there: {', '.join(changed)}")


def _model_of(t: dict, pid: str = "") -> str:
    """The model the ticket's next run uses: its ladder step's (a leaf), the builder's (any other ticket). pid: the
    project, so a leaf model that keeps failing is left out (loop/leafmodel.py)."""
    at = (leafmodel.step(pid, t) if pid else ladder.step(t)) if ladder.on_ladder(t) else ""
    return config.model_for(ladder.role(t, at) if at else f"builder:{t['id']}")


def on_loaded(pid: str) -> Callable[[dict], bool]:
    """With one model at a time (core/swap.py): whether a ticket runs on the model whose turn it is, so it goes
    first; read once, for one taking. While the leaf model is skipped (loop/leafmodel.py) a leaf at its first steps
    runs on the builder model: the recipe manager's TKT-64, given back by the user with priority A, and four leaves
    that had never run waited behind six that had failed twice, because their step was still called the leaf
    model's and that model was not loaded."""
    loaded, skipped = swap.loaded(), leafmodel.off(pid)

    def first(t: dict) -> bool:
        at = ladder.step(t) if ladder.on_ladder(t) else ""
        at = "builder" if skipped and at in leafmodel.LEAF_STEPS else at
        return loaded in (None, config.model_for(ladder.role(t, at) if at else f"builder:{t['id']}"))
    return first


def _reviews_due(pid: str, stop_ev, sid: str) -> bool:
    """The reviews of the feature's parents whose sub-tasks are all done and that were held back while another
    model had its turn (_qa). Returns whether one failed: its finding reopened or created work."""
    failed = False
    for parent in parent_review.due_in(store.load(pid), sid):
        _review_parent(pid, stop_ev, parent)
        failed = failed or not (tickets.get(store.load(pid), parent["id"]) or {}).get(parent_review.REVIEWED)
    return failed


def _work(pid: str, stop_ev, sid: str, t: dict, label: str, branch: str, merge: Merge | None = None) -> None:
    """One ticket, holding its model's turn (core/swap.py) from its run through its QA, so the next ticket of the lane
    follows on the same model. merge: a leaf built in a clone of its own, merged onto the feature branch before QA's
    PASS counts (loop/leafwork.py)."""
    if merge is not None:  # a leaf beside others: each run takes its turn where it is placed (on the GPU only)
        _work_ticket(pid, stop_ev, sid, t, label, branch, merge)
        return
    try:
        with swap.claim(f"builder:{t['id']}", _model_of(t, pid), cancel=stop_ev.is_set):
            _work_ticket(pid, stop_ev, sid, t, label, branch, merge)
    except swap.Cancelled as e:
        raise runner.Stopped() from e


def _work_ticket(pid: str, stop_ev, sid: str, t: dict, label: str, branch: str, merge: Merge | None = None) -> None:
    """One ticket: the worker builds it on its feature's branch `branch` (one commit), QA checks it there. PASS:
    DONE. FAIL: back to the backlog with priority A; the work stays on the branch for the next worker."""
    _adopt_ticket_branch(pid, t["id"], branch)
    if _qa_was_due(pid, stop_ev, t["id"], label, merge):
        return
    at = ""
    if ladder.on_ladder(tickets.get(store.load(pid), t["id"]) or t):
        if not (at := _climb(pid, stop_ev, t["id"])):
            return  # FAILED for the user, or the supervisor's question waits for them
    elif not supervision.before_work(pid, stop_ev, t["id"]):
        return  # the supervisor's question waits for the user
    res = _worker(pid, stop_ev, sid, t, label, at)
    cur = tickets.get(store.load(pid), t["id"]) or t
    if cur["status"] == "review":  # unfinished: nothing to check
        _qa(pid, stop_ev, cur, (res.get("report") or {}).get("files_changed") or [], merge)
        # The ticket's QA left its last step (a gate, "review", "dispute"): the lane is back at its tickets until the
        # next one is taken or the feature's own QA round starts, so the lane map shows no station it never reached.
        runner.step(pid, "tickets", f"{label} · {t['id']} checked, on to the next ticket")


def _qa_was_due(pid: str, stop_ev, tid: str, label: str, merge: Merge | None) -> bool:
    """A ticket whose worker had finished when a stop came before QA's verdict (tickets.requeue_orphans: a restart,
    a halted lane): QA follows now, without another worker run. Whether it was one."""
    if not (tickets.get(store.load(pid), tid) or {}).get("qa_due"):
        return False
    cur = store.mutate(pid, lambda p: tickets.qa_resume(p, tid))
    if cur is None:
        return False
    store.emit(pid, "info", f"{tid}: its worker had finished when the run was stopped: QA follows, without another "
                            f"worker run")
    _qa(pid, stop_ev, cur, sorted(ticketwork.files(store.workspace(pid), {tid})), merge)
    runner.step(pid, "tickets", f"{label} · {tid} checked, on to the next ticket")
    return True


def _climb(pid: str, stop_ev, tid: str) -> str:
    """A spec'd leaf's step on its escalation ladder (app/domain/ladder.py): the step its run takes, "" when it does
    not run (FAILED for the user, or the diagnosis asked the user a question). The diagnosis step runs the supervisor
    once, then the builder follows it."""
    t = tickets.get(store.load(pid), tid) or {}
    at = leafmodel.step(pid, t)
    if at == "diagnose":
        store.emit(pid, "warn", f"{tid} failed on the leaf model twice and on the builder model: the supervisor "
                                f"looks for the root cause")
        if not supervision.diagnose(pid, stop_ev, tid, ladder.keys(t)):
            return ""
        at = leafmodel.step(pid, tickets.get(store.load(pid), tid) or t)
    if at == "user":
        _give_up_ladder(pid, tid)
        return ""
    return at


def _give_up_ladder(pid: str, tid: str) -> None:
    why = ladder.why_user(tickets.get(store.load(pid), tid) or {})
    store.mutate(pid, lambda p: tickets.give_up(p, tid, "scrum-master", why))
    store.emit(pid, "warn", f"{tid}: {why}: FAILED, waits for you")


def _after_ladder_failure(pid: str, tid: str) -> None:
    """A spec'd leaf failed (its run, or QA): when that was its ladder's last step it is FAILED now, not taken again."""
    t = tickets.get(store.load(pid), tid) or {}
    if t.get("status") != "failed" and ladder.step(t) == "user":
        _give_up_ladder(pid, tid)


def _adopt_ticket_branch(pid: str, tid: str, branch: str) -> None:
    """Link the ticket to its feature's branch. A ticket from before (it had a branch of its own, in main) brings
    the work on that branch along: merged into the feature branch, which is checked out."""
    old = (tickets.get(store.load(pid), tid) or {}).get("branch") or ""
    ws = store.workspace(pid)
    ref = f"{clones.REMOTE}/{old}" if store.lane(pid) else old  # a clone sees main's branches as its remote's
    legacy = old != branch and branches.is_ticket(old) and branches.ref_exists(ws, ref)
    if legacy and not branches.merged(ws, ref, branch):
        branches.merge(ws, ref, f"Merge {old} into {branch}")
        build.remirror(pid, f"{tid}: work from {old} moved onto {branch}")
    store.mutate(pid, lambda p: tickets.set_branch(p, tid, branch))


def _qa(pid: str, stop_ev, t: dict, changed: list[str], merge: Merge | None = None) -> bool:
    """QA of a finished ticket: DONE (PASS) or back to the backlog (FAIL). Returns whether it passed. merge: a leaf
    from a clone of its own passes only once it merged onto the feature branch; when it does not, it is built again
    (tickets.merge_back), and its parent's review waits for the leaves' round (loop/leafwork.py)."""
    tid = t["id"]
    store.mutate(pid, lambda p: tickets.qa_start(p, tid))
    runner.phase(pid, "verifying", f"QA of {tid}: {t['title']}")
    try:
        passed, findings = ticket_qa.check(pid, stop_ev, tid, changed)
    except ticket_qa.NoVerdict as e:
        question = str(e)
        c = store.mutate(pid, lambda p: clarify.ask(p, "ticket", tid, question, f"qa:{tid}"))
        store.git_commit(pid, f"{tid}: QA needs the user")
        store.emit(pid, "clarification", f"{c['id']} {tid}: its checks pass, but QA gave no verdict: waits for you")
        return False
    qa_label = f"QA of {tid}"
    climbs = ladder.on_ladder(tickets.get(store.load(pid), tid) or t)
    if passed and merge is not None:
        merged, why = merge()
        if not merged:
            store.mutate(pid, lambda p: tickets.merge_back(p, tid, why))
            store.git_commit(pid, f"{tid}: built again on the feature branch's new head")
            store.emit(pid, "warn", f"{tid} passed QA but did not merge onto the feature branch: built again")
            return False
    if passed:
        store.mutate(pid, lambda p: tickets.qa_pass(p, tid, qa_label))
        store.git_commit(pid, f"{tid}: passed QA")
        store.emit(pid, "info", f"{tid} passed QA")
        parent = parent_review.due(store.load(pid), tid) if climbs and merge is None else None
        if parent is not None and swap.loaded() in (None, config.model_for(f"qa:{parent['id']}")):
            _review_parent(pid, stop_ev, parent)  # else it waits for the review model's turn (_reviews_due)
        return True
    if climbs:  # its ladder decides when it ends, not QA's limits
        store.mutate(pid, lambda p: tickets.qa_fail(p, tid, findings, qa_label))
        _after_ladder_failure(pid, tid)
        t = tickets.get(store.load(pid), tid) or t
    else:
        t = store.mutate(pid, lambda p: tickets.qa_fail(p, tid, findings, qa_label, config.TICKET_QA_MAX_FAILS,
                                                      max_failures=config.TICKET_MAX_FAILURES,
                                                      supervise=supervision.enabled()))
    store.git_commit(pid, f"{tid}: failed QA")
    store.emit(pid, "warn", f"{tid} failed QA ({len(findings)} finding(s)): "
               + ("FAILED: out of attempts, waits for you" if t["status"] == "failed"
                  else "back to the backlog with priority A"))
    return False


def _review_parent(pid: str, stop_ev, parent: dict) -> None:
    """All sub-tasks of `parent` are done: its review (loop/parent_review.py). A finding no leaf owns becomes a new
    leaf, specified by the Scrum Master."""
    def specify(finding: str, parent: dict) -> str | None:
        feature = next((s for s in store.load(pid)["plan"]["features"] if s["id"] == parent["feature"]), None)
        return ScrumMaster(pid, feature, should_stop=stop_ev.is_set, meter=runner.meter(store.load(pid))).specify(
            finding, parent) if feature else None
    parent_review.review(pid, stop_ev, parent["id"], specify)
    store.git_commit(pid, f"{parent['id']}: reviewed")


def _instruction(p: dict, sid: str, t: dict) -> str:
    feature = next((s for s in p["plan"]["features"] if s["id"] == sid), None)
    work = tickets.pointer(t)
    if t.get("reopens"):
        work += (f"\n\nTHIS TICKET FAILED QA {t['reopens']} TIME(S). QA's findings are its latest comments (kind "
                 f"\"finding\") in the thread: fix every one of them first, then finish. Your work so far is on "
                 f"this branch: change it with small edits, do not start over.")
    if note := tickets.relocated_note(t):
        work += f"\n\n{note}"
    if remark := tickets.latest_remark(t):
        work += (f"\n\nTHE USER REMARKED ON THIS TICKET. It outranks every finding, diagnosis and checkpoint before it "
                 f"in the thread; where they disagree, do what the user says:\n{remark}")
    if diagnosis := tickets.latest_diagnosis(t):
        work += (f"\n\nTHIS TICKET KEPT FAILING FOR THE SAME REASON. A SUPERVISOR FOUND OUT WHY; follow its plan:\n"
                 f"{diagnosis}")
    if cp := tickets.latest_checkpoint(t):
        work += (f"\n\nCHECKPOINT OF THE LAST RUN ON THIS TICKET (its changes are on this branch):\n{cp}\n"
                 f"Continue from its next steps. Do not read again what it already lists unless you need exact lines.")
    if (ladder.on_ladder(t) and not tickets.started_clean(t) and (last := ladder.latest_failure(t))
            and last.get("kind") != "qa"):
        work += (f"\n\nTHE LAST RUN ON THIS TICKET FAILED: {last.get('summary') or 'no result'}\n"
                 f"Start from that: fix what it names first, then finish.")
    if feature and feature["id"] == ARCH_ID and stubstory.on(p):
        work += stubstory.SKELETON
    return task_instruction(p["plan"], feature, work, existing_code(p)) if feature else work


def _start(p: dict, tid: str, role: str) -> dict:
    """IN PROGRESS. The first start records how the gates stood (QA holds the ticket only to the gates it owes)."""
    t = tickets.set_status(p, tid, "in_progress", role)
    t.setdefault("gate_baseline", ticket_qa.gate_baseline(p))
    for up in tickets.ancestors(p, tid):  # its parents are reviewed again once it is done
        up.pop(parent_review.REVIEWED, None)
    return t


def _worker(pid: str, stop_ev, sid: str, t: dict, label: str, at: str = "") -> dict:
    """One worker run on ticket `t`. at: a spec'd leaf's ladder step (its run is on the leaf model or the builder's,
    and its failure is the ladder's to count); "" for any other ticket."""
    role = ladder.role(t, at) if at else f"builder:{t['id']}"
    store.mutate(pid, lambda p: _start(p, t["id"], role))
    runner.phase(pid, "building", f"{label} · {t['id']}: {t['title']}")
    p = store.load(pid)
    cur = tickets.get(p, t["id"]) or t
    feature: dict = next((s for s in p["plan"]["features"] if s["id"] == sid), {})
    res = build.run_builder(pid, stop_ev, role, _instruction(p, sid, cur),
                            focus=t["requirements"] or feature.get("requirements") or None, squash=True,
                            ref=("ticket", t["id"]))
    if cp := res.get("checkpoint"):  # the next run on this ticket starts from it (_instruction)
        store.mutate(pid, lambda p: tickets.comment(p, t["id"], role, f"Checkpoint:\n{cp}", kind="checkpoint"))
    if (tickets.get(store.load(pid), t["id"]) or {}).get("waiting_on"):
        return res  # the worker asked the user; the ticket stays BLOCKED until the answer
    if res.get("ok"):
        store.mutate(pid, lambda p: tickets.submit(p, t["id"], role, res.get("report")))
    elif at:  # the ladder counts it; no retry limit ends the ticket before the ladder's last step
        reason = res["result"] if res.get("no_progress") else res.get("refused") or res["result"]
        kind = "contradiction" if is_contradiction(reason) else "run"
        store.mutate(pid, lambda p: tickets.retry(p, t["id"], role, reason, len(ladder.STEPS), kind=kind))
        _after_ladder_failure(pid, t["id"])
    else:
        reason = res["result"] if res.get("no_progress") else res.get("refused") or res["result"]
        store.mutate(pid, lambda p: tickets.retry(p, t["id"], role, reason, config.TASK_MAX_RETRIES,
                                                 config.TICKET_MAX_FAILURES, supervise=supervision.enabled()))
    return res


def work_on(pid: str, stop_ev, tid: str) -> None:
    """A worker builds one ticket the user handed over, outside the feature loop, in its feature's clone (its lane), or
    in its own clone when it is a leaf built beside others (leafwork.job: its work is there, TKT-11 ran in the
    feature's clone without it); QA checks it as usual. While the feature is still open its work stays on the
    feature's branch; once the feature has ended, the clone is collected into development (delivered with the next
    feature) and thrown away. The project keeps the status it had."""
    p = store.load(pid)
    before = p["status"]
    t = tickets.get(p, tid)
    feature = next((s for s in (p.get("plan") or {}).get("features") or [] if t and s["id"] == t["feature"]), None)
    if t is None or feature is None:
        raise RuntimeError(f"{tid} has no feature in the plan")
    sid, open_ = feature["id"], feature["status"] == "active"
    branch = feature_branch(feature)
    clones.ensure(pid, sid, branch)
    if open_ and leafclones.exists(pid, sid, tid):
        from . import leafwork  # it imports this module
        leafwork.job(pid, stop_ev, sid, tid, f"{tid} (given by you)", branch)
    else:
        _work_in_feature(pid, stop_ev, sid, t, branch, open_)
    t = tickets.get(store.load(pid), tid) or t
    store.update(pid, status=before, phase_detail=f"{tid}: {t['status']} after the worker run and QA")
    store.emit(pid, "info", f"{tid}: worker and QA finished, ticket is {t['status']} (on {branch})")


def _work_in_feature(pid: str, stop_ev, sid: str, t: dict, branch: str, open_: bool) -> None:
    tid = t["id"]
    with store.in_feature(pid, sid):
        if not open_:
            store.git_commit(pid, f"save before {tid}")
            clones.refresh(pid, sid)  # an ended feature's branch: bring development in first
        _work(pid, stop_ev, sid, t, f"{tid} (given by you)", branch)
        if not open_:
            delivery.end_feature(pid, branch, f"{tid} (given by you)")


def accepted_scope(p: dict, feature: dict) -> set[str]:
    """The requirements a feature's QA round verifies: feature_plan.scope without those another unfinished feature's
    tickets serve too (held_elsewhere: verified where the last of them finishes), unless they passed before (they must
    not regress)."""
    passed = {r["id"] for r in p["requirements"] if (r.get("result") or {}).get("passed")}
    return scope(p["plan"], feature) - (held_elsewhere(p, feature) - passed)


def send_back(pid: str, stop_ev, sid: str, results: list[dict], blocked: list[str], gates: dict,
              label: str, broken: list[dict] | None = None) -> list[str]:
    """QA of a whole feature (or the hardening round) failed: invalid checks go to the Verifier; every other failure
    goes back to the done tickets that built it (those the reviewer named, else all; where the check says which
    criteria fail, the leaves that own them, each with its own part; priority A, QA's finding as a comment) or
    becomes a bug of feature `sid`, like every exploit in `broken`. Returns the tickets sent back."""
    p = store.load(pid)
    reqs = {r["id"]: r for r in p["requirements"]}
    failing = [r for r in results if not r["passed"] and r.get("outcome") != "NEEDS_REVIEW"]
    disputed = [r for r in failing if (r.get("verdict") or {}).get("check_is_wrong")]
    if disputed:
        acceptance.resolve_disputes(pid, stop_ev, [{"req_id": r["id"], "reason": "Reviewer: "
                                                    + r["verdict"].get("evidence", "")} for r in disputed])
        p = store.load(pid)
    failures = {r["id"]: fixing.fix_instruction(reqs[r["id"]], r, False) for r in failing if r not in disputed}
    failures.update({f"gate:{k}": fixing.gate_instruction(k, gates, False, p) for k in blocked})
    failures.update({exploits.key(x): exploits.instruction(x) for x in broken or []})
    titles = {exploits.key(x): exploits.title(x) for x in broken or []}
    requirements = {r["id"]: [r["id"]] for r in failing}
    concerned = {r["id"]: (r.get("verdict") or {}).get("tickets") or [] for r in failing}
    checks = {r["id"]: r.get("check") for r in failing if r not in disputed}

    def own(rid: str, t: dict) -> str | None:
        """What the requirement's check says about the ticket's own criteria ('' when they pass)."""
        check = checks.get(rid)
        parts = ticket_qa.split(t, check)
        if check is None or parts is None or not t.get("criteria"):
            return None
        return ticket_qa.own_failure(reqs[rid], check, parts[0]) if parts[0] else ""

    out = store.mutate(pid, lambda p: tickets.feature_findings(p, sid, failures, requirements, label,
                                                                config.TICKET_QA_MAX_FAILS,
                                                                config.TICKET_MAX_FAILURES,
                                                                supervise=supervision.enabled(),
                                                                concerned=concerned, titles=titles, own=own))
    if out:
        store.emit(pid, "warn", f"{label}: sent back to the workers with priority A: {', '.join(out)}")
    return out


def _settle(pid: str, sid: str, results: list[dict], gates: dict, label: str) -> list[str]:
    """The feature passed QA: its failed tickets whose requirements (or gate) passed in it are done, so they do not
    stop the feature for the user. Returns them."""
    passed = {r["id"] for r in results if r["passed"]}
    passed |= {f"gate:{k}" for k, g in gates.items()
               if isinstance(g, dict) and g.get("passed") and not g.get("skipped")}
    closed = store.mutate(pid, lambda p: tickets.settle_verified(p, sid, passed, label))
    if closed:
        store.emit(pid, "info", f"Feature {sid}: {', '.join(closed)} done: what "
                                f"{'it was' if len(closed) == 1 else 'they were'} for passes QA, although "
                                f"{'its' if len(closed) == 1 else 'their'} own attempts ran out", feature=sid)
    return closed


def _open_work(pid: str, sid: str, label: str, rounds: int, last: bool) -> bool | None:
    """The feature's requirements pass. True: finished (with FEATURE_ON_FAIL=carry_over even with open tickets).
    False: a ticket is not DONE, so the feature, and everything that builds on it, waits for the user. None: a ticket
    can be worked on again (the user answered meanwhile): another round, unless this was the `last`."""
    p = store.load(pid)
    open_ = tickets.unfinished(p, sid)
    if open_ and config.FEATURE_ON_FAIL != "carry_over":
        _save_feature(pid, sid, rounds=rounds)
        if tickets.ready(p, sid) and not last:
            return None
        runner.phase(pid, "needs_attention",
                     f"Feature {sid}: its requirements pass, but {', '.join(open_)} "
                     f"{'is' if len(open_) == 1 else 'are'} not done. Continue to build the failed tickets again (with "
                     f"a new failure budget), or skip the feature.")
        store.git_commit(pid, f"feature {sid}: open tickets, waiting for you")
        return False
    store.mutate(pid, lambda p: tickets.close_feature(p, sid))
    _save_feature(pid, sid, status="carried" if open_ else "done", rounds=rounds, carried=open_)
    if open_:
        store.emit(pid, "warn", f"{label}: its requirements pass, but {', '.join(open_)} failed: finished "
                                f"with open work (Reopen the feature to build them again)", feature=sid)
    return True


def _judged(pid: str, p: dict, held: set[str], sid: str = "") -> str:
    """What a QA round of the feature judges and what it does with a failure: the code in its workspace, the
    requirements it holds, their locked checks and the plan's commands; whether a failing check is reviewed this
    time (not on its first failure, verify._judge: only the review can say the check is wrong) and where the
    feature's tickets stand (a failure goes back to its owners: once they are FAILED it becomes a bug).
    '' when the code's state cannot be told. Two rounds on the same one differ by nothing but the reviewer's mood."""
    code = treeguard.code_state(store.workspace(pid))
    if not code:
        return ""
    plan = p.get("plan") or {}
    reqs = [(r["id"], r.get("acceptance_criteria"), (r.get("check") or {}).get("command"),
             bool(r.get("fail_streak"))) for r in p["requirements"] if r["id"] in held]
    commands = [plan.get("setup_command"), plan.get("test"), plan.get("run")]
    own = sorted((t["id"], t["status"]) for t in p.get("tickets") or [] if sid and t.get("feature") == sid)
    told = json.dumps([code, reqs, commands, clones.checks_mark(pid), own], sort_keys=True, default=str)
    return hashlib.sha256(told.encode()).hexdigest()


def _building_elsewhere(pid: str, p: dict, sid: str) -> bool:
    """A ticket of the feature waits for one that another feature's lane builds right now: what this feature's
    tickets can do may change without any of them having run."""
    running = runner.lanes_running(pid) - {sid}
    return any((dep := tickets.get(p, d)) is not None and dep["status"] not in ("done", "cancelled")
               and dep.get("feature") in running
               for t in tickets.waiting(p, sid) for d in tickets.inherited_deps(p, t))


def _idle(p: dict, sid: str, failing: list[str]) -> str:
    """Why no ticket of the feature can be worked on, for the user: which wait for what, which failed, which of
    QA's questions wait for an answer."""
    parts = []
    for t in tickets.waiting(p, sid)[:5]:
        deps = [d for d in tickets.inherited_deps(p, t) if (tickets.get(p, d) or {}).get("status") != "done"]
        parts.append(f"{t['id']} waits for {', '.join(deps) or 'its dependencies'}")
    if failed := tickets.needing_rework(p, sid):
        parts.append(f"{', '.join(failed[:8])} failed")
    for rid in failing:
        if (c := clarify.open_for(p, "story", rid)) is not None:
            parts.append(f"{c['id']} on {rid} waits for your answer")
    return "; ".join(parts)


def _ends(pid: str, sid: str, rounds: int, what: list[str], why: str, message: str) -> bool:
    """The feature's QA rounds end without a pass: it is carried over (FEATURE_ON_FAIL=carry_over), or the loop stops
    for the user with `message`. Returns whether the loop may go on."""
    _save_feature(pid, sid, rounds=rounds)
    if config.FEATURE_ON_FAIL == "carry_over":
        store.mutate(pid, partial(carry_over, sid=sid, why=why, failing=what))
        return True
    runner.phase(pid, "needs_attention", message)
    store.git_commit(pid, f"feature {sid}: fails QA, waiting for you")
    return False


def _rounds(pid: str, stop_ev, sid: str, label: str, branch: str = "") -> bool:
    """Work the tickets, then verify the feature (this feature + earlier ones), until it passes or this run's
    round budget is spent. Then either stop the loop for the user (FEATURE_ON_FAIL=stop, the default; continuing
    gives the feature another budget) or carry the feature over. Returns whether the loop may go on.
    A round is not run when nothing was built, merged or written again since the one before it failed: the recipe
    manager's F4 spent four rounds in four minutes on the same code while its tickets waited for a dependency that
    never came, and a feature out of rounds waits for the user."""
    budget = max(1, config.FEATURE_MAX_ITERATIONS)
    branch = branch or feature_branch(_feature(store.load(pid), sid))
    done_before = _feature(store.load(pid), sid).get("rounds") or 0
    seen = ""  # what the round before judged, when it failed
    what: list[str] = []  # what failed in it
    for round_no in range(1, budget + 1):
        p = store.load(pid)
        pipeline.between_iterations(pid, stop_ev, f"before round {round_no} of feature {sid}",
                                    only=scope(p["plan"], _feature(p, sid)))
        p = store.load(pid)
        if stubstory.applies(p, _feature(p, sid)):  # a story whose requirement files changed is designed again
            stubstory.design(pid, stop_ev, _feature(p, sid), label)
        ran = work_tickets(pid, stop_ev, sid, label, branch)
        if stubstory.applies(p, _feature(p, sid)):
            stubstory.refill(pid, stop_ev, sid, label)
        if store.lane(pid):  # verified on top of the features finished meanwhile
            clones.refresh(pid, sid)
            build.remirror(pid, f"bookkeeping after merging {branches.DEV_BRANCH}")
        p = store.load(pid)
        rounds = done_before + round_no
        held = accepted_scope(p, _feature(p, sid))
        state = _judged(pid, p, held, sid)
        if seen and state == seen and not ran and not _building_elsewhere(pid, p, sid):
            idle = _idle(p, sid, [w for w in what if not w.startswith(("gate:", "exploit "))])
            store.emit(pid, "warn", f"{label}: QA round {round_no}/{budget} not run: no ticket was worked on and "
                                    f"neither the code nor a check changed since round {round_no - 1} failed"
                                    + (f" ({idle})" if idle else ""), feature=sid)
            return _ends(pid, sid, rounds - 1, what, "QA fails and no ticket can be worked on",
                         f"Feature {sid} fails QA ({', '.join(what)}) and no ticket of it can be worked on"
                         f"{': ' + idle if idle else ''}. Another round would judge the same code with the same "
                         f"checks, so none is run. Give those tickets what they wait for or add guidance, then "
                         f"continue, or skip the feature.")
        if round_no == 1 and (later := scope(p["plan"], _feature(p, sid)) - held):
            store.emit(pid, "info", f"{label}: {', '.join(sorted(later))} not verified in this feature: tickets of "
                                    f"another unfinished feature serve it too, it is verified where the last of them "
                                    f"finishes", feature=sid)
        results, gates = verify.verify(pid, stop_ev, scope=held, smoke_blocks=False,
                                       later=later_criteria(p["plan"], _feature(p, sid)),
                                       label=f"{sid} r{rounds}")
        failing = [r for r in results if not r["passed"]]
        blocked = [k for k in verify.failing_gates(gates, guidance.effective(p)) if k in FUNCTIONAL_GATES]
        n_pass = len(results) - len(failing)
        store.emit(pid, "iteration", f"{label} · QA round {round_no}/{budget}: {n_pass}/{len(results)} requirements "
                   f"met" + (f" · failing gates: {', '.join(blocked)}" if blocked else ""),
                   passed=n_pass, total=len(results), gates=blocked, feature=sid)
        broken = attack.check(pid, stop_ev) if not failing and not blocked and _feature(p, sid)["requirements"] else []
        if not failing and not blocked and not broken:
            _settle(pid, sid, results, gates, f"{sid} QA round {rounds}")
            ended = _open_work(pid, sid, label, rounds, last=round_no == budget)
            if ended is None:
                seen = ""
                continue
            return ended
        send_back(pid, stop_ev, sid, results, blocked, gates, f"{sid} QA round {rounds}", broken)
        what = [r["id"] for r in failing] + [f"gate:{k}" for k in blocked]
        what += [f"exploit {x['id']}" for x in broken]
        seen = state  # as it was judged: a check revised on the way back is a change
        if round_no == budget:
            return _ends(pid, sid, rounds, what, "out of QA rounds",
                         f"Feature {sid} fails QA after {rounds} round(s): {', '.join(what)}. Add guidance or fix "
                         f"the stories, then continue (another {budget} rounds), or skip the feature.")
        store.mutate(pid, lambda p: p.update(iteration=p["iteration"] + 1))
        _save_feature(pid, sid, rounds=rounds)
    return False


def harden_round(pid: str, stop_ev, results: list[dict], blocked: list[str], gates: dict,
                 broken: list[dict] | None = None) -> None:
    """One hardening round after the last feature: what fails goes back to the tickets of the last feature that
    built it, or becomes a priority-A bug there; workers fix them in a clone of that feature's branch (development
    merged in first), each checked by QA, and the clone is collected into development afterwards."""
    p = store.load(pid)
    last = p["plan"]["features"][-1]
    sid, branch = last["id"], feature_branch(last)
    label = f"Hardening iteration {p['iteration']}"
    send_back(pid, stop_ev, sid, results, blocked, gates, label, broken)
    pipeline.to_development(pid)
    clones.ensure(pid, sid, branch)
    with store.in_feature(pid, sid):
        store.git_commit(pid, f"save before {label}")
        clones.refresh(pid, sid)
        work_tickets(pid, stop_ev, sid, label, branch)
        store.git_commit(pid, f"{label}: tickets worked")
        clones.collect(pid, sid, branch)  # delivered when the hardening ends (pipeline.harden)
    clones.close(pid, sid)
    build.remirror(pid, f"{label}: bookkeeping")
    store.mutate(pid, lambda p: (p.get("lanes") or {}).pop(sid, None))
