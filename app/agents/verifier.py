"""The Verifier: an independent QA engineer who writes the locked acceptance test of one requirement.

It writes only under .loopsmith/acceptance/ (ToolBox mode "verifier") and registers the check command; the builder
can read these tests but never change them. It also reviews checks the builder disputes.
"""
import re
from pathlib import Path

from ..core import store
from ..project import checkrules, notes
from ..workspace.shell import PROTECTED
from .base import ToolAgent
from .briefs import req_brief, user_notes

ACCEPTANCE = f"{PROTECTED}/acceptance/"
_ACCEPTANCE_PATH = re.compile(rf"{re.escape(PROTECTED)}/acceptance(?:/[\w./-]*)?")
_NO_TEST = {"echo", "printf", "true", ":", "cd", "exit", "sleep", "pwd", "ls", "cat"}


def hollow(command: str, ws: Path | None = None) -> str:
    """Why `command` checks nothing ('' when it may): REQ-1's locked check was `echo "... acceptance tests are properly
    structured ..."`, which passes whatever the code does. A command that runs only echo, cd, true and the like tests
    nothing; with `ws`, a test it names under .loopsmith/acceptance must exist there too."""
    firsts = [seg.split()[0] for seg in re.split(r"&&|\|\||[;|\n]", command or "") if seg.split()]
    if all(f in _NO_TEST for f in firsts):
        ran = ", ".join(dict.fromkeys(firsts)) or "nothing"
        return f"it runs {ran} and no test, so it passes whatever the code does"
    named = _ACCEPTANCE_PATH.findall(command)
    if ws is not None and named and not any((ws / n.split("::", 1)[0]).exists() for n in named):
        return f"{', '.join(dict.fromkeys(named))} does not exist: write the test first (write_file)"
    if "pytest" in firsts or re.search(r"\bpytest\b", command or ""):
        for n in named:
            file = n.split("::", 1)[0].rsplit("/", 1)[-1]
            if file.endswith(".py") and "." in file[:-3]:  # the recipe manager's req_4.test.py: "No module named req_4"
                good = "test_" + re.sub(r"\W", "_", re.sub(r"\.?test$|^test_", "", file[:-3]))
                return (f"pytest cannot import {file}: a Python test file's name may have no dot but the one of .py. "
                        f"Write the test as {ACCEPTANCE}{good}.py (write_file) and register that")
    return ""


OUTPUT_SHOWN = 2500
FINISH_REFUSALS = 3  # finishes refused over a check that cannot count before the run ends


def _last_output(req: dict) -> str:
    """What the requirement's check printed in the last verification round, for the one who looks at the check."""
    out = (((req.get("result") or {}).get("check") or {}).get("output") or "").strip()
    return f"\n\nWhat the check printed when it last ran:\n{out[-OUTPUT_SHOWN:]}" if out else ""


def dispute_note(req: dict, reason: str) -> str:
    """What the verifier is told when the builder (or a reviewer) disputes the requirement's check."""
    return (f"\n\nThe builder disputes the existing check ({(req.get('check') or {}).get('command')}):\n"
            f"\"{reason}\"{_last_output(req)}\n\nRe-read the requirement and contract. If the check is wrong, fix "
            f"it and register it again. If the check is right, do NOT weaken it: call finish explaining why, so the "
            f"builder can fix the code instead.")


def flaw_note(req: dict, found: list[str]) -> str:
    """What the verifier is told when the requirement's check breaks the rules of a check (project/checkrules.py): it
    cannot pass whatever the code does."""
    return (f"\n\nTHE EXISTING CHECK ({(req.get('check') or {}).get('command')}) CANNOT PASS, whatever the code "
            f"does:\n{checkrules.note(found)}{_last_output(req)}\n\nWrite the check again so that none of this "
            f"holds, keeping what it tests (every acceptance criterion). The code may exist by now: read it to see "
            f"how it is called, never to copy what it does into the expectations. Run the test once and register "
            f"the new check.")


