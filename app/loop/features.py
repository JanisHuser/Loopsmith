"""The stories of a project, built one after the other in the order they were agreed (plan["features"]: F0 is the
skeleton, then one feature per story).

A story runs as a job in a lane of its own (app/loop/workqueue.py), in a clone and a sandbox of its own
(app/workspace/clones.py), on one branch, loopsmith-ai/feature-<n>/<goal>:
  1. where stubs can be read (Python), the designer writes the story's stubs and the Verifier a locked test for each
     (app/loop/stubstory.py); where they cannot, and for what no stub stands for (the skeleton, a requirement only a
     judge can check), code makes the tickets,
  2. the locked acceptance tests of its requirements are written,
  3. the stubs are filled, a stub after the ones it calls (app/loop/stubfill.py),
  4. workers take the tickets one by one: one commit per run, QA right after (app/loop/ticket_qa.py). PASS: DONE.
     FAIL: the findings are posted on the ticket and it is worked on next,
  5. the gates of the story (app/loop/verify.py): its requirements and those of the stories before, the test suite, the
     run of the app; then the attack (app/loop/attack.py). What fails goes back to the ticket that answers for it or
     becomes a bug, at most FEATURE_MAX_ITERATIONS rounds; a round that would judge what the failed one before it
     judged is not run. What still fails then waits for the user,
  6. it is delivered: merged into development and pushed (app/loop/delivery.py). Then the next story starts.
After the last story the whole project is verified once more (pipeline.after_features).

The rules of the feature plan are in app/project/feature_plan.py, those of the tickets in app/project/tickets.py.
"""
import hashlib
import json
import threading
import time

from ..agents.briefs import existing_code
from ..core import config, guidance, store, swap
from ..project import clarify, exploits, filed, stub_plan, ticket_thread, tickets
from ..project.feature_plan import (FUNCTIONAL_GATES, number, pending, scope, summary, task_instruction)
from ..project.feature_plan import ARCH_ID
from ..workspace import branches, clones, ticketwork, treeguard
from . import (acceptance, attack, build, delivery, fixing, pipeline, runner, stubstory, supervision, ticket_qa,
               verify)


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
    """Begin (or continue) the stories. Called from the loop job; each story runs as a job of its own once it
    ended."""
    def prepare(p: dict) -> None:
        if halted := p.pop("halted", None):  # the user continued after a story stopped for them
            go_on(p, halted, "continued by the user")
    store.mutate(pid, prepare)
    schedule(pid)


def go_on(p: dict, sid: str, why: str) -> None:
    """The user goes on with a story: its failed tickets get a new failure budget, its stubs no step filled climb the
    ladder again."""
    tickets.reopen_failed(p, sid, why)
    stub_plan.again(p.get("stub_plan") or stub_plan.new(), sid)


def _buildable(pid: str, plan: dict) -> list[dict]:
    """The stories left to build. One the user no longer agrees waits; those after it go on."""
    root = store.main_workspace(pid)
    return [s for s in pending(plan) if not s.get(filed.FOLDER) or filed.agreed(root, s[filed.FOLDER])]


