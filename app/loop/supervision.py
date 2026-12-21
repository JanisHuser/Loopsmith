"""Supervision of stuck tickets: a ticket whose last TICKET_SUPERVISE_AFTER failures (QA's, or worker runs that did
not finish) share a reason (the same failing tests, checks, missing modules or gate; tickets.stuck) gets a diagnosis
from the supervisor agent (app/agents/supervisor.py) before its next worker run, instead of one more attempt at the
symptoms. A ticket that runs out of retries or QA failures before that is diagnosed too when its last two failures
share a reason (tickets.retry, tickets.qa_fail), instead of being FAILED undiagnosed. Every diagnosis is followed by
workers: no limit ends the ticket before they had tickets.DIAGNOSED_RUNS runs with it.

The diagnosis is posted to the ticket (kind "diagnosis") and leads the next worker's instruction
(app/loop/features.py). By its category:
  - environment, too_big, code, tests: the next worker starts with the skill for it (builder.start_skills);
  - plan: the plan's commands are corrected (plan_repair.repair) before the next worker starts;
  - needs_user: the ticket waits for the user's answer to the supervisor's question (clarify);
  - anything else: the next worker follows the plan.
A ticket stuck on the run gate first has the plan's setup and start checked (plan_repair.heal): when those are wrong,
no supervisor is needed to say so, and no worker could have passed. Likewise a leaf stuck on failing playbooks that it
changed itself gets the feature branch's playbooks back, without a supervisor.
The count of same-reason failures starts again after a diagnosis, so a ticket is diagnosed again only after as many
new failures, and only for a new reason: stuck again on what the supervisor already diagnosed means its plan did not
work, and the ticket is FAILED and waits for the user instead of another round of the same.
"""
from ..agents import supervisor
from ..core import config, store, workers
from ..project import clarify, tickets
from ..workspace import leafclones
from . import plan_repair, runner


def enabled() -> bool:
    return int(config.TICKET_SUPERVISE_AFTER) > 0


def before_work(pid: str, stop_ev, tid: str) -> bool:
    """Diagnose ticket `tid` when it is stuck. False when it now waits for the user (no worker run)."""
    t = tickets.get(store.load(pid), tid)
    common = tickets.stuck(t, int(config.TICKET_SUPERVISE_AFTER)) if t else []
    if t is None or not common:
        return True
    if "gate:run" in common and (done := plan_repair.heal(pid, stop_ev)):
        note = f"Diagnosis (plan): the plan was wrong, not the code. Its commands were corrected: {done}"
        store.mutate(pid, lambda p: tickets.diagnosed(p, tid, "planner", note))
        return True
    if again := tickets.diagnosed_before(t, common):
        why = f"still failing on {', '.join(again)} after the supervisor's diagnosis"
        store.mutate(pid, lambda p: tickets.give_up(p, tid, "supervisor", why))
        store.emit(pid, "warn", f"{tid}: {why}: FAILED, waits for you")
        return False
    return diagnose(pid, stop_ev, tid, common)


def diagnose(pid: str, stop_ev, tid: str, common: list[str]) -> bool:
    """The supervisor's diagnosis of ticket `tid`, failing on `common`, posted to it and acted on (a plan repair, a
    question for the user). False when it now waits for the user. Also the "diagnose" step of a spec'd leaf's
    escalation ladder (app/domain/ladder.py), whatever its failures share."""
    role = f"supervisor:{tid}"
    if "env:playbooks" in common and (back := _feature_playbooks(pid, tid)):
        note = (f"Diagnosis (environment): this ticket's own change to the playbooks ({', '.join(back)}) made every "
                f"sandbox fail, and the feature branch's playbooks work: Loopsmith put them back as the feature branch "
                f"has them. A package the code imports goes into requirements.txt; change a playbook only for an OS "
                f"package, and keep only a version with which run_app passes.")
        store.mutate(pid, lambda p: tickets.diagnosed(p, tid, role, note, common))
        store.emit(pid, "info", f"{tid}: {note}", role=role)
        return True
    runner.step(pid, "supervisor", f"Supervisor: why {tid} keeps failing ({', '.join(common)[:80]})")
    store.emit(pid, "warn", f"{tid} keeps failing on {', '.join(common)}: "
                            f"the supervisor looks for the root cause")
    with workers.only_default():  # the strongest model judges why the others failed, never the slow extra one
        d = supervisor.Supervisor(pid, tid, common, should_stop=stop_ev.is_set,
                                  meter=runner.meter(store.load(pid))).verdict()
    runner.check(stop_ev)
    note = supervisor.text(d, common)
    store.mutate(pid, lambda p: tickets.diagnosed(p, tid, role, note, common))
    store.emit(pid, "info", f"{tid}: {note[:600]}", role=role)
    if d["category"] == "plan":
        _repair_plan(pid, stop_ev, tid, f"{d['cause']}\n{d.get('plan', '')}")
    if d["category"] == "needs_user" and d.get("question"):
        store.mutate(pid, lambda p: clarify.ask(p, "ticket", tid, d["question"], role))
        return False
    return True


def _feature_playbooks(pid: str, tid: str) -> list[str]:
    """A leaf built in a clone of its own gets the feature branch's playbooks back (leafclones.feature_playbooks); []
    for any other ticket, or when its playbooks are the feature's already."""
    if store.leaf(pid) != tid:
        return []
    return leafclones.feature_playbooks(pid, store.lane(pid), tid)


def _repair_plan(pid: str, stop_ev, tid: str, why: str) -> None:
    done = plan_repair.repair(pid, stop_ev, why)
    said = (f"The plan's commands were corrected: {done}. Check with run_app and run_tests, then finish." if done else
            "Loopsmith found no correction of the plan's commands that gets further. Correct them with "
            "set_run_commands (skill `run-commands`) if you find the right ones.")
    store.mutate(pid, lambda p: tickets.comment(p, tid, "planner", said))
