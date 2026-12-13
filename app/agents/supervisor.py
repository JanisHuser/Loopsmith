"""The supervisor: a read-only senior engineer who finds out why ONE ticket keeps failing for the same reason, before
its next worker run (app/loop/supervision.py decides when). Workers fix symptoms one run after another; the
supervisor steps back: it reads the ticket's failures, its thread (QA findings, reports, checkpoints), the code and
the tests, runs them, and names the root cause and a plan. The diagnosis is posted to the ticket and leads the next
worker's instruction.
"""
import json

from ..core import guidance, store
from ..project import notes, tickets
from . import base, task_tools
from .briefs import user_notes
from .builder import phase_tool_hooks
from .runtime import run_agent
from .tools import ToolBox

TOOLS = ["list_files", "read_file", "search", "run_command", "run_tests", *task_tools.NAMES[:2], "submit_diagnosis"]


def history(t: dict) -> str:
    """The ticket's failures, oldest first, as the supervisor reads them."""
    rows = [f"{i}. {f['kind']}: {', '.join(f['keys']) or '(no detail)'}\n   {f['summary'][:300]}"
            for i, f in enumerate(t.get("failures") or [], 1)]
    return "\n".join(rows) or "(none recorded)"


def diagnose(pid: str, tid: str, common: list[str], should_stop=lambda: False, meter: dict | None = None) -> dict:
    """The diagnosis of stuck ticket `tid` ({cause, category, plan, evidence, question}). `common`: what its last
    failures had in common. A run that ends without submit_diagnosis gives category "unknown"."""
    p = store.load(pid)
    t = tickets.get(p, tid)
    if t is None:
        raise KeyError(tid)
    hooks = {**phase_tool_hooks(pid), **task_tools.hooks(pid, f"supervisor:{tid}", tid)}
    tb = ToolBox(store.workspace(pid), "reviewer", TOOLS, {k: hooks[k] for k in TOOLS if k in hooks},
                 guard=True)
    base.equip(tb, pid, "review")
    task = (f"Project: {p['name']}\nCONTRACT:\n{(p.get('plan') or {}).get('contract', '')}\n\n"
            f"STUCK TICKET: {t['id']}: {t['title']}\nIt keeps failing on: {', '.join(common)}\n\n"
            f"FAILURE HISTORY (oldest first):\n{history(t)}\n\n"
            f"Test command: {((p.get('plan') or {}).get('test') or {}).get('command') or '(none)'}"
            f"{notes.context(pid)}{user_notes(p)}{guidance.prompt(p, 'reviewer')}")
    res = run_agent(pid, f"supervisor:{tid}", base.system(pid, "diagnose", tb),
                    task, tb, should_stop=should_stop, terminal="submit_diagnosis",
                    max_steps=30, meter=meter)
    if res["tool"] == "submit_diagnosis":
        out: dict = json.loads(res["result"])
        return out
    return {"cause": f"the supervisor reached no diagnosis: {str(res['result'])[:300]}", "category": "unknown",
            "plan": "", "evidence": "", "question": ""}


def text(d: dict, common: list[str]) -> str:
    """The diagnosis as the ticket comment the next worker reads."""
    parts = [f"Diagnosis ({d['category']}): this ticket kept failing on {', '.join(common)}.",
             f"Root cause: {d['cause']}"]
    if d.get("evidence"):
        parts.append(f"Evidence: {d['evidence']}")
    if d.get("plan"):
        parts.append(f"Plan:\n{d['plan']}")
    if d.get("question"):
        parts.append(f"Question for the user: {d['question']}")
    return "\n\n".join(parts)