def schedule(pid: str) -> str:
    """Launch the next story, one at a time in the order they were agreed; when none is left and none runs, the last
    check of the whole project. Nothing starts while a story waits for the user. Returns the story launched, "" for
    none."""
    with _guard:
        lock = _schedule_locks.setdefault(pid, threading.Lock())
    with lock:
        p = store.load(pid)
        if p.get("halted") or runner.lanes_running(pid):
            return ""
        if todo := _buildable(pid, p["plan"]):
            sid = str(todo[0]["id"])
            _launch(pid, sid)
            store.update(pid, status="building", phase_detail=f"Building {sid}: {todo[0]['goal']}")
            return sid
        if not runner.is_running(pid):
            store.update(pid, built=True, max_iterations=p["iteration"] + config.MAX_ITERATIONS)
            store.emit(pid, "feature", f"Every story is built:\n{summary(p['plan'])}\nVerifying the whole project")
            runner.launch(pid, pipeline.after_features)
        return ""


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
    delivery.take_in(pid)
    clones.ensure(pid, sid, branch)
    _save_feature(pid, sid, branch=branch)
    with store.in_feature(pid, sid):
        build.remirror(pid, f"bookkeeping on {branch}")
        clones.refresh(pid, sid)  # taken up again: the stories built meanwhile
        stubstory.take_up(pid, sid)
        try:
            ok = _run_feature(pid, stop_ev, sid)
        except stubstory.Withdrawn as e:
            ok = _ends(pid, sid, _feature(store.load(pid), sid).get("rounds") or 0, str(e))
    if not ok:
        label = f"Story {sid}"
        store.mutate(pid, lambda p: p.update(halted=sid, status="needs_attention",
                                             phase_detail=(p.get("lanes") or {}).get(sid, {}).get("detail")
                                             or f"{label} fails QA: waiting for you"))
    return ok


def _run_feature(pid: str, stop_ev, sid: str) -> bool:
    """One feature, inside its lane (store.in_feature). False when it failed QA and waits for the user."""
    p = _save_feature(pid, sid, status="active")
    feature = _feature(p, sid)
    label = f"Story {sid}: {feature['goal']}"
    store.emit(pid, "feature", f"{label} started", feature=sid)
    from_stubs = stubstory.applies(p, feature)
    if from_stubs:
        stubstory.design(pid, stop_ev, feature, label)
    stubstory.planned(pid, feature, label)  # the tickets of what no stub stands for
    branch = feature_branch(feature)
    if feature["requirements"]:  # locked before a worker takes the first ticket
        acceptance.ensure_checks(pid, stop_ev, only=set(feature["requirements"]))
    if from_stubs:
        stubstory.fill(pid, stop_ev, sid, label)
    if not _rounds(pid, stop_ev, sid, label, branch):
        return False  # the clone and its branch stay; the next run continues there
    feature = _feature(store.load(pid), sid)
    _mark_done(pid)
    delivery.end_feature(pid, branch, f"Story {sid} {feature['status']}")
    new = [r["title"] for r in store.load(pid)["requirements"] if r["id"] in feature["requirements"]]
    store.emit(pid, "feature", f"{label}: delivered" + (f". New: {'; '.join(new)}" if new else ""), feature=sid)
    return True


def _mark_done(pid: str) -> None:
    """The requirement files of what passed say `done` (project/filed.py). Written where the feature was built, so
    it reaches development with the feature's merge."""
    if marked := filed.done(store.load(pid), store.workspace(pid)):
        store.mutate(pid, lambda p: [r.setdefault("done_at", time.time()) for r in p["requirements"]
                                     if r[filed.FILE] in marked])
        store.emit(pid, "info", f"Done, as their files now say: {', '.join(marked)}")


def feature_branch(feature: dict) -> str:
    """The feature's branch (recorded on the feature once it started)."""
    return feature.get("branch") or branches.feature_branch(number(feature), feature.get("goal", ""))


def work_tickets(pid: str, stop_ev, sid: str, label: str, branch: str) -> int:
    """Workers take the story's tickets one by one until none is ready (the rest is out of
    attempts or waits for the user), each on the story's branch `branch` (checked out in the current workspace) and
    checked by QA before the next one starts. Returns how many ran."""
    store.mutate(pid, lambda p: tickets.requeue_orphans(p, sid))  # a resumed run: nobody works on those any more
    n = 0
    while True:
        stubstory.go_on(pid, stop_ev, sid)
        if (t := store.mutate(pid, lambda p: tickets.take(p, sid, worker(sid)))) is None:
            break
        _work(pid, stop_ev, sid, t, label, branch)
        n += 1
    store.git_commit(pid, f"feature {sid}: tickets worked")
    return n


