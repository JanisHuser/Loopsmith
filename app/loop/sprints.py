"""Scrum-like build: one architecture sprint for the whole system, then one sprint per feature.

S0 builds the walking skeleton of the complete system from the contract (layout, interfaces, wiring, test
harness, run commands). Each feature sprint S1..Sn then, on top of it:
  1. writes the acceptance checks for its own requirements (against the real architecture),
  2. builds its tasks on branch sprint-<n> and merges that into development,
  3. verifies its requirements plus those of earlier sprints (regressions) and runs fix iterations,
     at most SPRINT_MAX_ITERATIONS verification rounds; what still fails is carried over.
After the last sprint the normal whole-project loop runs as hardening (all requirements, all gates).

Work inside a sprint runs through the ticket pool (app/project/tickets.py): the Scrum Master agent
(app/agents/scrum_master.py) plans the sprint into tickets, builders take them one at a time (one commit each),
QA reopens the tickets of every failing requirement (a failure no ticket owns, such as a gate, becomes a bug),
fixers work on those, and what is not done when the sprint ends is failed.

The rules of the sprint plan (normalize, assign_new, scope, ...) are in app/project/sprint_plan.py; this module
drives the sprints.
"""
from ..agents import scrum_master
from ..core import config, guidance, store
from ..project import tickets
from ..project.sprint_plan import (FUNCTIONAL_GATES, assign_new, carry_over, number, pending, scope, summary,
                                   task_instruction)
from ..workspace import branches
from . import acceptance, build, fixing, pipeline, runner, verify


def _save_sprint(pid: str, sid: str, **fields) -> dict:
    p = store.load(pid)
    for s in p["plan"]["sprints"]:
        if s["id"] == sid:
            s.update(fields)
    store.save(p)
    return p


def run(pid: str, stop_ev) -> bool:
    """Run every sprint that is not finished yet, then hand over to the hardening loop. False when a sprint failed
    QA and the loop stopped for the user (SPRINT_ON_FAIL=stop)."""
    p = store.load(pid)
    before = len(p["plan"]["sprints"])
    assign_new(p["plan"], [r["id"] for r in p["requirements"]], p.get("stories") or [])
    if len(p["plan"]["sprints"]) > before:
        store.save(p)
    ran: set[str] = set()
    while (todo := [x for x in pending(store.load(pid)["plan"]) if x["id"] not in ran]):  # re-read: changes may add
        ran.add(todo[0]["id"])                                                          # sprints on the way
        pipeline.between_iterations(pid, stop_ev, f"before sprint {todo[0]['id']}")
        if not _run_sprint(pid, stop_ev, todo[0]["id"]):
            return False
    p = store.load(pid)
    store.update(pid, built=True, max_iterations=p["iteration"] + config.MAX_ITERATIONS)
    store.emit(pid, "sprint", f"Sprints finished:\n{summary(p['plan'])}\nHardening: verifying the whole project")
    return True


def _run_sprint(pid: str, stop_ev, sid: str) -> bool:
    """One sprint. False when it failed QA and the loop stops for the user."""
    p = _save_sprint(pid, sid, status="active")
    sprint = next(s for s in p["plan"]["sprints"] if s["id"] == sid)
    label = f"Sprint {sid}: {sprint['goal']}"
    store.emit(pid, "sprint", f"{label} started", sprint=sid)
    if sprint["requirements"]:
        acceptance.ensure_checks(pid, stop_ev, only=set(sprint["requirements"]))
    _build(pid, stop_ev, sprint, label)
    if not _verify_fix(pid, stop_ev, sid, label):
        return False
    p = store.load(pid)
    sprint = next(s for s in p["plan"]["sprints"] if s["id"] == sid)
    store.git_commit(pid, f"sprint {sid} {sprint['status']}")
    store.emit(pid, "sprint", f"{label}: {sprint['status']}"
               + (f" · carried over: {', '.join(sprint['carried'])}" if sprint["carried"] else ""), sprint=sid)
    return True


def _build(pid: str, stop_ev, sprint: dict, label: str) -> None:
    """Sprint planning (Scrum Master), then builders take the sprint's tickets one by one on sprint-<n>."""
    sid = sprint["id"]
    p = store.load(pid)
    if not tickets.for_sprint(p, sid):
        runner.phase(pid, "planning", f"{label} · sprint planning")
        runner.step(pid, "sprint_planning", f"Scrum Master: planning sprint {sid} into tickets")
        scrum_master.plan_sprint(pid, stop_ev, sprint, runner.meter(p))
        if stop_ev.is_set():
            raise runner.Stopped()
    ws = store.workspace(pid)
    store.git_commit(pid, f"sprint {sid} planned", push=False)
    name = branches.start(ws, branches.sprint_branch(number(sprint)))
    _mutate(pid, lambda p: tickets.requeue_orphans(p, sid))  # a resumed run: nobody works on those any more
    while (t := _mutate(pid, lambda p: tickets.take(p, sid, "worker-1"))) is not None:
        _work(pid, stop_ev, sprint, t, label)
    p = store.load(pid)
    for task in p["plan"]["tasks"]:
        if task.get("sprint") == sid:
            task["done"] = True
    tickets.to_qa(p, sid)
    store.save(p)
    store.git_commit(pid, f"sprint {sid}: bookkeeping", push=False)
    branches.finish(ws, name)
    store.emit(pid, "info", f"{label}: merged {name} into {branches.DEV_BRANCH}")