class Verifier(ToolAgent):
    """The author of the acceptance test of `req`. extra: what it is told besides, e.g. why a check is disputed."""
    name = "verifier"
    skills = ("acceptance-tests",)
    tools = ("list_files", "read_file", "write_file", "edit_file", "search", "run_command", "register_check", "finish")
    access = "verifier"

    def __init__(self, pid: str, req: dict, extra: str = "", **kw):
        super().__init__(pid, **kw)
        self.role = f"{self.name}:{req['id']}"
        self.req, self.extra = req, extra
        self.registered: dict = {}

    def hooks(self):
        return {"register_check": self.register_check}

    def make_toolbox(self, **limits):
        tb = super().make_toolbox(**limits)
        tb.finish_gate, tb.max_refusals = self.check_finish, FINISH_REFUSALS
        return tb

    def _flaws(self, command: str, strict: bool) -> list[str]:
        root = self.toolbox.root
        if why := hollow(command, root):
            return [why]
        return checkrules.flaws(self.req, command, checkrules.sources(root, command), self.project.get("plan") or {},
                                checkrules.stacks(root), strict=strict)

    def check_finish(self) -> tuple[bool, str]:
        """Whether the check that counts after this run still meets the rules: the one it registered, or the
        requirement's own when it registered none (a test file can be changed after register_check, and a check
        that cannot pass cannot be upheld either). (passed, the refusal)."""
        command = (self.registered or self.req.get("check") or {}).get("command") or ""
        bad = self._flaws(command, strict=bool(self.registered)) if command else []
        if not bad:
            return True, ""
        return False, (f"error: finish refused: the check `{command}` cannot count as it is now:\n"
                       f"{checkrules.note(bad)}\nCorrect the test file (write_file, edit_file), run it once and call "
                       f"register_check with its command; then finish.")

    def register_check(self, req_id, command, description="") -> str:
        if req_id != self.req["id"]:
            return f"error: you are working on {self.req['id']} only"
        if why := hollow(command, self.toolbox.root):
            return (f"error: not registered: {why}. Register the command that runs the test you wrote, e.g. "
                    f"`node --test {ACCEPTANCE}req_1.test.mjs` or `python -m pytest -q {ACCEPTANCE}test_req_1.py`.")
        if bad := checkrules.flaws(self.req, command, checkrules.sources(self.toolbox.root, command),
                                   self.project.get("plan") or {}, checkrules.stacks(self.toolbox.root), strict=True):
            return (f"error: not registered, the check cannot count as it is:\n{checkrules.note(bad)}\nCorrect the "
                    f"test file (write_file, edit_file), run it once, then call register_check again.")
        self.registered = {"command": command, "description": description}
        return f"check registered for {req_id}: {command}"

    def task(self) -> str:
        p = self.project
        return (f"Project: {p['name']}\nStack: {p['plan']['stack']}\nSetup command: {p['plan']['setup_command']}\n\n"
                f"CONTRACT:\n{p['plan']['contract']}\n\nWrite the acceptance check for this requirement:\n\n"
                f"{req_brief(self.req)}{self.extra}{notes.context(self.pid)}{user_notes(p)}\n\n"
                f"REMINDER: write ONLY the test under {PROTECTED}/acceptance/ (never implementation code; it is "
                f"expected to be missing), run it once, register_check for {self.req['id']}, then finish.")

    def write_check(self) -> dict | None:
        """Write (or revise) the test. Returns the registered {command, description}, or None when it registered
        none (the requirement is then judged by review only)."""
        said = str(self.run()["result"] or "")
        if not self.registered and not self.should_stop():
            store.emit(self.pid, "warn", f"{self.req['id']}: verifier registered no check ({said[:200]}); it will be "
                                         f"judged by review only")
        return self._result()

    def _result(self) -> dict | None:
        """The check it registered, if it still counts now that the run is over: a run that ended on refused
        finishes leaves the test file as it last was."""
        if self.registered and (bad := self._flaws(self.registered["command"], strict=True)):
            store.emit(self.pid, "warn", f"{self.req['id']}: the check the verifier registered "
                                         f"(`{self.registered['command']}`) cannot count as its file is now, it is "
                                         f"not taken:\n{checkrules.note(bad)}")
            return None
        return self.registered or None

    def review_dispute(self, reason: str) -> tuple[dict | None, str]:
        """Its answer to a disputed check: (the check it registered again, its words), or (None, why the check
        stays)."""
        self.extra = dispute_note(self.req, reason)
        said = str(self.run()["result"] or "")
        return self._result(), said