def _work(pid: str, stop_ev, sid: str, t: dict, label: str, branch: str) -> None:
    """One ticket, holding the builder model's turn (core/swap.py) from its run through its QA, so the next ticket
    follows on the same model."""
    role = f"builder:{t['id']}"
    try:
        with swap.claim(role, config.model_for(role), cancel=stop_ev.is_set):
            _work_ticket(pid, stop_ev, sid, t, label, branch)
    except swap.Cancelled as e:
        raise runner.Stopped() from e


def _work_ticket(pid: str, stop_ev, sid: str, t: dict, label: str, branch: str) -> None:
    """One ticket: the worker builds it on the story's branch `branch` (one commit), QA checks it there. PASS: DONE.
    FAIL: back to the backlog with priority A; the work stays on the branch for the next worker."""
    store.mutate(pid, lambda p: tickets.set_branch(p, t["id"], branch))
    if _qa_was_due(pid, stop_ev, t["id"], label):
        return
    if not supervision.before_work(pid, stop_ev, t["id"]):
        return  # the supervisor's question waits for the user
    res = _worker(pid, stop_ev, sid, t, label)
    cur = tickets.get(store.load(pid), t["id"]) or t
    if cur["status"] == "review":  # unfinished: nothing to check
        _qa(pid, stop_ev, cur, (res.get("report") or {}).get("files_changed") or [])
        # The ticket's QA left its last step (a gate, "review", "dispute"): the lane is back at its tickets until the
        # next one is taken or the story's own QA round starts, so the lane map shows no station it never reached.
        runner.step(pid, "tickets", f"{label} · {t['id']} checked, on to the next ticket")


def _qa_was_due(pid: str, stop_ev, tid: str, label: str) -> bool:
    """A ticket whose worker had finished when a stop came before QA's verdict (tickets.requeue_orphans): QA follows
    now, without another worker run. Whether it was one."""
    if not (tickets.get(store.load(pid), tid) or {}).get("qa_due"):
        return False
    cur = store.mutate(pid, lambda p: tickets.qa_resume(p, tid))
    if cur is None:
        return False
    store.emit(pid, "info", f"{tid}: its worker had finished when the run was stopped: QA follows, without another "
                            f"worker run")
    _qa(pid, stop_ev, cur, sorted(ticketwork.files(store.workspace(pid), {tid})))
    runner.step(pid, "tickets", f"{label} · {tid} checked, on to the next ticket")
    return True


def _qa(pid: str, stop_ev, t: dict, changed: list[str]) -> bool:
    """QA of a finished ticket: DONE (PASS) or back to the backlog (FAIL). Returns whether it passed."""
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
    if passed:
        store.mutate(pid, lambda p: tickets.qa_pass(p, tid, qa_label))
        store.git_commit(pid, f"{tid}: passed QA")
        store.emit(pid, "info", f"{tid} passed QA")
        return True
    t = store.mutate(pid, lambda p: tickets.qa_fail(p, tid, findings, qa_label, config.TICKET_QA_MAX_FAILS,
                                                    max_failures=config.TICKET_MAX_FAILURES,
                                                    supervise=supervision.enabled()))
    store.git_commit(pid, f"{tid}: failed QA")
    store.emit(pid, "warn", f"{tid} failed QA ({len(findings)} finding(s)): "
               + ("FAILED: out of attempts, waits for you" if t["status"] == "failed"
                  else "back to the backlog with priority A"))
    return False


