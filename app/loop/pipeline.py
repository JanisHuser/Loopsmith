"""The build of a project: its stories are read from the requirement files, planned once (stack, contract, commands),
built one after the other (features.py), and the whole project is verified at the end.

  requirement files ─► plan ─► sandbox ready, commands tried ─► story after story ─► the whole project ─► done
                                                                      │                    │
                                                                      └─ waits for you ◄───┘

The agents live in app/agents/; this package only orders their work. User decisions on a running or stopped build are
in actions.py.
"""
from ..core import config, guidance, store
from ..project import exploits, feature_plan, filed, system_files
from ..workspace import branches
from . import (acceptance, analysis, attack, audit, build, delivery, environment, features, plan_repair, planning,
               report, runner, stubstory, verify)


def start_build(pid: str) -> None:
    """Queue the build. A chat still answering does not block it: the work queue starts the build once no chat that
    writes to the project runs (app/loop/workqueue.py)."""
    p = store.load(pid)
    if p.get("archived"):
        raise RuntimeError("the project is archived: restore it first")
    if exploits.only(p):
        audit.start(pid)
        return
    read_files(pid)
    p = store.load(pid)
    root = store.main_workspace(pid)
    if not p["requirements"]:
        drafts = filed.waiting(root)
        raise RuntimeError("no requirements yet: write them with @requirements in a chat" if not drafts else
                           "no story is agreed yet, so there is nothing to build. Agree a story on the Requirements "
                           "page (its requirements are drafts until you do): " + "; ".join(drafts))
    if (systems := system_files.read(root)) and not system_files.agreed(root):
        raise RuntimeError("no system is agreed yet: nothing is designed from a draft. Agree a system on the "
                           "Requirements page: " + ", ".join(s["name"] for s in systems))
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


def between_iterations(pid: str, stop_ev, where: str, only: set[str] | None = None) -> bool:
    """What the user agreed or changed while the build ran counts from here on; new or changed requirements get their
    acceptance tests (only those in `only`, when given, and nothing was read)."""
    read = any(read_files(pid).values())
    if read:
        acceptance.ensure_checks(pid, stop_ev, only=only)
    return read


def run(pid: str, stop_ev) -> None:
    analysis.ensure(pid, stop_ev)  # existing code is read once, before anything is planned or built
    read_files(pid)
    if not store.load(pid).get("plan"):
        planning.make_plan(pid, stop_ev)
    environment.configure(pid, stop_ev, runner.meter(store.load(pid)))  # DevOps: sandbox ready for the plan
    plan_repair.heal(pid, stop_ev)  # commands that cannot work are corrected before anyone builds on them
    to_development(pid)
    features.start(pid)  # the stories run as jobs of their own; the last one starts after_features


def after_features(pid: str, stop_ev) -> None:
    """Everything after the last story: the checks that are still missing, then the whole project is verified."""
    acceptance.ensure_checks(pid, stop_ev, only=feature_plan.delivered(store.load(pid)["plan"]))
    to_development(pid)
    stubstory.take_up(pid)  # a skipped story's design is no part of what is checked
    harden(pid, stop_ev)


def harden(pid: str, stop_ev) -> None:
    """Verify the whole project, then attack it (app/loop/attack.py), and send what fails back to the workers (as
    tickets) until every requirement and gate passes and no exploit works, or the iteration budget is spent."""
    while True:
        between_iterations(pid, stop_ev, f"before hardening iteration {store.load(pid)['iteration']}",
                           only=feature_plan.delivered(store.load(pid)["plan"]))
        results, gates = verify.verify(pid, stop_ev, scope=feature_plan.delivered(store.load(pid)["plan"]))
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
        features.harden_round(pid, stop_ev, results, blocked, gates, broken)


def _done(pid: str, n: int, iteration: int) -> None:
    store.git_commit(pid, f"all {n} requirements verified")
    runner.phase(pid, "done", f"All {n} requirements verified in iteration {iteration}")
    report.write_report(pid)
    store.git_commit(pid, "verification report")
    delivery.deliver(pid, "Hardening")