def _work(pid: str, stop_ev, sprint: dict, t: dict, label: str) -> None:
    """One worker run on one ticket: IN_PROGRESS, then REVIEW (submitted) or back to READY / FAILED."""
    role = f"builder:{t['id']}"
    _mutate(pid, lambda p: tickets.set_status(p, t["id"], "in_progress", role))
    runner.phase(pid, "building", f"{label} · {t['id']}: {t['title']}")
    p = store.load(pid)
    work = tickets.pointer(tickets.get(p, t["id"]) or t)
    res = build.run_builder(pid, stop_ev, role, task_instruction(p["plan"], sprint, work),
                          focus=t["requirements"] or sprint["requirements"] or None, squash=True,
                          ref=("ticket", t["id"]))
    if (tickets.get(store.load(pid), t["id"]) or {}).get("waiting_on"):
        return  # the worker asked the user; the ticket stays BLOCKED until the answer
    if res.get("ok"):
        _mutate(pid, lambda p: tickets.submit(p, t["id"], role, res.get("report")))
    else:
        _mutate(pid, lambda p: tickets.retry(p, t["id"], role, res["result"][:200], config.TASK_MAX_RETRIES))


def work_on(pid: str, stop_ev, tid: str) -> None:
    """A worker builds one ticket the user handed over, outside the sprint loop, on its own branch `ticket-<id>`
    that is merged into the development branch. The ticket ends in REVIEW (QA verifies it when its sprint is
    verified) or back in READY / FAILED; the project keeps the status it had."""
    p = store.load(pid)
    before = p["status"]
    t = tickets.get(p, tid)
    sprint = next((s for s in (p.get("plan") or {}).get("sprints") or [] if t and s["id"] == t["sprint"]), None)
    if t is None or sprint is None:
        raise RuntimeError(f"{tid} has no sprint in the plan")
    ws = store.workspace(pid)
    store.git_commit(pid, f"before {tid}", push=False)
    name = branches.start(ws, f"ticket-{tid.lower()}")
    _work(pid, stop_ev, sprint, t, f"{tid} (given by you)")
    store.git_commit(pid, f"{tid}: bookkeeping", push=False)
    branches.finish(ws, name)
    t = tickets.get(store.load(pid), tid) or t
    store.update(pid, status=before, phase_detail=f"{tid}: {t['status']} after the worker run")
    store.emit(pid, "info", f"{tid}: worker finished, ticket is {t['status']}; merged {name} into "
               f"{branches.DEV_BRANCH}")


def _mutate(pid: str, fn):
    """Load, change and save the project in one step; returns what fn returned."""
    p = store.load(pid)
    out = fn(p)
    store.save(p)
    return out


def _qa(pid: str, sid: str, results: list[dict], blocked: list[str], gates: dict, stalled: bool,
        round_no: int) -> None:
    """QA verdicts per story after a verification round: PASS -> DONE; FAIL -> the tickets that own the story are
    REOPENED with the finding. A failure no ticket of the sprint owns (a gate, an earlier sprint's story) becomes a
    bug ticket. Bugs whose failure is gone are DONE."""
    p = store.load(pid)
    failing = [r for r in results if not r["passed"]]  # FAIL and NEEDS_REVIEW (no fix work for the latter)
    failed = {r["id"] for r in failing} | {f"gate:{k}" for k in blocked}
    items = fixing.fix_items(p, failing, blocked, gates, stalled)
    details = {r["id"]: f"{r['id']} needs review: it could not be verified automatically" for r in failing}
    details.update({item["key"]: item["instruction"] for item in items})
    tickets.apply_qa(p, sid, {r["id"] for r in results if r["passed"]}, failed, not blocked, round_no, details)
    for item in items:
        if any(t["status"] == "reopened" for t in tickets.owners(p, sid, item["key"])):
            continue  # the failing ticket itself goes back; no new ticket
        what = item["key"].replace("gate:", "the ") + (" gate" if item["key"].startswith("gate:") else "")
        tickets.file_bug(p, sid, item["key"], f"{what} fails QA", item["instruction"], item["requirements"],
                         round_no)
    store.save(p)