def _instruction(p: dict, sid: str, t: dict) -> str:
    feature = next((s for s in p["plan"]["features"] if s["id"] == sid), None)
    work = ticket_thread.pointer(t)
    if t.get("reopens"):
        work += (f"\n\nTHIS TICKET FAILED QA {t['reopens']} TIME(S). QA's findings are its latest comments (kind "
                 f"\"finding\") in the thread: fix every one of them first, then finish. Your work so far is on "
                 f"this branch: change it with small edits, do not start over.")
    if remark := ticket_thread.latest_remark(t):
        work += (f"\n\nTHE USER REMARKED ON THIS TICKET. It outranks every finding, diagnosis and checkpoint before it "
                 f"in the thread; where they disagree, do what the user says:\n{remark}")
    if diagnosis := ticket_thread.latest_diagnosis(t):
        work += (f"\n\nTHIS TICKET KEPT FAILING FOR THE SAME REASON. A SUPERVISOR FOUND OUT WHY; follow its plan:\n"
                 f"{diagnosis}")
    if cp := ticket_thread.latest_checkpoint(t):
        work += (f"\n\nCHECKPOINT OF THE LAST RUN ON THIS TICKET (its changes are on this branch):\n{cp}\n"
                 f"Continue from its next steps. Do not read again what it already lists unless you need exact lines.")
    if feature and feature["id"] == ARCH_ID and stubstory.on(p) and not existing_code(p):
        work += stubstory.SKELETON
    return task_instruction(p["plan"], feature, work, existing_code(p)) if feature else work


def _start(p: dict, tid: str, role: str) -> dict:
    """IN PROGRESS. The first start records how the gates stood (QA holds the ticket only to the gates it owes)."""
    t = tickets.set_status(p, tid, "in_progress", role)
    t.setdefault("gate_baseline", ticket_qa.gate_baseline(p))
    return t


def _worker(pid: str, stop_ev, sid: str, t: dict, label: str) -> dict:
    """One worker run on ticket `t`."""
    role = f"builder:{t['id']}"
    store.mutate(pid, lambda p: _start(p, t["id"], role))
    runner.phase(pid, "building", f"{label} · {t['id']}: {t['title']}")
    p = store.load(pid)
    cur = tickets.get(p, t["id"]) or t
    feature: dict = next((s for s in p["plan"]["features"] if s["id"] == sid), {})
    res = build.run_builder(pid, stop_ev, role, _instruction(p, sid, cur),
                            focus=t["requirements"] or feature.get("requirements") or None,
                            ref=("ticket", t["id"]))
    if cp := res.get("checkpoint"):  # the next run on this ticket starts from it (_instruction)
        store.mutate(pid, lambda p: ticket_thread.comment(p, t["id"], role, f"Checkpoint:\n{cp}", kind="checkpoint"))
    if (tickets.get(store.load(pid), t["id"]) or {}).get("waiting_on"):
        return res  # the worker asked the user; the ticket stays BLOCKED until the answer
    if res.get("ok"):
        store.mutate(pid, lambda p: tickets.submit(p, t["id"], role, res.get("report")))
    else:
        reason = res["result"] if res.get("no_progress") else res.get("refused") or res["result"]
        store.mutate(pid, lambda p: tickets.retry(p, t["id"], role, reason, config.TASK_MAX_RETRIES,
                                                 config.TICKET_MAX_FAILURES, supervise=supervision.enabled()))
    return res


def work_on(pid: str, stop_ev, tid: str) -> None:
    """A worker builds one ticket the user handed over, outside the story loop, in the story's clone (its lane); QA
    checks it as usual. While the story is still open its work stays on the story's branch; once the story has ended,
    the clone is collected into development (delivered with the next story) and thrown away. The project keeps the
    status it had."""
    p = store.load(pid)
    before = p["status"]
    t = tickets.get(p, tid)
    feature = next((s for s in (p.get("plan") or {}).get("features") or [] if t and s["id"] == t["feature"]), None)
    if t is None or feature is None:
        raise RuntimeError(f"{tid} has no feature in the plan")
    sid, open_ = feature["id"], feature["status"] != "done"
    branch = feature_branch(feature)
    clones.ensure(pid, sid, branch)
    _work_in_feature(pid, stop_ev, sid, t, branch, open_)
    t = tickets.get(store.load(pid), tid) or t
    store.update(pid, status=before, phase_detail=f"{tid}: {t['status']} after the worker run and QA")
    store.emit(pid, "info", f"{tid}: worker and QA finished, ticket is {t['status']} (on {branch})")


