"""Feature-based build: F0 builds the skeleton of the whole system, then the features are built one at a time, in
the order the plan gives (a feature comes after the features it needs).

F0 builds the walking skeleton of the complete system from the contract (layout, interfaces, wiring, test harness,
run commands). Each feature F1..Fn then, on top of it, on branch loopsmith-ai/feature-<n>/<goal>:
  1. writes the acceptance checks for its own requirements (against the real architecture),
  2. the Scrum Master plans it into tickets (only direct dependencies linked),
  3. a worker takes the next READY ticket (all dependencies DONE, priority A first) and builds it on the feature's
     branch: one branch per feature, every ticket is a commit on it ("<ticket id>: <title>"). QA checks it right
     away (app/loop/ticket_qa.py); meanwhile no other ticket of the feature is started. PASS: the ticket is DONE.
     FAIL: QA's findings are posted on the ticket and it goes back to the backlog with priority A (so it is fixed
     next, on top of its own work). Then the next ticket,
  4. once no ticket can be started, QA verifies the feature as a whole (its requirements and those of earlier
     features); what fails goes back to the tickets that built it (priority A) or becomes a bug, and the workers go
     on. At most FEATURE_MAX_ITERATIONS such rounds; what still fails is carried over or stops the loop,
  5. when it ends (done or carried over), is merged into development and delivered to the remote
     (app/loop/delivery.py). Nothing else reaches the remote.
After the last feature the whole-project loop runs as hardening: what fails there becomes priority-A bugs that the
workers fix the same way. There is no separate fixer: every change is a worker's ticket, checked by QA.

The rules of the feature plan (normalize, assign_new, scope, ...) are in app/project/feature_plan.py; the ticket
rules in app/project/tickets.py. This module drives the features (kept as plan["features"] in the data).
"""
from ..agents import scrum_master
from ..agents.briefs import existing_code
from ..core import config, guidance, store
from ..project import tickets
from ..project.feature_plan import (FUNCTIONAL_GATES, assign_new, carry_over, number, pending, scope, summary,
                                   task_instruction)
from ..workspace import branches
from . import acceptance, build, delivery, fixing, pipeline, runner, ticket_qa, verify

WORKER = "worker-1"


def _save_feature(pid: str, sid: str, **fields) -> dict:
    p = store.load(pid)
    for s in p["plan"]["features"]:
        if s["id"] == sid:
            s.update(fields)
    store.save(p)
    return p


def _feature(p: dict, sid: str) -> dict:
    return next(s for s in p["plan"]["features"] if s["id"] == sid)


def run(pid: str, stop_ev) -> bool:
    """Build every feature that is not finished yet, then hand over to the hardening loop. False when a feature
    failed QA and the loop stopped for the user (FEATURE_ON_FAIL=stop)."""
    p = store.load(pid)
    before = len(p["plan"]["features"])
    assign_new(p["plan"], [r["id"] for r in p["requirements"]], p.get("stories") or [])
    if len(p["plan"]["features"]) > before:
        store.save(p)
    ran: set[str] = set()
    while (todo := [x for x in pending(store.load(pid)["plan"]) if x["id"] not in ran]):  # re-read: changes may add
        ran.add(todo[0]["id"])                                                          # features on the way
        pipeline.between_iterations(pid, stop_ev, f"before feature {todo[0]['id']}")
        if not _run_feature(pid, stop_ev, todo[0]["id"]):
            return False
    p = store.load(pid)
    store.update(pid, built=True, max_iterations=p["iteration"] + config.MAX_ITERATIONS)
    store.emit(pid, "feature", f"Features finished:\n{summary(p['plan'])}\nHardening: verifying the whole project")
    return True


def _run_feature(pid: str, stop_ev, sid: str) -> bool:
    """One feature. False when it failed QA and the loop stops for the user."""
    p = _save_feature(pid, sid, status="active")
    feature = _feature(p, sid)
    label = f"Feature {sid}: {feature['goal']}"
    store.emit(pid, "feature", f"{label} started", feature=sid)
    if feature["requirements"]:
        acceptance.ensure_checks(pid, stop_ev, only=set(feature["requirements"]))
    branch = _plan(pid, stop_ev, feature, label)
    if not _rounds(pid, stop_ev, sid, label, branch):
        return False  # the feature branch stays open; the next run continues it
    feature = _feature(store.load(pid), sid)
    delivery.end_feature(pid, branch, f"Feature {sid} {feature['status']}")
    store.emit(pid, "feature", f"{label}: {feature['status']}"
               + (f" · carried over: {', '.join(feature['carried'])}" if feature["carried"] else ""), feature=sid)
    return True


