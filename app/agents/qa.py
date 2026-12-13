"""The ticket QA engineer: decides whether ONE ticket a worker just finished is done (PASS / FAIL), read-only.

It runs right after the deterministic part of the ticket's QA (app/loop/ticket_qa.py: acceptance checks of the
requirements the ticket completes, unit tests, run phase) passed, and judges what those cannot: the ticket's own
"Done when" notes, its description and the remarks in its thread. Its findings become QA's comments on the ticket.
"""
import json

from ..core import guidance, store
from ..project import notes, tickets
from . import base, task_tools
from .briefs import user_notes
from .builder import phase_tool_hooks
from .runtime import run_agent
from .tools import ToolBox

TOOLS = ["list_files", "read_file", "search", "run_command", "run_tests", "run_app", *task_tools.NAMES[:2],
         "submit_verdict"]


def review_ticket(pid: str, tid: str, changed: list[str], round_info: str = "", should_stop=lambda: False,
                  meter: dict | None = None) -> dict:
    """The QA verdict on ticket `tid`: {passed, evidence, fix_instructions, ...}. A run that ends without
    submit_verdict is a FAIL."""
    p = store.load(pid)
    t = tickets.get(p, tid)
    if t is None:
        raise KeyError(tid)
    hooks = {**phase_tool_hooks(pid), **task_tools.hooks(pid, f"qa:{tid}", tid)}
    tb = ToolBox(store.workspace(pid), "reviewer", TOOLS, {k: hooks[k] for k in TOOLS if k in hooks},
                 guard=True)
    base.equip(tb, pid, "review")
    task = (f"Project: {p['name']}\nCONTRACT:\n{p['plan']['contract']}\n\nTICKET UNDER QA: {t['id']}: {t['title']}"
            f"\nRead it with read_task and read_comments first.\n\nFiles the worker changed:\n"
            + ("\n".join(f"- {f}" for f in changed) or "(none recorded)")
            + f"\n\nTHIS QA ROUND (acceptance checks / tests / run):\n{round_info or '(not available)'}"
            f"{notes.context(pid)}{user_notes(p)}{guidance.prompt(p, 'reviewer')}")
    res = run_agent(pid, f"qa:{tid}", base.system(pid, "review-ticket", tb),
                    task, tb, should_stop=should_stop, terminal="submit_verdict",
                    max_steps=30, meter=meter)
    if res["tool"] == "submit_verdict":
        verdict: dict = json.loads(res["result"])
        return verdict
    return {"passed": False, "evidence": f"QA did not reach a verdict: {res['result'][:300]}",
            "fix_instructions": "", "check_is_wrong": False, "outcome": "FAIL", "missing": "", "repro_steps": []}
