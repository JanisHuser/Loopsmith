"""The designer: writes the contract of one system as stubs (files, classes, typed signatures, empty bodies) for the
requirements of one story, and says which requirements each entry point serves. It answers disputed signatures.

It writes code only: no tests, no requirement or system files (ToolBox mode "designer"). The agent that draws mockups
is the UI designer (app/agents/ui_designer.py). Its finish is refused while the design is no contract: a function it
added has a body, a requirement it was given has no entry point, an entry point is no function, a placeholder of its
story is reached from no entry point. Whether the stubs fit the system file is checked by code, not here.
"""
import re
from collections.abc import Callable, Iterable

from ..core import store
from ..project import stub_plan
from ..project.stories import lines
from ..workspace import stubs
from . import access
from .base import ToolAgent
from .briefs import docs, file_tree

_AGREED = re.compile(r"^status:\s*(agreed|done)\s*$", re.M)
WIRING = 5  # the lines of body a designer may give a function it adds: an entry point that passes on to a stub
FINISH_REFUSALS = 3  # finishes refused over a design that is no contract before the run ends


class Designer(ToolAgent):
    """One design run for `system` (the name of its file) and `story` (its folder). extra: what it is told besides."""
    name = "designer"
    skills = ("design-stubs",)
    tools = ("list_files", "read_file", "write_file", "edit_file", "search", "run_command", "link_entry_point",
             "finish")
    access = "designer"

    def __init__(self, pid: str, system: str, story: str, extra: str = "", *, brief: str = "",
                 known: set[str] | None = None, needs: Iterable[str] = (), feature: str = "", **kw):
        """brief and known: for a project whose requirements are not files yet (project.json): the system and the
        story's requirements as text, and the requirement ids an entry point may be linked to. needs: the
        requirements this run must give an entry point (those no other system's run serves). feature: the id the
        skeleton's placeholders name the story by (F1), for a run that must leave none of them out."""
        super().__init__(pid, **kw)
        self.role = f"{self.name}:{system}"
        self.system_name, self.story, self.extra, self.feature = system, story, extra, feature
        self.brief, self.known, self.needs = brief, known, list(needs)
        self.links: dict[str, list[str]] = {}  # entry point -> the requirements it serves (<story>/<name>)
        self.before: dict[str, bool] | None = None  # the functions there were when the run began: name -> empty

    def hooks(self) -> dict[str, Callable[..., str]]:
        return {"link_entry_point": self.link_entry_point}

    def make_toolbox(self, **limits):
        tb = super().make_toolbox(**limits)
        if self.before is None:
            self.before = {f.name: f.empty for f in stubs.read(self.workspace())}
        tb.finish_gate, tb.max_refusals = self.check_finish, FINISH_REFUSALS
        return tb

    def bodies(self) -> dict[str, int]:
        """The functions this run gave a body that is more than wiring, each with its lines: they were empty, or not
        there, when the run began. A filled stub and code that was there keep their bodies."""
        ws, before, out = self.workspace(), self.before or {}, {}
        for f in stubs.read(ws):
            if f.empty or not before.get(f.name, True):
                continue
            body = stubs.body_of((ws / f.file).read_text(errors="replace"), f.symbol)
            if (n := len([ln for ln in body.splitlines() if ln.strip()])) > WIRING:
                out[f.name] = n
        return out

    def left_out(self) -> list[str]:
        """The placeholders of its story that no entry point reaches, its own and those of the designs before."""
        if not self.feature:
            return []
        before = (store.load(self.pid).get("stub_plan") or {}).get("links") or {}
        return stub_plan.left_out(stubs.read(self.workspace()), {*before, *self.links}, self.feature)

    def check_finish(self) -> tuple[bool, str]:
        """The finish gate: (True, "") for a contract, else (False, what is no contract yet and what to do)."""
        have = {f.name for f in stubs.read(self.workspace())}
        linked = {r for reqs in self.links.values() for r in reqs}
        found = [
            *(f"{name} has a body of {n} lines. You write the contract, not the code: keep its signature and "
              f"docstring and make the body `raise NotImplementedError` (edit_file). A builder fills it, against "
              f"tests of what its docstring says" for name, n in self.bodies().items()),
            *(f"the requirement {r} has no entry point: call link_entry_point with the function that serves it "
              f"(file:name) and {r}" for r in self.needs if r not in linked),
            *(f"the entry point {e} is no function of the project: link the function as file:name or "
              f"file:Class.method, with the path from the project's root" for e in sorted(self.links)
              if e not in have),
            *(stub_plan.say_left_out(n, self.feature) for n in self.left_out())]
        if not found:
            return True, ""
        return False, ("error: finish refused, the design is not a contract yet:\n"
                       + "\n".join(f"- {x}" for x in found) + "\nCorrect that, then call finish again.")

    def link_entry_point(self, entry, requirements) -> str:
        # a requirement is named <story>/<name>; the path of its file says the same
        names = [re.sub(rf"^(\./)?{access.REQUIREMENTS}/|\.md$", "", n.strip()) for n in lines(requirements)]
        if not str(entry).strip() or not names:
            return "error: give the entry point (file and name) and at least one requirement (<story>/<name>)"
        if self.known is not None:
            if unknown := [n for n in names if n not in self.known]:
                return (f"error: {', '.join(unknown)} is no requirement of this story. Link the requirements of "
                        f"your task by their ids: {', '.join(sorted(self.known))}.")
            names = []
        for name in names:
            file = self.workspace() / access.REQUIREMENTS / f"{name}.md"
            if not file.is_file():
                return (f"error: there is no requirement {name} ({access.REQUIREMENTS}/{name}.md). Name it as "
                        f"<story>/<name>; the requirements of your story are in the task.")
            if not _AGREED.search(file.read_text(errors="replace")):
                return f"error: {name} is still a draft: nothing is designed for it. Link the agreed requirements only."
        named = names or lines(requirements)  # by id, for a project whose requirements are not files
        self.links[str(entry).strip()] = named
        return f"linked {entry} to {', '.join(named)}"

    def task(self) -> str:
        if self.brief:
            return (f"Project: {self.project['name']}\n\n{self.brief}\n\nCURRENT FILES:\n"
                    f"{file_tree(self.pid, 3)}{self.extra}")
        ws = self.workspace()
        system = ws / access.ARCHITECTURE / f"{self.system_name}.md"
        described = system.read_text(errors="replace").strip() if system.is_file() else \
            "(it has no system file: keep to the code that exists)"
        return (f"Project: {self.project['name']}\n\nTHE SYSTEM ({self.system_name}):\n"
                f"{described}\n\nTHE STORY AND ITS REQUIREMENTS:\n"
                f"{docs(ws, f'{access.REQUIREMENTS}/{self.story}')}\n\nCURRENT FILES:\n{file_tree(self.pid, 3)}"
                f"{self.extra}")

    def design(self) -> dict:
        """{links, summary}: the entry points it linked and what it says it did. The stubs are in the workspace."""
        said = str(self.run()["result"] or "")
        return {"links": dict(self.links), "summary": said}

    def review_dispute(self, stub: str, reason: str) -> str:
        """Its answer to a disputed signature, in its words. Whether the signature changed shows in the code."""
        self.extra = (f"\n\nThe builder of {stub} disputes its signature:\n\"{reason}\"\n\nRead the stub, the "
                      f"requirement and what calls it. If the signature is wrong, change it and everything that uses "
                      f"it, and finish with what changed. If it is right, change nothing: finish with the reason, so "
                      f"the builder can fill it as it is.")
        self.__dict__.pop("toolbox", None)
        return str(self.run()["result"] or "")
