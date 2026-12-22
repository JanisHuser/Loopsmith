"""Who fills a stub: the leaf builder (one call, no tools: the body) and, when that failed, a worker with tools on the
stub's file alone. Neither changes a signature or a test: a worker disputes them, and the designer or the Verifier
answers in the same run. Putting the body into the file and the gate are code's (app/loop/stubfill.py), not theirs.
"""
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from ..core import config, llm
from ..workspace import stubs
from . import access
from .base import OneShot
from .builder import DISPUTES, Builder
from .tools import ToolBox


@dataclass(frozen=True)
class Stub:
    name: str  # file and name: "recipes/scale.py:scale"
    file: str  # workspace-relative
    source: str  # the stub as it is in the file: signature, docstring, empty body
    signatures: str  # the signatures of its system: the same text for every stub of the system
    tests: str  # its locked tests and the command that runs them

    def brief(self, failure: str = "") -> str:
        """The tests, the last try, then the stub: what is written stands last (measured: benchmarks/results)."""
        last = f"THE GATE'S OUTPUT OF THE LAST TRY:\n{failure}\n\n" if failure else ""
        return (f"ITS TESTS:\n{self.tests}\n\n{last}YOUR STUB ({self.name}):\n{self.source}\n\n"
                f"Write the body of `{self.name.split(':')[-1]}`.")


class LeafBuilder(OneShot):
    name = "leaf"
    skills = ("fill-stub",)

    def fill(self, stub: Stub, failure: str = "", big: bool = False) -> str:
        """The body of `stub`, in one call: no retry here, a failed try is the next step of the ladder. ValueError
        when the answer holds no body (workspace.stubs.body_from says why). The system prompt (the skill, then the
        system's signatures) is the same for every stub of a system, so the model server can reuse it. failure: the
        gate's output or the Reviewer's finding of the last try; big: the designer's model instead of the leaf's."""
        system = f"{self.skill_text(self.skills[0])}\n\nSIGNATURES OF THE SYSTEM:\n{stub.signatures}"
        reply = llm.chat([{"role": "system", "content": system}, {"role": "user", "content": stub.brief(failure)}],
                         model=config.model_for("designer") if big else None,
                         meter={"pid": self.pid, "role": f"{self.name}:{stub.name}"})
        return stubs.body_from(str(reply["content"]), stub.name.split(":")[-1])


class StubWorker(Builder):
    """A worker with tools on one stub. disputes: {"dispute_signature": ..., "dispute_test": ...}, each (reason) ->
    the answer of the designer or the Verifier; a tool that is not given is not offered."""
    skills = ("repair-stub",)

    def __init__(self, pid: str, stub: Stub, failure: str = "", *,
                 disputes: dict[str, Callable[[str], str]] | None = None, **kw):
        super().__init__(pid, role=f"builder:{stub.name}", **kw)
        self.stub, self.failure = stub, failure
        self.answers = disputes or {}
        self.asked: Counter[str] = Counter()

    def first_skills(self) -> list[str]:
        return list(self.skills)

    def task(self) -> str:
        return (f"Project: {self.project['name']}\n\nSIGNATURES OF THE SYSTEM:\n{self.stub.signatures}\n\n"
                f"=== YOUR TASK ===\n{self.stub.brief(self.failure)}")

    def grants(self) -> dict[str, Callable[..., str]]:
        return {name: self._dispute(name) for name in self.answers}

    def _dispute(self, name: str) -> Callable[..., str]:
        def ask(reason, stub="") -> str:  # it works on one stub: naming it changes nothing
            if self.asked[name] >= DISPUTES:
                return (f"error: this was reviewed {DISPUTES} times and stays as it is. Fill the stub as it is; if "
                        f"you cannot, call finish and say exactly what is missing")
            self.asked[name] += 1
            return self.answers[name](str(reason))
        return ask

    def make_toolbox(self, **limits) -> ToolBox:
        tb = super().make_toolbox(writable={self.stub.file}, **limits)
        tb.outside = access.STUB_HINT
        return tb
