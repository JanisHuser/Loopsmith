"""The designer: writes the contract of one system as stubs (files, classes, typed signatures, empty bodies) for the
requirements of one story, and says which requirements each entry point serves. It answers disputed signatures.
What a signature cannot say it states in contract lines above the function (workspace/contracts.py): `@serves`,
`@calls`, `@refuses`. The links of the stub plan are read from the `@serves` lines.

It writes code only: no tests, no requirement or system files (ToolBox mode "designer"). The agent that draws mockups
is the UI designer (app/agents/ui_designer.py). Its finish is refused while the design is no contract: a function it
added has a body, a requirement it was given has no entry point, a placeholder of its story is reached from no entry
point, a contract line is none, a refusal a requirement asks for is stated nowhere. Whether the stubs keep to the
layers of their system is checked by the loop (workspace/layers.py).
"""
import json
import re
from collections.abc import Iterable

from ..core import guidance, store
from ..project import mockups, notes, stub_plan
from ..workspace import stubs
from . import access
from .base import ToolAgent
from .briefs import docs, file_tree, user_notes

_AGREED = re.compile(r"^status:\s*(agreed|done)\s*$", re.M)
_REFUSED = re.compile(r"(?:→|->)\s*(?:.*\b)?refused\b", re.I)  # an example whose result is a refusal
WIRING = 5  # the lines of body a designer may give a function it adds: an entry point that passes on to a stub
LISTED = 12  # the functions a refusal lists as where a contract line can go
FINISH_REFUSALS = 3  # finishes refused over a design that is no contract before the run ends


def _lines(body: str) -> int:
    return len([ln for ln in body.splitlines() if ln.strip()])


