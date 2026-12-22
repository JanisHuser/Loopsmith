"""The requirements loop.

  requirements ──► plan + contract ──► acceptance checks (independent verifier, locked)
        ▲                                         │
        │                                         ▼
   user edits ◄── needs_attention ◄── verify every requirement ◄── build / fix
                                          │   (checks + reviewer)        ▲
                                          └──── failures fed back ───────┘

The agents live in app/agents/; this package only orders their work: planning.py, acceptance.py, build.py,
verify.py, features.py (features, tickets), ticket_qa.py (QA per ticket), fixing.py (only without features).
User decisions on a running or stopped loop are in actions.py.
"""
from ..agents.briefs import all_reqs, req_brief
from ..core import config, guidance, store
from ..project import exploits, feature_plan, filed, lifecycle, system_files
from ..project.concept import concept_text
from ..workspace import branches
from . import (acceptance, analysis, attack, audit, build, changes, delivery, discovery, environment, fixing,
               plan_repair, planning, report, runner, features, verify)


def start_build(pid: str) -> None:
    """Queue the loop. A chat still answering does not block it: the work queue starts the loop once no chat that
    writes to the project runs (app/loop/workqueue.py)."""
    p = store.load(pid)
    if exploits.only(p):
        audit.start(pid)
        return
    read_files(pid)
    p = store.load(pid)
    root = store.main_workspace(pid)
    if not p["requirements"]:
        drafts = filed.waiting(root)
        raise RuntimeError("no requirements yet" if not drafts else
                           "no story is agreed yet, so there is nothing to build. Agree a story on the Requirements "
                           "page (its requirements are drafts until you do): " + "; ".join(drafts))
    if filed.only(p) and (systems := system_files.read(root)) and not system_files.agreed(root):
        raise RuntimeError("no system is agreed yet: nothing is designed from a draft. Agree a system on the "
                           "Requirements page: " + ", ".join(s["name"] for s in systems))
    open_ = discovery.incomplete(p)
    if open_:
        what = "; ".join(f"{r['id']}: {', '.join(r['missing'])}" for r in open_)
        if config.STORY_GATE == "block":
            raise RuntimeError(f"{len(open_)} user stor{'y is' if len(open_) == 1 else 'ies are'} not ready: {what}")
        store.emit(pid, "warn", f"Building with {len(open_)} incomplete user stories: {what}")
    store.update(pid, max_iterations=p["iteration"] + config.MAX_ITERATIONS)
    try:  # an app started from the UI would hold the port the run gate needs
        from ..workspace import sandbox
        if sandbox.enabled():
            sandbox.app_stop(pid)
    except Exception:
        pass
    runner.launch(pid, run)


def read_files(pid: str) -> dict:
    """The project follows its requirement files (project/filed.py): what the user agreed since the last look is a
    requirement, a story and a feature now. Returns what changed."""
    root = store.main_workspace(pid)
    report = store.mutate(pid, lambda p: filed.sync(p, root))
    if text := filed.said(report):
        store.emit(pid, "info", f"Requirement files: {text}")
    return report


def to_development(pid: str) -> None:
    """The loop works on development; anything committed on another branch first (plan, build, a stopped
    iteration) is merged into it. An unfinished feature (and the tickets built on it) stays on its branch until it
    ends (app/workspace/branches.py)."""
    store.git_commit(pid, "save before switching to development")
    branches.ensure_dev(store.workspace(pid))
    build.remirror(pid, "bookkeeping on development")


def checkpoint(pid: str, gate: str, summary: str) -> bool:
    """Stop the loop for a human approval when this approval point is on and not yet given. True = stopped."""
    p = store.load(pid)
    if not lifecycle.needs(p, gate):
        return False
    req = lifecycle.request(p, gate, summary)
    p.update(status="awaiting_approval", phase_detail=f"{req['title']}: waiting for you")
    store.save(p)
    store.git_commit(pid, f"approval requested: {gate}")
    store.emit(pid, "approval", f"{req['title']}: waiting for your decision", gate=gate)
    return True


def scope_summary(p: dict) -> str:
    """Requirements added after the plan was made (the scope approval point)."""
    known = set(p.get("plan_reqs") or []) | {r for s in (p.get("plan") or {}).get("features") or []
                                            for r in s["requirements"]}
    return "\n\n".join(req_brief(r) for r in p["requirements"] if r["id"] not in known)


def between_iterations(pid: str, stop_ev, where: str, only: set[str] | None = None) -> bool:
    """Iteration boundary: apply what the user queued while the loop ran (changes.py). New stories go into a feature
    of their own; new or changed requirements get acceptance tests (only those in `only`, when given)."""
    read = any(read_files(pid).values())
    if not changes.apply(pid, where) and not read:
        return False
    p = store.load(pid)
    if (p.get("plan") or {}).get("features"):
        feature_plan.assign_new(p["plan"], [r["id"] for r in p["requirements"]], p.get("stories") or [])
        store.save(p)
    acceptance.ensure_checks(pid, stop_ev, only=None if read else only)  # `only` was the scope before the files
    return True