def _work_in_feature(pid: str, stop_ev, sid: str, t: dict, branch: str, open_: bool) -> None:
    tid = t["id"]
    with store.in_feature(pid, sid):
        if not open_:
            store.git_commit(pid, f"save before {tid}")
            clones.refresh(pid, sid)  # a done story's branch: bring development in first
        stubstory.take_up(pid, sid)
        _work(pid, stop_ev, sid, t, f"{tid} (given by you)", branch)
        if not open_:
            delivery.end_feature(pid, branch, f"{tid} (given by you)")


def send_back(pid: str, stop_ev, sid: str, results: list[dict], blocked: list[str], gates: dict,
              label: str, broken: list[dict] | None = None) -> list[str]:
    """QA of a whole feature (or the hardening round) failed: invalid checks go to the Verifier; every other failure
    goes back to the done tickets that built it (those the reviewer named, else all; priority A, QA's finding as a
    comment) or becomes a bug of feature `sid`, like every exploit in `broken`. Returns the tickets sent back."""
    p = store.load(pid)
    reqs = {r["id"]: r for r in p["requirements"]}
    failing = [r for r in results if not r["passed"] and r.get("outcome") != "NEEDS_REVIEW"]
    disputed = [r for r in failing if (r.get("verdict") or {}).get("check_is_wrong")]
    if disputed:
        acceptance.resolve_disputes(pid, stop_ev, [{"req_id": r["id"], "reason": "Reviewer: "
                                                    + r["verdict"].get("evidence", "")} for r in disputed])
        p = store.load(pid)
    failures = {r["id"]: fixing.fix_instruction(reqs[r["id"]], r) for r in failing if r not in disputed}
    failures.update({f"gate:{k}": fixing.gate_instruction(k, gates, p) for k in blocked})
    failures.update({exploits.key(x): exploits.instruction(x) for x in broken or []})
    titles = {exploits.key(x): exploits.title(x) for x in broken or []}
    requirements = {r["id"]: [r["id"]] for r in failing}
    concerned = {r["id"]: (r.get("verdict") or {}).get("tickets") or [] for r in failing}
    out = store.mutate(pid, lambda p: tickets.feature_findings(p, sid, failures, requirements, label,
                                                                config.TICKET_QA_MAX_FAILS,
                                                                config.TICKET_MAX_FAILURES,
                                                                supervise=supervision.enabled(),
                                                                concerned=concerned, titles=titles))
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
        store.emit(pid, "info", f"Story {sid}: {', '.join(closed)} done: what "
                                f"{'it was' if len(closed) == 1 else 'they were'} for passes QA, although "
                                f"{'its' if len(closed) == 1 else 'their'} own attempts ran out", feature=sid)
    return closed


def _open_work(pid: str, sid: str, label: str, rounds: int, last: bool) -> bool | None:
    """The story's requirements pass. True: finished. False: a ticket is not DONE, so the story, and every one after
    it, waits for the user. None: a ticket can be worked on again (the user answered meanwhile): another round,
    unless this was the `last`."""
    p = store.load(pid)
    open_ = tickets.unfinished(p, sid)
    if open_:
        _save_feature(pid, sid, rounds=rounds)
        if tickets.ready(p, sid) and not last:
            return None
        runner.phase(pid, "needs_attention",
                     f"Story {sid}: its requirements pass, but {', '.join(open_)} "
                     f"{'is' if len(open_) == 1 else 'are'} not done. Continue to build the failed tickets again (with "
                     f"a new failure budget), or skip the story.")
        store.git_commit(pid, f"feature {sid}: open tickets, waiting for you")
        return False
    store.mutate(pid, lambda p: tickets.close_feature(p, sid))
    _save_feature(pid, sid, status="done", rounds=rounds)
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


