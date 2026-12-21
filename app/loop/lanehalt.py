"""A feature's lane halts when several of its tickets fail for the same reason (project/shared_failures.py,
LANE_HALT_AFTER): the project itself is broken (a package missing from the sandbox, a broken playbook, a module one
leaf broke for the others), and every worker that starts runs into it again. Retrying each ticket on its own, as the
recipe manager's leaves did, spends one run after another on the same wall.

So the lane halts: no new leaf starts, the running ones stop (their tickets go back to the backlog; the work stays in
their clones), and the supervisor diagnoses the shared cause once, reading every ticket that shares it. The diagnosis
is posted to each of them (one that was FAILED on it gets a new budget: the cause was not its own), and the right one
brings the project back to a working state before the lane goes on:
  - environment: DevOps fixes the playbooks, told what is broken (loop/environment.py);
  - plan: the plan's commands are corrected (plan_repair);
  - anything else, or when those found no fix: a repair ticket (priority A) for a worker on the builder model, which
    the tickets that share the failure wait for; a question for the user goes on that ticket, so the lane waits for
    the answer instead of failing on.
A module or package missing from a fresh sandbox (missing:/env: keys) is the environment's, whatever the diagnosis
says: DevOps fixes the playbooks first (the supervisor's own sandbox may have had it installed by hand, as the
recipe manager's had sqlalchemy).
Failures a halt dealt with do not count for the next one (the feature's halted_at: its newest failure then).
Halting again on a reason it halted on before means the fix did not hold: those tickets are FAILED and wait for the
user, no second round; only a missing module whose halt had no environment repair yet gets one first.
A halt is settled once it was acted on; one cut off (Loopsmith restarted, the user stopped the build) is taken up
again when the lane resumes: its failures no longer count for a new halt, so nothing else would revive its FAILED
tickets."""
import time

from ..agents import supervisor
from ..core import config, store, workers
from ..domain import leaves
from ..project import clarify, shared_failures, tickets
from ..workspace import branches, clones, deps
from . import environment, finish_gate, plan_repair, runner

RUN_GATE = "gate:run"
# (project, feature, test, the code the branch has) -> it fails there. Not the branch's head: that moves with every
# "save before leaf/..." commit of tickets.json, and the recipe manager's F6 ran its six tests and started its app
# four times in three minutes, each time for the same code.
_on_branch: dict[tuple[str, str, str, str], bool] = {}


def _feature(p: dict, sid: str) -> dict:
    return next((s for s in (p.get("plan") or {}).get("features") or [] if s["id"] == sid), {})


def found(pid: str, sid: str) -> tuple[list[str], list[str]]:
    """The reasons several open tickets of feature `sid` fail on since its lane last halted, and those tickets; or
    those of its latest halt when that one was never settled (cut off)."""
    p = store.load(pid)
    if (cut := _unsettled(p, sid)) is not None:
        return list(cut.get("keys") or []), [t for t in cut.get("tickets") or [] if tickets.get(p, t)]
    return shared_failures.shared(p, sid, float(_feature(p, sid).get("halted_at") or 0), int(config.LANE_HALT_AFTER),
                                  counts=lambda key: _on_the_branch(pid, sid, key))


def _on_the_branch(pid: str, sid: str, key: str) -> bool:
    """Whether a failure's reason can be the lane's: one that names no file can, one that names a file only when the
    feature's branch has it. Leaves built side by side each write their tests in their own clone: the recipe
    manager's F2, F4 and F6 each halted because two leaves failed on a test file of the same name that neither had
    merged, and the supervisor and a repair ticket went after a cause that was not there."""
    path = shared_failures.file_of(key)
    ws = clones.path(pid, sid) if clones.exists(pid, sid) else store.main_workspace(pid)
    if key == RUN_GATE:
        return _run_fails_on_the_branch(pid, sid, ws)
    if not path:
        return True
    if not (ws / path).is_file():
        return False
    return _fails_on_the_branch(pid, sid, ws, key) if leaves.is_test_file(path) else True


def _fails_on_the_branch(pid: str, sid: str, ws, key: str) -> bool:
    """Whether the test a failure names fails on the feature's branch as it is: only then is it the lane's. Two
    leaves that each change the same module break its tests each in its own clone: the recipe manager's F6 halted on
    three tests of tests/test_recipe_service.py that TKT-55 and TKT-72 both failed while all 116 tests of the branch
    passed; the supervisor found nothing to repair, and failing on them once more would have ended both tickets.
    Run once for the code the branch has."""
    memo = (pid, sid, key, branches.code(ws))
    if memo not in _on_branch:
        deps.install(ws)
        ok, _ = finish_gate.done_when(ws, key, finish_gate._plan_test(store.load(pid)))
        _on_branch[memo] = not ok
        if ok:
            store.emit(pid, "info", f"{sid}: {key} passes on the feature's branch: the tickets that fail on it each "
                                    f"broke it in their own clone, the lane does not halt for it")
    return _on_branch[memo]