def feature_branch(feature: dict) -> str:
    """The feature's branch (recorded on the feature once it started)."""
    return feature.get("branch") or branches.feature_branch(number(feature), feature.get("goal", ""))


def _plan(pid: str, stop_ev, feature: dict, label: str) -> str:
    """Feature planning (Scrum Master) when it has no tickets yet. Returns the feature branch, checked out."""
    sid = feature["id"]
    p = store.load(pid)
    if not tickets.for_feature(p, sid):
        runner.phase(pid, "planning", f"{label} · planning")
        runner.step(pid, "feature_planning", f"Scrum Master: planning feature {sid} into tickets")
        scrum_master.plan_feature(pid, stop_ev, feature, runner.meter(p))
        if stop_ev.is_set():
            raise runner.Stopped()
    name = build.enter(pid, feature_branch(feature))
    _save_feature(pid, sid, branch=name)
    return name


def work_tickets(pid: str, stop_ev, sid: str, label: str, branch: str, merge: bool = False) -> int:
    """Workers take the feature's tickets one by one until none can be started (dependencies not DONE, out of
    retries, waiting for the user), each on the feature's branch `branch` and checked by QA before the next one
    starts. merge: the feature has ended, so a ticket that passes QA reaches development (see _work). Returns how
    many ran."""
    _mutate(pid, lambda p: tickets.requeue_orphans(p, sid))  # a resumed run: nobody works on those any more
    n = 0
    while (t := _mutate(pid, lambda p: tickets.take(p, sid, WORKER))) is not None:
        _work(pid, stop_ev, sid, t, label, branch, merge)
        n += 1
    p = store.load(pid)
    for task in p["plan"]["tasks"]:
        if task.get("feature") == sid and all(t["status"] == "done" for t in tickets.for_feature(p, sid)):
            task["done"] = True
    if waiting := tickets.waiting(p, sid):
        store.emit(pid, "info", f"{label}: {len(waiting)} ticket(s) wait for their dependencies: "
                   + ", ".join(f"{t['id']} (after {', '.join(tickets.inherited_deps(p, t))})" for t in waiting))
    store.save(p)
    store.git_commit(pid, f"feature {sid}: tickets worked")
    return n


def _work(pid: str, stop_ev, sid: str, t: dict, label: str, branch: str, merge: bool = False) -> None:
    """One ticket: the worker builds it on its feature's branch `branch` (one commit), QA checks it there. PASS:
    DONE. FAIL: back to the backlog with priority A; the work stays on the branch for the next worker.
    Inside the running feature `branch` is checked out already. Otherwise (hardening, a ticket handed over by the
    user) it is opened off development, which brings it up to date, and left again afterwards; with merge (the
    feature has ended) a ticket that passed QA is merged into development."""
    ws = store.workspace(pid)
    back = branches.current_branch(ws) or branches.DEV_BRANCH
    if back != branch:
        build.enter(pid, branch)
    _adopt_ticket_branch(pid, t["id"], branch)
    res = _worker(pid, stop_ev, sid, t, label)
    cur = tickets.get(store.load(pid), t["id"]) or t
    passed = cur["status"] == "review" and \
        _qa(pid, stop_ev, cur, (res.get("report") or {}).get("files_changed") or [])  # unfinished: nothing to check
    if back == branch:
        return
    if passed and merge:
        build.leave(pid, branch)
        store.emit(pid, "info", f"{t['id']} passed QA: merged {branch} into {branches.DEV_BRANCH}")
    else:
        build.switch(pid, back)


def _adopt_ticket_branch(pid: str, tid: str, branch: str) -> None:
    """Link the ticket to its feature's branch. A ticket from before (it had a branch of its own) brings the work
    on that branch along: merged into the feature branch, which is checked out."""
    old = (tickets.get(store.load(pid), tid) or {}).get("branch") or ""
    ws = store.workspace(pid)
    legacy = old != branch and branches.is_ticket(old) and branches.exists(ws, old)
    if legacy and not branches.merged(ws, old, branch):
        branches.finish(ws, old, branch)
        build.remirror(pid, f"{tid}: work from {old} moved onto {branch}")
    _mutate(pid, lambda p: tickets.set_branch(p, tid, branch))


