"""The supervisor: a read-only senior engineer who finds out why ONE ticket keeps failing for the same reason, before
its next worker run (app/loop/supervision.py decides when). Workers fix symptoms one run after another; the
supervisor steps back: it reads the ticket's failures, its thread (QA findings, reports, checkpoints), the code and
the tests, runs them, and names the root cause and a plan. The diagnosis is posted to the ticket and leads the next
worker's instruction.
"""
from ..project import tickets
from ..workspace import ticketwork
from . import task_tools
from .judge import TicketJudge


def history(t: dict) -> str:
    """The ticket's failures, oldest first, as the supervisor reads them."""
    rows = [f"{i}. {f['kind']}: {', '.join(f['keys']) or '(no detail)'}\n   {f['summary'][:300]}"
            for i, f in enumerate(t.get("failures") or [], 1)]
    return "\n".join(rows) or "(none recorded)"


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


class Supervisor(TicketJudge):
    """Its verdict is the diagnosis of stuck ticket `tid` ({cause, category, plan, evidence, question}). `common`: what
    the ticket's last failures had in common."""
    name = "supervisor"
    skills = ("diagnose",)
    tools = ("list_files", "read_file", "search", "run_command", "run_tests", *task_tools.NAMES[:2],
             "submit_diagnosis")
    terminal = "submit_diagnosis"

    def __init__(self, pid: str, tid: str, common: list[str], others: list[str] | None = None, **kw):
        super().__init__(pid, tid, **kw)
        self.common = common
        self.others = [o for o in others or [] if o != tid]  # tickets of the feature failing on the same (lanehalt)

    def task(self) -> str:
        p, t = self.project, self.ticket
        plan = p.get("plan") or {}
        return (f"Project: {p['name']}\nCONTRACT:\n{plan.get('contract', '')}\n\n"
                f"STUCK TICKET: {t['id']}: {t['title']}\nIt keeps failing on: {', '.join(self.common)}\n\n"
                f"FAILURE HISTORY (oldest first):\n{history(t)}\n\n{self.shared()}{self.changes()}"
                f"Test command: {(plan.get('test') or {}).get('command') or '(none)'}{self.rules()}")

    def shared(self) -> str:
        """The other tickets that fail for the same reason: the feature's lane is halted until the cause is fixed."""
        rows = []
        for tid in self.others:
            o = tickets.get(self.project, tid)
            if o is not None:
                rows.append(f"{tid}: {o['title']}\n{history(o)}")
        if not rows:
            return ""
        return ("OTHER TICKETS OF THIS FEATURE FAILING FOR THE SAME REASON (the lane is halted; the cause is shared):\n"
                + "\n\n".join(rows) + "\n\n")

    def changes(self) -> str:
        """What the ticket changed over all its runs: an earlier run's mistake looks like old code to the workers."""
        ws = self.workspace()
        base = ticketwork.start(ws, self.tid)
        files = ticketwork.changed(ws, base)
        if not files:
            return ""
        passed = (self.ticket.get("gate_baseline") or {}).get("tests") is True
        return (f"WHAT THIS TICKET CHANGED, all runs together (`git diff {base[:10]} -- <file>` shows a file's):\n"
                + "\n".join(files[:40])
                + ("\nAll unit tests PASSED before this ticket started: an older test that fails now fails because of "
                   "one of these changes." if passed else "") + "\n\n")

    def no_verdict(self, said: str) -> dict:
        return {"cause": f"the supervisor reached no diagnosis: {said}", "category": "unknown", "plan": "",
                "evidence": "", "question": ""}