def _idle(p: dict, sid: str, failing: list[str]) -> str:
    """Why no ticket of the feature can be worked on, for the user: which wait for what, which failed, which of
    QA's questions wait for an answer."""
    parts = []
    parts += [f"{t['id']} waits for your answer" for t in tickets.for_feature(p, sid) if t["status"] == "blocked"][:5]
    if failed := tickets.needing_rework(p, sid):
        parts.append(f"{', '.join(failed[:8])} failed")
    for rid in failing:
        if (c := clarify.open_for(p, "story", rid)) is not None:
            parts.append(f"{c['id']} on {rid} waits for your answer")
    return "; ".join(parts)


def _ends(pid: str, sid: str, rounds: int, message: str) -> bool:
    """The story's rounds end without a pass: the loop stops for the user with `message`. False, always."""
    _save_feature(pid, sid, rounds=rounds)
    runner.phase(pid, "needs_attention", message)
    store.git_commit(pid, f"feature {sid}: fails QA, waiting for you")
    return False


def _rounds(pid: str, stop_ev, sid: str, label: str, branch: str = "") -> bool:
    """Work the tickets, then verify the feature (this feature + earlier ones), until it passes or this run's
    round budget is spent. Then the loop stops for the user; continuing gives the story another budget. Returns
    whether the loop may go on.
    A round is not run when nothing was built, merged or written again since the one before it failed: the recipe
    manager's F4 spent four rounds in four minutes on the same code while its tickets waited for a dependency that
    never came, and a feature out of rounds waits for the user."""
    budget = max(1, config.FEATURE_MAX_ITERATIONS)
    branch = branch or feature_branch(_feature(store.load(pid), sid))
    done_before = _feature(store.load(pid), sid).get("rounds") or 0
    seen = ""  # what the round before judged, when it failed
    what: list[str] = []  # what failed in it
    for round_no in range(1, budget + 1):
        stubstory.go_on(pid, stop_ev, sid)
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
        held = scope(p["plan"], _feature(p, sid))
        state = _judged(pid, p, held, sid)
        if seen and state == seen and not ran:
            idle = _idle(p, sid, [w for w in what if not w.startswith(("gate:", "exploit "))])
            store.emit(pid, "warn", f"{label}: QA round {round_no}/{budget} not run: no ticket was worked on and "
                                    f"neither the code nor a check changed since round {round_no - 1} failed"
                                    + (f" ({idle})" if idle else ""), feature=sid)
            return _ends(pid, sid, rounds - 1,
                         f"Story {sid} fails QA ({', '.join(what)}) and no ticket of it can be worked on"
                         f"{': ' + idle if idle else ''}. Another round would judge the same code with the same "
                         f"checks, so none is run. Give those tickets what they wait for or add guidance, then "
                         f"continue, or skip the story.")
        results, gates = verify.verify(pid, stop_ev, scope=held, smoke_blocks=False,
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
            return _ends(pid, sid, rounds,
                         f"Story {sid} fails QA after {rounds} round(s): {', '.join(what)}. Add guidance or fix "
                         f"the requirements, then continue (another {budget} rounds), or skip the story.")
        store.mutate(pid, lambda p: p.update(iteration=p["iteration"] + 1))
        _save_feature(pid, sid, rounds=rounds)
    return False


def harden_round(pid: str, stop_ev, results: list[dict], blocked: list[str], gates: dict,
                 broken: list[dict] | None = None) -> None:
    """One hardening round after the last feature: what fails goes back to the tickets of the last feature that
    built it, or becomes a priority-A bug there; workers fix them in a clone of that feature's branch (development
    merged in first), each checked by QA, and the clone is collected into development afterwards."""
    p = store.load(pid)
    last = next(s for s in reversed(p["plan"]["features"]) if s["status"] == "done")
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
