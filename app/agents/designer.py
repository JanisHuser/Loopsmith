"""The designer: writes the contract of one system as stubs (files, classes, typed signatures, empty bodies) for the
requirements of one story, and says which requirements each entry point serves. It answers disputed signatures.

It writes code only: no tests, no requirement or system files (ToolBox mode "designer"). The agent that draws mockups
is the UI designer (app/agents/ui_designer.py). Whether the stubs fit the system file, and that every requirement has
an entry point, is checked by code, not here.
"""
import re
from collections.abc import Callable

from ..project.stories import lines
from . import access
from .base import ToolAgent
from .briefs import docs, file_tree

_AGREED = re.compile(r"^status:\s*(agreed|done)\s*$", re.M)


class Designer(ToolAgent):
    """One design run for `system` (the name of its file) and `story` (its folder). extra: what it is told besides."""
    name = "designer"
    skills = ("design-stubs",)
    tools = ("list_files", "read_file", "write_file", "edit_file", "search", "run_command", "link_entry_point",
             "finish")
    access = "designer"

    def __init__(self, pid: str, system: str, story: str, extra: str = "", *, brief: str = "",
                 known: set[str] | None = None, **kw):
        """brief and known: for a project whose requirements are not files yet (project.json): the system and the
        story's requirements as text, and the requirement ids an entry point may be linked to."""
        super().__init__(pid, **kw)
        self.role = f"{self.name}:{system}"
        self.system_name, self.story, self.extra = system, story, extra
        self.brief, self.known = brief, known
        self.links: dict[str, list[str]] = {}  # entry point -> the requirements it serves (<story>/<name>)

    def hooks(self) -> dict[str, Callable[..., str]]:
        return {"link_entry_point": self.link_entry_point}

    def link_entry_point(self, entry, requirements) -> str:
        names = lines(requirements)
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
        self.links[str(entry).strip()] = lines(requirements)
        return f"linked {entry} to {', '.join(lines(requirements))}"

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