def _qa(pid: str, stop_ev, t: dict, changed: list[str]) -> bool:
    """QA of a finished ticket: DONE (PASS) or back to the backlog (FAIL). Returns whether it passed."""
    tid = t["id"]
    _mutate(pid, lambda p: tickets.qa_start(p, tid))
    runner.phase(pid, "verifying", f"QA of {tid}: {t['title']}")
    passed, findings = ticket_qa.check(pid, stop_ev, tid, changed)
    qa_label = f"QA of {tid}"
    if passed:
        _mutate(pid, lambda p: tickets.qa_pass(p, tid, qa_label))
        store.git_commit(pid, f"{tid}: passed QA")
        store.emit(pid, "info", f"{tid} passed QA")
        return True
    t = _mutate(pid, lambda p: tickets.qa_fail(p, tid, findings, qa_label, config.TICKET_QA_MAX_FAILS))
    store.git_commit(pid, f"{tid}: failed QA")
    store.emit(pid, "warn", f"{tid} failed QA ({len(findings)} finding(s)): "
               + ("FAILED after too many QA failures" if t["status"] == "failed"
                  else "back to the backlog with priority A"))
    return False


def _instruction(p: dict, sid: str, t: dict) -> str:
    feature = next((s for s in p["plan"]["features"] if s["id"] == sid), None)
    work = tickets.pointer(t)
    if t.get("reopens"):
        work += (f"\n\nTHIS TICKET FAILED QA {t['reopens']} TIME(S). QA's findings are its latest comments (kind "
                 f"\"finding\") in the thread: fix every one of them first, then finish. Your work so far is on "
                 f"this branch: change it with small edits, do not start over.")
    return task_instruction(p["plan"], feature, work, existing_code(p)) if feature else work


def _start(p: dict, tid: str, role: str) -> dict:
    """IN PROGRESS. The first start records how the gates stood (QA holds the ticket only to the gates it owes)."""
    t = tickets.set_status(p, tid, "in_progress", role)
    t.setdefault("gate_baseline", ticket_qa.gate_baseline(p))
    return t


def _worker(pid: str, stop_ev, sid: str, t: dict, label: str) -> dict:
    role = f"builder:{t['id']}"
    _mutate(pid, lambda p: _start(p, t["id"], role))
    runner.phase(pid, "building", f"{label} · {t['id']}: {t['title']}")
    p = store.load(pid)
    cur = tickets.get(p, t["id"]) or t
    feature: dict = next((s for s in p["plan"]["features"] if s["id"] == sid), {})
    res = build.run_builder(pid, stop_ev, role, _instruction(p, sid, cur),
                            focus=t["requirements"] or feature.get("requirements") or None, squash=True,
                            ref=("ticket", t["id"]))
    if (tickets.get(store.load(pid), t["id"]) or {}).get("waiting_on"):
        return res  # the worker asked the user; the ticket stays BLOCKED until the answer
    if res.get("ok"):
        _mutate(pid, lambda p: tickets.submit(p, t["id"], role, res.get("report")))
    else:
        _mutate(pid, lambda p: tickets.retry(p, t["id"], role, res["result"][:200], config.TASK_MAX_RETRIES))
    return res


def work_on(pid: str, stop_ev, tid: str) -> None:
    """A worker builds one ticket the user handed over, outside the feature loop, on its feature's branch; QA checks
    it as usual. While the feature is still open its work stays there; once the feature has ended a ticket that
    passed QA is merged into development (delivered with the next feature). The project keeps the status it had."""
    p = store.load(pid)
    before = p["status"]
    t = tickets.get(p, tid)
    feature = next((s for s in (p.get("plan") or {}).get("features") or [] if t and s["id"] == t["feature"]), None)
    if t is None or feature is None:
        raise RuntimeError(f"{tid} has no feature in the plan")
    open_ = feature["status"] == "active"
    branch = feature_branch(feature)
    _work(pid, stop_ev, feature["id"], t, f"{tid} (given by you)", branch, merge=not open_)
    t = tickets.get(store.load(pid), tid) or t
    store.update(pid, status=before, phase_detail=f"{tid}: {t['status']} after the worker run and QA")
    store.emit(pid, "info", f"{tid}: worker and QA finished, ticket is {t['status']} (on {branch})")