def _fix_targets(p: dict, sid: str, key: str) -> list[dict]:
    """The tickets a fix for failure `key` works on: its reopened owners (most recent last), else its bug."""
    out = [t for t in tickets.owners(p, sid, key) if t["status"] in ("reopened", "in_progress")]  # creation order
    if out:
        return out
    return [t for t in tickets.for_sprint(p, sid) if t["type"] == "bug" and t["key"] == key][:1]


def _fix_hook(pid: str, sid: str):
    """Fix agents work on the ticket of their failure (the reopened owners, or the bug): in progress while fixing,
    back to QA when committed. The fixer sees the ticket (with its comments) and can answer on it."""
    def on_item(item: dict, phase: str, res: dict | None = None) -> str:
        p = store.load(pid)
        targets = _fix_targets(p, sid, item["key"])
        if not targets:
            return ""
        lead = targets[-1]
        if phase == "start":
            for t in targets:
                if t["status"] != "in_progress":
                    tickets.set_status(p, t["id"], "assigned", item["role"])
                    tickets.set_status(p, t["id"], "in_progress", item["role"])
            item["ref"] = ("ticket", lead["id"])
        else:
            for t in targets:
                tickets.set_status(p, t["id"], "qa", item["role"], "fix committed; QA verifies it next round")
            tickets.attach_report(p, lead["id"], item["role"], (res or {}).get("report"))
        store.save(p)
        others = [t["id"] for t in targets[:-1]]
        head = tickets.pointer(lead) + (f"\n(also fixes {', '.join(others)})" if others else "")
        return head + "\n\n" if phase == "start" else ""
    return on_item


def _verify_fix(pid: str, stop_ev, sid: str, label: str) -> bool:
    """Verify (this sprint + earlier ones) and fix until it passes or this run's round budget is spent. Then either
    stop the loop for the user (SPRINT_ON_FAIL=stop, the default; continuing gives the sprint another budget) or carry
    the sprint over. Returns whether the loop may go on."""
    budget = max(1, config.SPRINT_MAX_ITERATIONS)
    done_before = next(x for x in store.load(pid)["plan"]["sprints"] if x["id"] == sid).get("rounds") or 0
    best, stalled = -1, False
    for round_no in range(1, budget + 1):
        p = store.load(pid)
        sprint = next(s for s in p["plan"]["sprints"] if s["id"] == sid)
        if pipeline.between_iterations(pid, stop_ev, f"before QA round {round_no} of sprint {sid}",
                                 only=scope(p["plan"], sprint)):
            p = store.load(pid)
            sprint = next(s for s in p["plan"]["sprints"] if s["id"] == sid)
        results, gates = verify.verify(pid, stop_ev, scope=scope(p["plan"], sprint), smoke_blocks=False,
                                    label=f"{sid} r{done_before + round_no}")
        failing = [r for r in results if not r["passed"]]
        blocked = [k for k in verify.failing_gates(gates, guidance.effective(p)) if k in FUNCTIONAL_GATES]
        n_pass = len(results) - len(failing)
        rounds = done_before + round_no
        store.emit(pid, "iteration", f"{label} · round {round_no}/{budget}: {n_pass}/{len(results)} requirements met"
                   + (f" · failing gates: {', '.join(blocked)}" if blocked else ""),
                   passed=n_pass, total=len(results), gates=blocked, sprint=sid)
        score = n_pass + sum(1 for k in FUNCTIONAL_GATES if k not in blocked)
        stalled, best = score <= best, max(best, score)
        _qa(pid, sid, results, blocked, gates, stalled, rounds)
        if not failing and not blocked:
            _mutate(pid, lambda p: tickets.close_sprint(p, sid))
            _save_sprint(pid, sid, status="done", rounds=rounds, carried=[])
            return True
        what = [r["id"] for r in failing] + [f"gate:{k}" for k in blocked]
        if round_no == budget:
            _save_sprint(pid, sid, rounds=rounds)
            if config.SPRINT_ON_FAIL == "carry_over":
                _mutate(pid, lambda p, failed=what: carry_over(p, sid, "out of QA rounds", failed))
                return True
            runner.phase(pid, "needs_attention",
                      f"Sprint {sid} fails QA after {rounds} round(s): {', '.join(what)}. Add guidance or fix the "
                      f"stories, then continue (another {budget} rounds), or skip the sprint.")
            store.git_commit(pid, f"sprint {sid}: fails QA, waiting for you")
            return False
        p = store.update(pid, iteration=p["iteration"] + 1)
        _save_sprint(pid, sid, rounds=rounds)
        fixing.fix_iteration(pid, stop_ev, p["iteration"], failing, blocked, gates, stalled,
                          on_item=_fix_hook(pid, sid))
    return False
