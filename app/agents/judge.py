"""Judges: read-only agents that end with a verdict (the reviewer, the ticket QA, the supervisor). They run on their
own, never in the conversation that wrote the code, and whatever their commands change is undone. A judge that gives no
verdict has failed itself, not the work it judges: it runs once more, and after that the user is asked."""
import json
from collections.abc import Callable
from typing import ClassVar

from ..core import guidance
from ..project import notes, tickets
from . import task_tools
from .base import ToolAgent
from .briefs import user_notes
from .builder import phase_tool_hooks


RUNS = 2  # how often a judge runs when it gives no verdict


class Judge(ToolAgent):
    access, guard, job, max_steps = "reviewer", True, "review", 30
    terminal = "submit_verdict"
    options: ClassVar = {"verdict": True}

    def hooks(self) -> dict[str, Callable[..., str]]:
        return phase_tool_hooks(self.pid)

    def rules(self) -> str:
        """What every judge reads after its case: the project's notes, the user's wishes and the guidance."""
        return f"{notes.context(self.pid)}{user_notes(self.project)}{guidance.prompt(self.project, 'reviewer')}"

    def verdict(self) -> dict:
        res: dict = {}
        for _ in range(RUNS):
            self.__dict__.pop("toolbox", None)  # each run starts fresh
            res = self.run()
            if res["tool"] == self.terminal:
                out: dict = json.loads(res["result"])
                return out
            if self.should_stop():
                break
        return self.no_verdict(str(res["result"])[:300])

    def no_verdict(self, said: str) -> dict:
        """What stands in for the verdict when there is none: not passed, and for the user to decide."""
        return {"passed": False, "evidence": f"{self.name} did not reach a verdict: {said}", "fix_instructions": "",
                "check_is_wrong": False, "outcome": "NEEDS_REVIEW", "no_verdict": True, "repro_steps": [],
                "missing": f"The {self.name} gave no verdict in {RUNS} runs ({said[:120]}). Look at it yourself: is "
                           f"it done? Say yes, or what is missing."}


class TicketJudge(Judge):
    """A judge of one ticket, which it reads with the task tools."""

    def __init__(self, pid: str, tid: str, **kw):
        super().__init__(pid, **kw)
        self.role = f"{self.name}:{tid}"
        self.tid = tid

    @property
    def ticket(self) -> dict:
        t = tickets.get(self.project, self.tid)
        if t is None:
            raise KeyError(self.tid)
        return t

    def hooks(self) -> dict[str, Callable[..., str]]:
        return {**super().hooks(), **task_tools.hooks(self.pid, self.role, self.tid)}
