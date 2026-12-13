"""Supervision of stuck tickets: a ticket whose last TICKET_SUPERVISE_AFTER failures (QA's, or worker runs that did
not finish) share a reason (the same failing tests, checks, missing modules or gate; tickets.stuck) gets a diagnosis
from the supervisor agent (app/agents/supervisor.py) before its next worker run, instead of one more attempt at the
symptoms.

The diagnosis is posted to the ticket (kind "diagnosis") and leads the next worker's instruction
(app/loop/features.py). By its category:
  - environment: the DevOps agent adds what is missing to the playbooks right away (devops.fix_dev);
  - needs_user: the ticket waits for the user's answer to the supervisor's question (clarify);
  - anything else: the next worker follows the plan.
The count of same-reason failures starts again after a diagnosis, so a ticket is diagnosed again only after as many
new failures, and only for a new reason: stuck again on what the supervisor already diagnosed means its plan did not
work, and the ticket is FAILED and waits for the user instead of another round of the same.
"""
from ..agents import devops, supervisor
from ..core import config, store
from ..project import clarify, tickets
from . import environment, runner


def before_work(pid: str, stop_ev, tid: str) -> bool:
    """Diagnose ticket `tid` when it is stuck. False when it now waits for the user (no worker run)."""
    t = tickets.get(store.load(pid), tid)
    common = tickets.stuck(t, int(config.TICKET_SUPERVISE_AFTER)) if t else []
    if t is None or not common:
        return True
    if again := tickets.diagnosed_before(t, common):
        why = f"still failing on {', '.join(again)} after the supervisor's diagnosis"
        store.mutate(pid, lambda p: tickets.give_up(p, tid, "supervisor", why))
        store.emit(pid, "warn", f"{tid}: {why}: FAILED, waits for you")
        return False
    role = f"supervisor:{tid}"
    runner.step(pid, "supervisor", f"Supervisor: why {tid} keeps failing ({', '.join(common)[:80]})")
    store.emit(pid, "warn", f"{tid} failed {config.TICKET_SUPERVISE_AFTER} times on {', '.join(common)}: "
                            f"the supervisor looks for the root cause")
    d = supervisor.diagnose(pid, tid, common, should_stop=stop_ev.is_set, meter=runner.meter(store.load(pid)))
    runner.check(stop_ev)
    note = supervisor.text(d, common)
    store.mutate(pid, lambda p: tickets.diagnosed(p, tid, role, note, common))
    store.emit(pid, "info", f"{tid}: {note[:600]}", role=role)
    if d["category"] == "environment" and environment.mode_on():
        _, written = devops.fix_dev(pid, f"{d['cause']}\n\n{d.get('evidence', '')}", should_stop=stop_ev.is_set,
                                    meter=runner.meter(store.load(pid)))
        runner.check(stop_ev)
        if written:
            store.git_commit(pid, f"{tid}: environment fixed after the supervisor's diagnosis ({', '.join(written)})")
    if d["category"] == "needs_user" and d.get("question"):
        store.mutate(pid, lambda p: clarify.ask(p, "ticket", tid, d["question"], role))
        return False
    return True
