"""The ticket QA engineer: decides whether ONE ticket a worker just finished is done (PASS / FAIL), read-only.

It runs right after the deterministic part of the ticket's QA (app/loop/ticket_qa.py: acceptance checks of the
requirements the ticket completes, unit tests, run phase) passed, and judges what those cannot: the ticket's own
"Done when" notes, its description and the remarks in its thread. Its findings become QA's comments on the ticket.
"""
from ..project import feature_plan
from . import task_tools
from .judge import TicketJudge


class TicketQA(TicketJudge):
    """Its verdict on ticket `tid`: {passed, evidence, fix_instructions, ...}."""
    name = "qa"
    skills = ("review-ticket",)
    tools = ("list_files", "read_file", "search", "run_command", "run_tests", "run_app", *task_tools.NAMES[:2],
             "submit_verdict")

    def __init__(self, pid: str, tid: str, changed: list[str], round_info: str = "", **kw):
        super().__init__(pid, tid, **kw)
        self.changed, self.round_info = changed, round_info

    def task(self) -> str:
        p, t = self.project, self.ticket
        return (f"Project: {p['name']}\nCONTRACT:\n{p['plan']['contract']}\n\nTICKET UNDER QA: {t['id']}: {t['title']}"
                f"\nRead it with read_task and read_comments first.\n\nFiles the worker changed:\n"
                + ("\n".join(f"- {f}" for f in self.changed) or "(none recorded)")
                + f"\n\nTHIS QA ROUND (acceptance checks / tests / run):\n{self.round_info or '(not available)'}"
                + feature_plan.others_work(p["plan"], self.own_requirements(p, t)) + self.rules())

    @staticmethod
    def own_requirements(p: dict, t: dict) -> list[str]:
        """The requirements of the ticket's feature: what the other features do is not the ticket's."""
        feature = next((s for s in p["plan"].get("features") or [] if s["id"] == t["feature"]), None)
        return [*(feature["requirements"] if feature else []), *t["requirements"]]