def _run_fails_on_the_branch(pid: str, sid: str, ws) -> bool:
    """Whether the app of the feature's branch fails to run: only then is "the run gate fails" the lane's. The recipe
    manager's F6: TKT-68 and TKT-74 each rewrote src/app/main.py in its own clone on the leaf model and the app
    started in neither; the lane halted on gate:run, and when both failed on it once more they were FAILED for the
    user, while the branch's app started all along. Run once for the code the branch has; a gate that cannot be run
    (no start command) leaves the failure the lane's, as before."""
    memo = (pid, sid, RUN_GATE, branches.code(ws))
    if memo not in _on_branch:
        p = store.load(pid)
        runs = bool((((p.get("plan") or {}).get("run") or {}).get("start") or "").strip())
        ok = runs and finish_gate.run_gate(ws, p).get("passed") is True
        _on_branch[memo] = not ok
        if ok:
            store.emit(pid, "info", f"{sid}: the app runs on the feature's branch: the tickets whose run gate fails "
                                    f"each broke it in their own clone, the lane does not halt for it")
    return _on_branch[memo]


def _unsettled(p: dict, sid: str) -> dict | None:
    halts = _feature(p, sid).get("halts") or []
    return halts[-1] if halts and "settled" in halts[-1] and not halts[-1]["settled"] else None


def settle(pid: str, stop_ev, sid: str, label: str, keys: list[str], tids: list[str]) -> dict:
    """The lane is halted (nothing of it runs): the supervisor's diagnosis of the shared failure, posted to every
    ticket that shares it, and acted on. Returns the diagnosis with what was done ("fixed_by")."""
    p = store.load(pid)
    halts = _feature(p, sid).get("halts") or []
    resumed = _unsettled(p, sid) is not None
    if resumed:
        halts = halts[:-1]  # this halt itself, cut off before it was acted on: taken up again
    before = {k for h in halts for k in h.get("keys") or []}
    repaired = {k for h in halts if h.get("environment") for k in h.get("keys") or []}
    if not resumed:
        _mark(pid, sid, _latest_failure(p, sid), keys, tids)
    if again := sorted(k for k in set(keys) & before if not (_env_key(k) and k not in repaired)):
        _settled(pid, sid)
        return _give_up(pid, label, again, tids)
    store.emit(pid, "warn", f"{label}: {', '.join(tids)} fail for the same reason ({', '.join(keys)}): the lane "
                            f"halts and the supervisor looks for the shared cause")
    lead = tids[0]
    role = f"supervisor:{lead}"
    runner.step(pid, "supervisor", f"Supervisor: why {', '.join(tids)} fail ({', '.join(keys)[:80]})")
    with workers.only_default():  # the strongest model judges why the others failed, never the slow extra one
        d = supervisor.Supervisor(pid, lead, keys, others=tids[1:], should_stop=stop_ev.is_set,
                                  meter=runner.meter(store.load(pid))).verdict()
    runner.check(stop_ev)
    note = (f"Lane halted: {', '.join(tids)} failed for the same reason.\n\n" + supervisor.text(d, keys))

    def post(p: dict) -> dict:
        for tid in tids:
            if tickets.get(p, tid):
                tickets.revive_one(p, tid, role, "its failure was the lane's shared one, which is repaired now")
                tickets.diagnosed(p, tid, role, note, keys)
        return p
    store.mutate(pid, post)
    store.emit(pid, "info", f"{label}: {note[:600]}", role=role)
    fixed_by = _fix(pid, stop_ev, sid, label, d, note, tids, keys)
    _settled(pid, sid)
    return {**d, "fixed_by": fixed_by}


def _give_up(pid: str, label: str, again: list[str], tids: list[str]) -> dict:
    """The lane halted on these reasons before and the fix did not hold: another round of the same would not either.
    The tickets are FAILED and wait for the user."""
    why = f"failing on {', '.join(again)} again after the lane halted on it and it was repaired"

    def change(p: dict) -> dict:
        for tid in tids:
            if tickets.get(p, tid):
                tickets.give_up(p, tid, "supervisor", why)
        return p
    store.mutate(pid, change)
    store.emit(pid, "warn", f"{label}: {', '.join(tids)} {why}: FAILED, they wait for you")
    return {"category": "needs_user", "cause": why, "fixed_by": "user"}


def _latest_failure(p: dict, sid: str) -> float:
    """When the newest failure of the feature's tickets was recorded: the halt deals with it and every older one."""
    return max((float(f.get("t") or 0) for t in tickets.for_feature(p, sid) for f in t.get("failures") or []),
               default=0.0)