def _approved_until_build(pid: str, stop_ev) -> bool:
    """Concept, requirements, plan, architecture and scope approval points. False = the loop waits for the user."""
    p = store.load(pid)
    if checkpoint(pid, "concept", concept_text(p.get("concept")) or "(no concept written)"):
        return False
    if checkpoint(pid, "requirements", all_reqs(p)):
        return False
    if not p.get("plan"):
        planning.make_plan(pid, stop_ev)
    p = store.load(pid)
    if checkpoint(pid, "architecture", f"Stack: {p['plan']['stack']}\n\n"
                  + (f"Features:\n{feature_plan.summary(p['plan'])}\n\n" if p["plan"].get("features") else "")
                  + f"CONTRACT:\n{p['plan']['contract']}"):
        return False
    return not (p.get("plan_reqs") and scope_summary(p) and checkpoint(pid, "scope", scope_summary(p)))


def run(pid: str, stop_ev) -> None:
    analysis.ensure(pid, stop_ev)  # existing code is read once, before anything is planned or built
    between_iterations(pid, stop_ev, "at the start of the run")
    if not _approved_until_build(pid, stop_ev):
        return
    environment.configure(pid, stop_ev, runner.meter(store.load(pid)))  # DevOps: sandbox ready for the plan
    plan_repair.heal(pid, stop_ev)  # commands that cannot work are corrected before anyone builds on them
    p = store.load(pid)
    lifecycle.set_stage(p, "implementation", "building", "orchestrator")
    store.save(p)
    if store.load(pid)["plan"].get("features"):
        to_development(pid)
        features.plan_ahead(pid, stop_ev)  # one model at a time: all planning first, on the planning model
        features.start(pid)  # the features run as jobs of their own, side by side; the last one starts after_features
        return
    after_features(pid, stop_ev)


def after_features(pid: str, stop_ev) -> None:
    """Everything after the features (or the whole build without features): the remaining checks, the build of the
    plan's tasks, then the hardening loop over the whole project."""
    acceptance.ensure_checks(pid, stop_ev)
    if not store.load(pid).get("built"):
        build.initial_build(pid, stop_ev)
    to_development(pid)
    p = store.load(pid)
    lifecycle.set_stage(p, "qa", "verifying the whole project", "orchestrator")
    store.save(p)
    harden(pid, stop_ev)


def harden(pid: str, stop_ev) -> None:
    """Verify the whole project, then attack it (app/loop/attack.py), and send what fails back to the workers (as
    tickets) until every requirement and gate passes and no exploit works, or the iteration budget is spent."""
    best = -1
    no_progress = 0
    while True:
        between_iterations(pid, stop_ev, f"before hardening iteration {store.load(pid)['iteration']}")
        results, gates = verify.verify(pid, stop_ev)
        p = store.load(pid)
        n_pass = sum(r["passed"] for r in results)
        failing = [r for r in results if not r["passed"]]
        blocked = verify.failing_gates(gates, guidance.effective(p))
        store.emit(pid, "iteration", f"Iteration {p['iteration']}: {n_pass}/{len(results)} requirements met"
                                     + (f" · failing gates: {', '.join(blocked)}" if blocked else ""),
                   passed=n_pass, total=len(results), gates=blocked)
        broken = attack.check(pid, stop_ev) if not failing and not blocked else []
        if not failing and not blocked and not broken:
            _done(pid, len(results), p["iteration"])
            return
        score = n_pass + sum(1 for k in verify.GATES if k not in blocked)
        if score > best:
            best, no_progress = score, 0
        else:
            no_progress += 1
        if p["iteration"] >= (p.get("max_iterations") or config.MAX_ITERATIONS):
            what = [f"{len(failing)} requirement(s)"] if failing else []
            what += [f"gate(s) {', '.join(blocked)}"] if blocked else []
            what += [f"exploit(s) {', '.join(x['id'] for x in broken)}"] if broken else []
            runner.phase(pid, "needs_attention",
                         f"{' and '.join(what)} still {'open' if broken else 'failing'} after "
                         f"{p['iteration']} iterations. "
                         f"Edit requirements, adjust guidance, or continue the loop.")
            report.write_report(pid)
            store.git_commit(pid, "verification report")
            if broken:
                store.emit(pid, "warn", "Not delivered: an exploit works against this code")
            else:
                delivery.deliver(pid, "Hardening")
            return
        p = store.update(pid, iteration=p["iteration"] + 1)
        if (p.get("plan") or {}).get("features"):  # failures become priority-A tickets for the workers, QA'd each
            features.harden_round(pid, stop_ev, results, blocked, gates, broken)
        else:  # the build mode without features has no tickets: fix iterations on a fresh iteration branch
            fixing.fix_iteration(pid, stop_ev, p["iteration"], failing, blocked, gates, no_progress >= 1,
                                 broken=broken)


def _done(pid: str, n: int, iteration: int) -> None:
    store.git_commit(pid, f"all {n} requirements verified")
    runner.phase(pid, "done", f"All {n} requirements verified in iteration {iteration}")
    report.write_report(pid)
    store.git_commit(pid, "verification report")
    delivery.deliver(pid, "Hardening")
    if not checkpoint(pid, "acceptance", (store.lsdir(pid) / "REPORT.md").read_text()):
        p = store.load(pid)
        lifecycle.set_stage(p, "completed", "all user stories verified", "orchestrator")
        store.save(p)
