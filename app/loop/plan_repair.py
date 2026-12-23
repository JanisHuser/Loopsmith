"""Plan repair: the plan is checked like code, and corrected when it is wrong, without the user.

Nothing a worker does to the code fixes a plan whose commands are wrong, so such a ticket fails until it is given up.
The Architect corrects the commands (architect.PlanRepair), and every correction is tried out in a sandbox first. It is
kept only when it gets further than the plan it replaces, so a repair never makes the plan worse.

  heal()    before anyone builds (pipeline.run) and when a ticket is stuck on the run gate (supervision): a setup
            command that fails, or a start command that starts nothing. Both are the plan's fault for certain.
  repair()  when the supervisor finds the plan at fault: the whole run phase, and a test command that runs no tests.

After a repair, tickets that were given up on the run gate go back to the workers: what they failed on has changed.
"""
from dataclasses import dataclass

from ..agents.architect import PlanRepair
from ..agents.briefs import existing_code
from ..core import guidance, store
from ..project import decisions, plan_commands, tickets
from ..workspace import phases, plancheck, sandbox
from . import environment, runner, verify

ATTEMPTS = 3
STAGES = ("setup", "port", "start", "ready", "smoke", "ok")


@dataclass
class Trial:
    """How far a plan gets. `may_fix`: the commands up to where it fails; those after it were never reached."""
    stage: str
    problems: list[str]
    text: str

    @property
    def ok(self) -> bool:
        return self.stage == "ok" and not self.problems

    def better_than(self, other: "Trial") -> bool:
        mine, its = STAGES.index(self.stage), STAGES.index(other.stage)
        return mine >= its and len(self.problems) <= len(other.problems) and (
            mine > its or len(self.problems) < len(other.problems))

    def may_fix(self) -> set[str]:
        reached = {"setup": ("setup",), "port": ("setup", *plan_commands.RUN_KEYS), "start": ("setup", "start"),
                   "ready": ("setup", "start", "ready"), "smoke": plan_commands.KEYS}.get(self.stage, ())
        return {*reached, *(x.split(" ", 1)[0].rstrip(":") for x in self.problems)}


def try_setup(pid: str, plan: dict) -> Trial:
    p = store.load(pid)
    new = not existing_code(p) and not any(f["status"] == "done" for f in (p.get("plan") or {}).get("features") or [])
    err = plancheck.setup_error(store.workspace(pid), plan_commands.of(plan)["setup"], new)
    problems = plan_commands.problems(plan)
    return Trial("setup" if err else "ok", problems, "\n".join(x for x in (err, *problems) if x))


def try_all(pid: str, plan: dict) -> Trial:
    ws, g = store.workspace(pid), guidance.effective(store.load(pid))
    with sandbox.fresh_prod(ws, "plan check"):
        run = phases.run_app(ws, plan.get("run"), g["RUN_READY_TIMEOUT"], g["RUN_SMOKE_TIMEOUT"],
                             setup=plan_commands.of(plan)["setup"])
    run = verify.smoke_not_blocking(run)
    problems = [x for x in (*plan_commands.problems(plan), plancheck.test_error(ws, plan)) if x]
    stage = "ok" if run["skipped"] or run["passed"] else run["stage"]
    return Trial(stage, problems, "\n".join([phases.summary("run", run), *problems]))


def _correct(pid: str, stop_ev, plan: dict, now: Trial, why: str, attempt) -> tuple[dict, Trial]:
    """The best plan found in ATTEMPTS corrections, and how far it gets."""
    tried: list[str] = []
    architect = PlanRepair(pid)
    for _ in range(ATTEMPTS):
        if now.ok:
            break
        runner.step(pid, "plan_repair", "Architect: correcting the plan's commands")
        answer = architect.correct(plan, now.text, why, tried)
        runner.check(stop_ev)
        old = plan_commands.of(plan)
        given = {k: v for k, v in answer["commands"].items() if k in now.may_fix() and v != old[k]}
        if not given:
            break  # it found nothing wrong with the commands that can be at fault
        if error := plan_commands.refuse(old, given):
            tried.append(f"{plan_commands.diff(old, given)}\n  refused: {error}")
            continue
        candidate = plan_commands.changed(plan, given)
        result = attempt(pid, candidate)
        runner.check(stop_ev)
        if result.better_than(now):
            plan, now, tried = candidate, result, []
        else:
            tried.append(f"{plan_commands.diff(old, given)}\n  did not help: {result.text[:600]}")
    return plan, now


def _run(pid: str, stop_ev, attempt, why: str) -> str:
    """What was corrected, '' when nothing was (the plan is fine, or no correction helped)."""
    p = store.load(pid)
    now = attempt(pid, p["plan"])
    runner.check(stop_ev)
    if now.ok:
        return ""
    store.emit(pid, "warn", f"The plan's commands do not work, correcting them:\n{now.text[:1200]}")
    plan, after = _correct(pid, stop_ev, p["plan"], now, why, attempt)
    before, good = plan_commands.of(p["plan"]), plan_commands.of(plan)
    given = {k: v for k, v in good.items() if v != before[k]}
    if not given:
        store.emit(pid, "warn", "No correction of the plan's commands helped; the plan stays as it is")
        return ""
    done = plan_commands.diff(before, given)
    _save(pid, given, done)
    store.emit(pid, "info", f"The plan's commands were corrected ({done})"
               + ("" if after.ok else f". Still failing:\n{after.text[:800]}"))
    return done


def _save(pid: str, given: dict[str, str], done: str) -> None:
    def change(p: dict) -> list[str]:
        env = p.get("environment") or {}
        current = env.get("fingerprint") == environment.fingerprint(p["plan"], store.workspace(pid))
        p["plan"] = plan_commands.changed(p["plan"], given)
        if current:  # the sandbox was ready for the plan: a corrected command does not need DevOps again
            env["fingerprint"] = environment.fingerprint(p["plan"], store.workspace(pid))
        decisions.log(p, "decision", f"plan commands corrected: {done}", "planner")
        return tickets.revive(p, "gate:run", f"the plan's commands were corrected: {done}")
    if back := store.mutate(pid, change):
        store.emit(pid, "info", f"Back to the workers, as the plan was at fault: {', '.join(back)}")


def heal(pid: str, stop_ev) -> str:
    return _run(pid, stop_ev, try_setup, "")


def repair(pid: str, stop_ev, why: str) -> str:
    return _run(pid, stop_ev, try_all, why)
