"""The Reviewer: a strict, read-only QA engineer who decides whether one requirement is met (PASS / FAIL /
NEEDS REVIEW), with evidence and fix instructions for the builder."""
import json

from ..core import guidance, store
from ..project import notes
from . import base
from .briefs import req_brief, user_notes
from .builder import phase_tool_hooks
from .runtime import run_agent
from .tools import ToolBox

TOOLS = ["list_files", "read_file", "search", "run_command", "run_tests", "run_app", "submit_verdict"]


def review(pid: str, req: dict, check_out: str, round_info: str = "", should_stop=lambda: False,
           meter: dict | None = None) -> dict:
    """The reviewer's verdict on `req`: {passed, outcome, evidence, fix_instructions, check_is_wrong, missing,
    repro_steps}. A run that ends without submit_verdict is a FAIL."""
    p = store.load(pid)
    hooks = phase_tool_hooks(pid)
    tb = ToolBox(store.workspace(pid), "reviewer", TOOLS, {k: hooks[k] for k in ("run_tests", "run_app")},
                 guard=True)
    base.equip(tb, pid, "review")
    task = (f"Project: {p['name']}\nCONTRACT:\n{p['plan']['contract']}\n\nREQUIREMENT UNDER REVIEW:\n"
            f"{req_brief(req)}\n\nAutomated check result:\n{check_out or '(no automated check)'}"
            f"\n\nTHIS ROUND (test / run / static analysis):\n{round_info or '(not available)'}"
            f"{notes.context(pid)}{user_notes(p)}{guidance.prompt(p, 'reviewer')}")
    res = run_agent(pid, f"reviewer:{req['id']}", base.system(pid, "review-requirement", tb), task, tb,
                    should_stop=should_stop, terminal="submit_verdict", max_steps=30, meter=meter)
    if res["tool"] == "submit_verdict":
        return json.loads(res["result"])
    return {"passed": False, "evidence": f"reviewer did not reach a verdict: {res['result'][:300]}",
            "fix_instructions": "", "check_is_wrong": False, "outcome": "FAIL", "missing": "", "repro_steps": []}