def _mutate(pid: str, fn):
    """Load, change and save the project in one step; returns what fn returned."""
    p = store.load(pid)
    out = fn(p)
    store.save(p)
    return out


def send_back(pid: str, stop_ev, sid: str, results: list[dict], blocked: list[str], gates: dict,
              label: str) -> list[str]:
    """QA of a whole feature (or the hardening round) failed: invalid checks go to the Verifier; every other failure
    goes back to the done tickets that built it (priority A, QA's finding as a comment) or becomes a bug of
    feature `sid`. Returns the tickets sent back."""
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
    requirements = {r["id"]: [r["id"]] for r in failing}
    out = tickets.feature_findings(p, sid, failures, requirements, label, config.TICKET_QA_MAX_FAILS)
    store.save(p)
    if out:
        store.emit(pid, "warn", f"{label}: sent back to the workers with priority A: {', '.join(out)}")
    return out


def _rounds(pid: str, stop_ev, sid: str, label: str, branch: str = "") -> bool:
    """Work the tickets, then verify the feature (this feature + earlier ones), until it passes or this run's
    round budget is spent. Then either stop the loop for the user (FEATURE_ON_FAIL=stop, the default; continuing
    gives the feature another budget) or carry the feature over. Returns whether the loop may go on."""
    budget = max(1, config.FEATURE_MAX_ITERATIONS)
    branch = branch or feature_branch(_feature(store.load(pid), sid))
    done_before = _feature(store.load(pid), sid).get("rounds") or 0
    for round_no in range(1, budget + 1):
        p = store.load(pid)
        pipeline.between_iterations(pid, stop_ev, f"before round {round_no} of feature {sid}",
                                    only=scope(p["plan"], _feature(p, sid)))
        work_tickets(pid, stop_ev, sid, label, branch)
        p = store.load(pid)
        rounds = done_before + round_no
        results, gates = verify.verify(pid, stop_ev, scope=scope(p["plan"], _feature(p, sid)), smoke_blocks=False,
                                       label=f"{sid} r{rounds}")
        failing = [r for r in results if not r["passed"]]
        blocked = [k for k in verify.failing_gates(gates, guidance.effective(p)) if k in FUNCTIONAL_GATES]
        n_pass = len(results) - len(failing)
        store.emit(pid, "iteration", f"{label} · QA round {round_no}/{budget}: {n_pass}/{len(results)} requirements "
                   f"met" + (f" · failing gates: {', '.join(blocked)}" if blocked else ""),
                   passed=n_pass, total=len(results), gates=blocked, feature=sid)
        if not failing and not blocked:
            _mutate(pid, lambda p: tickets.close_feature(p, sid))
            _save_feature(pid, sid, status="done", rounds=rounds, carried=[])
            return True
        send_back(pid, stop_ev, sid, results, blocked, gates, f"{sid} QA round {rounds}")
        what = [r["id"] for r in failing] + [f"gate:{k}" for k in blocked]
        if round_no == budget:
            _save_feature(pid, sid, rounds=rounds)
            if config.FEATURE_ON_FAIL == "carry_over":
                _mutate(pid, lambda p, failed=what: carry_over(p, sid, "out of QA rounds", failed))
                return True
            runner.phase(pid, "needs_attention",
                         f"Feature {sid} fails QA after {rounds} round(s): {', '.join(what)}. Add guidance or fix "
                         f"the stories, then continue (another {budget} rounds), or skip the feature.")
            store.git_commit(pid, f"feature {sid}: fails QA, waiting for you")
            return False
        store.update(pid, iteration=p["iteration"] + 1)
        _save_feature(pid, sid, rounds=rounds)
    return False


def harden_round(pid: str, stop_ev, results: list[dict], blocked: list[str], gates: dict) -> None:
    """One hardening round after the last feature: what fails goes back to the tickets of the last feature that
    built it, or becomes a priority-A bug there; workers fix them on that feature's branch, each checked by QA and
    merged into development once it passed."""
    p = store.load(pid)
    last = p["plan"]["features"][-1]
    label = f"Hardening iteration {p['iteration']}"
    send_back(pid, stop_ev, last["id"], results, blocked, gates, label)
    pipeline.to_development(pid)
    work_tickets(pid, stop_ev, last["id"], label, feature_branch(last), merge=True)