class Designer(ToolAgent):
    """One design run for `system` (the name of its file) and `story` (its folder). extra: what it is told besides."""
    name = "designer"
    skills = ("design-stubs",)
    tools = ("list_files", "read_file", "write_file", "edit_file", "search", "run_command", "finish")
    access = "designer"

    def __init__(self, pid: str, system: str, story: str, extra: str = "", *, plan: str = "",
                 needs: Iterable[str] = (), feature: str = "", **kw):
        """plan: what describes the system of a project without an agreed system file. needs: the requirements this
        run must give an entry point (those no other system's run serves). feature: the id the skeleton's placeholders
        name the story by (F1), for a run that must leave none of them out."""
        super().__init__(pid, **kw)
        self.role = f"{self.name}:{system}"
        self.system_name, self.story, self.extra, self.feature = system, story, extra, feature
        self.plan, self.needs = plan, list(needs)
        self.links: dict[str, list[str]] = {}  # entry point -> the requirements it serves (<story>/<name>)
        self.made: set[str] = set()  # the functions whose body its finish gate took out again
        self.before: dict[str, str] | None = None  # the functions there were when the run began: name -> body

    def make_toolbox(self, **limits):
        tb = super().make_toolbox(**limits)
        if self.before is None:
            self.before = {f.name: self._body(f) for f in stubs.read(self.workspace())}
        tb.finish_gate, tb.max_refusals = self.check_finish, FINISH_REFUSALS
        return tb

    def _body(self, f: stubs.Found) -> str:
        return "" if f.empty else stubs.body_of((self.workspace() / f.file).read_text(errors="replace"), f.symbol)

    def bodies(self) -> dict[str, int]:
        """The functions this run gave a body that is no wiring, each with its lines. Wiring passes on: it is short and
        calls a function of the project. When the run began they were not there, empty, or short themselves (the
        skeleton's `main` that only passes: an 8B wrote the whole calculator into it; in the next build it added
        `add` with `return a + b`, and both stories had no stub). A filled stub and code that was there keep their
        bodies, and so does what the run did not touch."""
        before, out = self.before or {}, {}
        for f in stubs.read(self.workspace()):
            was, body = before.get(f.name), self._body(f)
            if f.empty or body == was or (was is not None and _lines(was) > WIRING):
                continue
            if (n := _lines(body)) > WIRING or not f.calls:
                out[f.name] = n
        return out

    def left_out(self) -> list[str]:
        """The placeholders of its story that no entry point reaches, its own and those of the designs before."""
        if not self.feature:
            return []
        before = (store.load(self.pid).get("stub_plan") or {}).get("links") or {}
        return stub_plan.left_out(stubs.read(self.workspace()), {*before, *self.links}, self.feature)

    def served(self) -> list[str]:
        """Take the `@serves` lines of the code as the links of this run. Returns what is wrong with them: a line
        that names no requirement of the story, or one that is still a draft."""
        ws, wrong = self.workspace(), []
        for f in stubs.read(ws):
            good = []
            for r in f.contract.serves:
                if why := self._no_requirement(r):
                    if f.name not in (self.before or {}):  # one of an earlier story is that story's to correct
                        wrong.append(f"`@serves {r}` above {f.name}: {why}")
                else:
                    good.append(r)
            if good:
                have = self.links.setdefault(f.name, [])
                have += [r for r in good if r not in have]
        return wrong

    def _no_requirement(self, name: str) -> str:
        """Why nothing can be designed for this requirement, '' when it can."""
        file = self.workspace() / access.REQUIREMENTS / f"{name}.md"
        if not file.is_file():
            return (f"there is no requirement {name} ({access.REQUIREMENTS}/{name}.md). Name it as <story>/<name>; "
                    f"the requirements of your story are in the task.")
        if not _AGREED.search(file.read_text(errors="replace")):
            return f"{name} is still a draft: nothing is designed for it. Name the agreed requirements only."
        return ""

    def new_stubs(self) -> list[stubs.Found]:
        """The empty functions this run added: they were not there when it began."""
        before = self.before or {}
        return [f for f in stubs.read(self.workspace()) if f.empty and f.name not in before]

    def emptied(self) -> list[str]:
        """Takes the bodies this run wrote out again, and says so: the contract has no bodies, and code can see that
        without asking. (An 8B was refused for a body, for a type and for a link at once, emptied the body in two
        refusals, and its run ended at the third.)"""
        ws, out = self.workspace(), []
        for name, n in self.bodies().items():
            file, symbol = name.split(":")
            path = ws / file
            path.write_text(stubs.emptied(path.read_text(errors="replace"), file, symbol))
            self.made.add(name)
            out.append(f"{name} had a body of {n} line(s). You write the contract, not the code, so it is a stub "
                       f"again: its signature and docstring stay, a builder writes the body against tests. Leave it "
                       f"empty")
        return out

    def untyped(self) -> list[str]:
        """The stubs of this run whose signature leaves a type out, each with what to write: those it added, and
        the empty functions it made entry points of its requirements. (An 8B designed `def main():`
        for a calculator of the command line; the test of it called `main()` twice and expected two sums.)"""
        ws, out, before = self.workspace(), [], self.before or {}
        mine = [f for f in stubs.read(ws) if f.empty and (  # the skeleton's too, as entry points or emptied here
            f.name not in before or f.name in self.made
            or any(r in self.needs for r in self.links.get(f.name, [])))]
        for f in mine:
            if missing := stubs.untyped((ws / f.file).read_text(errors="replace"), f.symbol):
                out.append(f"{f.name} has no type for {', '.join(missing)}. A stub says what it takes and what it "
                           f"gives: every parameter with its type, and `-> <type>` (edit_file its first line). What "
                           f"it works on is a parameter (the arguments of a command line, a request), never "
                           f"something it fetches itself: a test calls it with values and checks what it returns")
        return out

    def unstated(self) -> list[str]:
        """What the new stubs leave out of their contract lines: what one calls, said in the docstring instead; a
        refusal a requirement asks for through its entry point, stated nowhere."""
        ws, out = self.workspace(), []
        for f in self.new_stubs():
            if f.docstring_calls and not f.contract.calls:
                out.append(f"{f.name} names what it calls in a `Calls:` line of its docstring. Say it in a contract "
                           f"line above the function instead (`# @calls <the names>`, above its decorators, no empty "
                           f"line in between) and delete the `Calls:` line")
            if f.contract.refuses:
                continue
            for r in self.links.get(f.name, []):
                file = ws / access.REQUIREMENTS / f"{r}.md"
                text = file.read_text(errors="replace") if file.is_file() else ""
                if example := next((ln.strip("- ").strip() for ln in text.splitlines() if _REFUSED.search(ln)), ""):
                    out.append(f"{f.name} serves {r}, whose example \"{example}\" is a refusal, and states none. "
                               f"Say what the caller gets and when in a contract line above the function: "
                               f"`# @refuses <an exception's name or a status> when <the case>`, one line per case")
                    break
        return out

    def _how_to_link(self, requirement: str) -> str:
        """The edit that links a requirement, spelled out with the functions there are. (An 8B was told "directly
        above the function" in four runs and wrote the line at the top of the file each time.)"""
        found = stubs.read(self.workspace())[:LISTED]
        line = f"# @serves {requirement}"
        if not found:
            return ("There is no function yet: write the one a caller uses for this requirement (typed, with a "
                    "docstring, its body `raise NotImplementedError`), with this line directly above it.")
        if len(found) == 1:
            f, first = found[0], stubs.head(found[0])
            return (f"The only function there is: {f.name}. If it is what a caller uses for this requirement: "
                    f"edit_file(path={json.dumps(f.file)}, old={json.dumps(first)}, "
                    f"new={json.dumps(line + chr(10) + first)}). If it is not, write that function first.")
        rows = "; ".join(f"{f.file}: `{stubs.head(f)}`" for f in found)
        return (f"The functions there are, each by its first line: {rows}. For the one a caller uses for this "
                f"requirement: edit_file with `old` that first line, and `new` the contract line, a line break and "
                f"that first line again. If none of them is it, write that function first.")

    def check_finish(self) -> tuple[bool, str]:
        """The finish gate: (True, "") for a contract, else (False, what is no contract yet and what to do)."""
        ws = self.workspace()
        told = self.emptied()
        wrong = self.served()
        linked = {r for reqs in self.links.values() for r in reqs}
        found = [
            *stubs.contract_problems(ws),
            *wrong,
            *self.unstated(),
            *self.untyped(),
            *(f"the requirement {r} has no entry point: write the contract line `# @serves {r}` directly above "
              f"the function that serves it (above its decorators). {self._how_to_link(r)}"
              for r in self.needs if r not in linked),
            *(stub_plan.say_left_out(n, self.feature) for n in self.left_out())]
        if not found:
            return True, ""
        return False, ("error: finish refused, the design is not a contract yet:\n"
                       + "\n".join(f"- {x}" for x in found) + "\nCorrect that, then call finish again."
                       + ("\nDone for you, nothing to correct there:\n" + "\n".join(f"- {x}" for x in told)
                          if told else ""))

    def task(self) -> str:
        p, ws = self.project, self.workspace()
        system = ws / access.ARCHITECTURE / f"{self.system_name}.md"
        described = system.read_text(errors="replace").strip() if system.is_file() else self.plan or \
            "(it has no system file: keep to the code that exists)"
        return (f"Project: {p['name']}\n\nTHE SYSTEM ({self.system_name}):\n"
                f"{described}\n\nTHE STORY AND ITS REQUIREMENTS:\n"
                f"{docs(ws, f'{access.REQUIREMENTS}/{self.story}')}\n\nCURRENT FILES:\n{file_tree(self.pid, 3)}"
                f"{notes.context(self.pid)}{mockups.context(self.pid)}{user_notes(p)}{guidance.prompt(p, 'designer')}"
                f"{self.extra}")

    def design(self) -> dict:
        """{links, summary}: the entry points it linked and what it says it did. The stubs are in the workspace."""
        said = str(self.run()["result"] or "")
        self.served()  # a run that ended on refused finishes still leaves the links its code states
        return {"links": dict(self.links), "summary": said}

    def review_dispute(self, stub: str, reason: str) -> str:
        """Its answer to a disputed signature, in its words. Whether the signature changed shows in the code."""
        self.extra = (f"\n\nThe builder of {stub} disputes its signature:\n\"{reason}\"\n\nRead the stub, the "
                      f"requirement and what calls it. If the signature is wrong, change it and everything that uses "
                      f"it, and finish with what changed. If it is right, change nothing: finish with the reason, so "
                      f"the builder can fill it as it is.")
        self.__dict__.pop("toolbox", None)
        return str(self.run()["result"] or "")
