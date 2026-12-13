"""The ticket QA engineer: decides whether ONE ticket a worker just finished is done (PASS / FAIL), read-only.

It runs right after the deterministic part of the ticket's QA (app/loop/ticket_qa.py: acceptance checks of the
requirements the ticket completes, unit tests, run phase) passed, and judges what those cannot: the ticket's own
"Done when" notes, its description and the remarks in its thread. Its findings become QA's comments on the ticket.
"""
from ..core import guidance, store
from ..project import notes, tickets
from . import harness
from .briefs import user_notes

SYSTEM = """You are the ticket QA engineer of an autonomous software team. A worker just finished ONE ticket on its
feature's branch (its last commit). Decide whether the ticket is done. You are read-only.

- Read the ticket with read_task and its thread with read_comments (the worker's report, earlier QA findings,
  remarks from the user). Then read the code the worker changed and run it or its tests where useful.
- PASS only when every "Done when" note and the description hold, earlier QA findings on this ticket are resolved,
  and nothing the ticket touched is broken. Stubs, TODOs, hard-coded outputs or skipped work are a FAIL (an
  architecture ticket may leave clearly marked "not implemented yet" stubs for later features).
- Judge only this ticket: work that belongs to other tickets (see its dependencies and the feature) is not missing.
- FAIL: give concrete evidence (file, line, output) and precise fix instructions for the worker: they are posted
  to the ticket as your comment and the ticket goes back to the backlog with priority A.
- You never modify the implementation. Finish by calling submit_verdict."""

SKILLSET = harness.skillset(harness.Skillset(
    name="qa", prompt=SYSTEM, skills=("read_code", "run_commands", "run_tests", "run_app", "read_tickets"),
    outcome=harness.verdict("QA")))


def review_ticket(pid: str, tid: str, changed: list[str], round_info: str = "", should_stop=lambda: False,
                  meter: dict | None = None) -> dict:
    """The QA verdict on ticket `tid`: {passed, evidence, fix_instructions, ...}. A run that ends without
    submit_verdict is a FAIL."""
    p = store.load(pid)
    t = tickets.get(p, tid)
    if t is None:
        raise KeyError(tid)
    task = (f"Project: {p['name']}\nCONTRACT:\n{p['plan']['contract']}\n\nTICKET UNDER QA: {t['id']}: {t['title']}"
            f"\nRead it with read_task and read_comments first.\n\nFiles the worker changed:\n"
            + ("\n".join(f"- {f}" for f in changed) or "(none recorded)")
            + f"\n\nTHIS QA ROUND (acceptance checks / tests / run):\n{round_info or '(not available)'}"
            f"{notes.context(pid)}{user_notes(p)}{guidance.prompt(p, 'reviewer')}")
    verdict: dict = harness.run(harness.get("qa"), harness.Ctx(pid, f"qa:{tid}", tid), task,
                                should_stop=should_stop, meter=meter).value
    return verdict