def _mark(pid: str, sid: str, upto: float, keys: list[str], tids: list[str]) -> None:
    def change(p: dict) -> dict:
        for s in p["plan"]["features"]:
            if s["id"] == sid:
                s["halted_at"] = upto
                s.setdefault("halts", []).append({"at": round(time.time(), 1), "upto": upto, "keys": keys,
                                                  "tickets": tids, "settled": False})
        return p
    store.mutate(pid, change)


def _settled(pid: str, sid: str) -> None:
    """The feature's latest halt was acted on: a restart does not take it up again."""
    def change(p: dict) -> dict:
        for s in p["plan"]["features"]:
            if s["id"] == sid and s.get("halts"):
                s["halts"][-1]["settled"] = True
        return p
    store.mutate(pid, change)


def _env_key(key: str) -> bool:
    """A failure key that says the sandbox lacks something (a module, a command, a working playbook)."""
    return key.startswith(("missing:", "env:"))


def _mark_environment(pid: str, sid: str) -> None:
    """The feature's latest halt had an environment repair (a repeat of its missing module gives up then)."""
    def change(p: dict) -> dict:
        for s in p["plan"]["features"]:
            if s["id"] == sid and s.get("halts"):
                s["halts"][-1]["environment"] = True
        return p
    store.mutate(pid, change)


def _fix(pid: str, stop_ev, sid: str, label: str, d: dict, note: str, tids: list[str],
         keys: list[str] | None = None) -> str:
    """Bring the project back to a working state the way the diagnosis says. Returns who does it: "devops",
    "plan", or the repair ticket's id. A missing module goes to DevOps whatever the category; the diagnosis's own fix
    follows only when DevOps could not fix it."""
    category = d.get("category")
    lacking = [k for k in keys or [] if _env_key(k)]
    if category == "environment" or lacking:
        problem = note if not lacking else (
            f"A fresh sandbox lacks what the tickets need ({', '.join(lacking)}). Loopsmith installs the project's "
            f"dependency files (requirements.txt, package.json, ...) in every sandbox: a package the code imports goes "
            f"there; an OS package or tool goes into the playbooks. A sandbox where it was installed by hand hides "
            f"this.\n\n{note}")
        env = environment.configure(pid, stop_ev, runner.meter(store.load(pid)), force=True, problem=problem)
        runner.check(stop_ev)
        _mark_environment(pid, sid)
        if env.get("status") == "ready":  # the tickets try again; what else they fail on is their own
            store.emit(pid, "info", f"{label}: DevOps fixed the environment; the lane goes on", role="devops")
            return "devops"
        note += f"\n\nDevOps could not fix the environment: {str(env.get('summary') or '')[:400]}"
    if category == "plan":
        if done := plan_repair.repair(pid, stop_ev, f"{d.get('cause', '')}\n{d.get('plan', '')}"):
            store.emit(pid, "info", f"{label}: the plan's commands were corrected ({done}); the lane goes on")
            return "plan"
        note += "\n\nLoopsmith found no correction of the plan's commands that gets further."
    return _repair_ticket(pid, sid, label, d, note, tids, keys or [])


def _repair_ticket(pid: str, sid: str, label: str, d: dict, note: str, tids: list[str], keys: list[str]) -> str:
    """A priority-A ticket for a worker on the builder model (it names no files, so it is on no leaf ladder) that
    brings the project back to a working state; the tickets that share the failure wait for it. `repairs`: what the
    lane halted on, which the ticket's finish is held to (finish_gate.repairs): the diagnosis may name another
    defect than the one the tickets fail on."""
    question = d.get("question") if d.get("category") == "needs_user" else ""

    def change(p: dict) -> dict:
        t = tickets.add(p, sid, f"Repair: {(d.get('cause') or 'the shared failure')[:90]}", kind="bug",
                        description=(f"{note}\n\nBring the project back to a working state for "
                                     f"{', '.join(tids)}: fix the shared cause, or put back the change that broke "
                                     f"it (undo_changes). Those tickets wait for this one."),
                        by="supervisor", priority="A")
        t["repairs"] = list(keys)
        for tid in tids:
            other = tickets.get(p, tid)
            if other is None:
                continue
            if t["id"] not in other.setdefault("depends_on", []):
                other["depends_on"].append(t["id"])
            tickets.link(p, t["id"], "relates_to", tid)
        if question:
            clarify.ask(p, "ticket", t["id"], question, f"supervisor:{tids[0]}")
        tickets.refresh(p, sid)
        return t
    t = store.mutate(pid, change)
    store.emit(pid, "warn" if question else "info",
               f"{label}: {t['id']} repairs the shared failure on the builder model; {', '.join(tids)} wait for it"
               + (f". It waits for your answer: {question[:200]}" if question else ""))
    return str(t["id"])
