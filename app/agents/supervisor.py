"""The supervisor: a read-only senior engineer who finds out why ONE ticket keeps failing for the same reason, before
its next worker run (app/loop/supervision.py decides when). Workers fix symptoms one run after another; the
supervisor steps back: it reads the ticket's failures, its thread (QA findings, reports, checkpoints), the code and
the tests, runs them, and names the root cause and a plan. The diagnosis is posted to the ticket and leads the next
worker's instruction.
"""
import json

from ..core import guidance, store
from ..project import notes, tickets
from . import task_tools
from .briefs import user_notes
from .builder import phase_tool_hooks
from .runtime import run_agent
from .tools import ToolBox

SYSTEM = """You are the supervisor of an autonomous software team. ONE ticket keeps failing for the same reason: its
workers tried several times and failed on the same tests, checks or errors each time. Find out WHY before anyone
tries again. You are read-only: you never change code, tests or the environment.

- Read the ticket with read_task, its thread with read_comments (QA findings, the workers' reports and
  checkpoints), and the failure history below. Then read the code and the tests involved, and run them (run_tests
  with a target, run_command) to see the failure yourself.
- Look for what a worker fixing symptoms misses:
  - tests that contradict each other or the contract (two test files for one module that expect different
    interfaces; a test that asserts behaviour the requirement does not ask for): category "tests";
  - a package or tool missing from the environment (ModuleNotFoundError, command not found): "environment";
  - the ticket asks for something that contradicts the contract or another requirement: "requirement";
  - the work is more than one run can do: "too_big";
  - only the user can decide (an ambiguous requirement, a trade-off): "needs_user", with the question;
  - otherwise the implementation is wrong in a way the workers kept missing: "code".
- Be concrete: files, functions, test names, the line that fails, and why each earlier attempt did not fix it.
- The plan is for the next worker: numbered steps, what to change where, what to leave alone, how to verify. A
  worker can fix the environment, dispute a locked check, split its ticket, and delete a unit test file that
  contradicts another one (allow_rewrite), but it never weakens a test to make it pass.
- Finish by calling submit_diagnosis."""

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
    task = (f"Project: {p['name']}\nCONTRACT:\n{(p.get('plan') or {}).get('contract', '')}\n\n"
            f"STUCK TICKET: {t['id']}: {t['title']}\nIt keeps failing on: {', '.join(common)}\n\n"
            f"FAILURE HISTORY (oldest first):\n{history(t)}\n\n"
            f"Test command: {((p.get('plan') or {}).get('test') or {}).get('command') or '(none)'}"
            f"{notes.context(pid)}{user_notes(p)}{guidance.prompt(p, 'reviewer')}")
    res = run_agent(pid, f"supervisor:{tid}", SYSTEM, task, tb, should_stop=should_stop, terminal="submit_diagnosis",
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
