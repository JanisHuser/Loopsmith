"""The Verifier: an independent QA engineer who writes the locked acceptance test of one requirement.

It writes only under .loopsmith/acceptance/ (ToolBox mode "verifier") and registers the check command; the builder
can read these tests but never change them. It also reviews checks the builder disputes.
"""
import json
import re
from collections.abc import Callable

from ..core import store
from ..project import checkrules, filed, notes
from ..workspace.shell import PROTECTED
from .base import ToolAgent
from .tools import TEST_RUN
from .briefs import req_brief, user_notes

ACCEPTANCE = checkrules.ACCEPTANCE
hollow = checkrules.hollow


OUTPUT_SHOWN = 2500
FINISH_REFUSALS = 3  # finishes refused over a check that cannot count before the run ends
# RecipeManager2's Verifier of "Create a recipe" (five examples) wrote tests of `assert True`, was refused at
# register_check twice and called finish: "placeholder assertions because the implementation does not exist yet".
# The finish was taken, and the requirement was "judged by review only".
NO_CHECK = ("error: finish refused: no check is registered for {id}, so nothing would test it.{why}\nThat the code "
            "does not exist yet is expected, and no reason for a placeholder: the test CALLS the code as the contract "
            "names it and asserts what each example states, so it FAILS now. A failure on the import, on a refused "
            "connection or on an assertion is right; `assert True` is not. Write the test like that (write_file), "
            "run it once and call register_check with its command; then finish.")


# An 8B ran its test of a calculator that was not written yet 13 times in 28 minutes, changed it back and forth to
# make it pass, and never registered it.
RED_IS_RIGHT = ("\n[Your test fails. That is right as long as the code it tests is missing or empty: never change a "
                "test to make it pass now. Only a mistake in the test file itself (its syntax, an import of a test "
                "tool) is yours to correct. Otherwise call register_check with this command now.]")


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
    cannot pass, or tests of it cannot fail, whatever the code does."""
    return (f"\n\nTHE EXISTING CHECK ({(req.get('check') or {}).get('command')}) SAYS NOTHING ABOUT THE CODE as it "
            f"is (it cannot pass, or tests of it cannot fail, whatever the code does):\n{checkrules.note(found)}"
            f"{_last_output(req)}\n\nWrite the check again so that none of this holds, keeping what it tests "
            f"(every acceptance criterion). The code may exist by now: read it to see how it is called, never to "
            f"copy what it does into the expectations. Run the test once: where the code for a criterion is still "
            f"missing its test must FAIL, and that is right. Never loosen an assertion to make the run pass. Then "
            f"register the new check.")


class Verifier(ToolAgent):
    """The author of the acceptance test of `req`. extra: what it is told besides, e.g. why a check is disputed."""
    name = "verifier"
    skills = ("acceptance-tests",)
    tools = ("list_files", "read_file", "write_file", "edit_file", "search", "run_command", "register_check", "finish")
    access = "verifier"

    def __init__(self, pid: str, req: dict, extra: str = "", unbuilt: Callable[[str], str] | None = None, **kw):
        super().__init__(pid, **kw)
        self.role = f"{self.name}:{req['id']}"
        self.req, self.extra = req, extra
        # the loop's question to a command about to be registered: why it looks like the check of nothing ('' when
        # it does not): it passes in full while tickets of the requirement are not started
        # (loop/acceptance.passes_unbuilt runs it). Asked once per version of the test files: see register_check.
        self.unbuilt = unbuilt
        self.early = ""  # the test files (their mark) that passed too early, as they were when it was told
        self.registered: dict = {}
        self.refusal = ""  # what register_check answered when it last refused a check in this run

    def owes_a_check(self) -> bool:
        """Whether the run may not end without a registered check: the requirement is a requirement file, whose
        examples are binding (they become the test), or a register_check of this run was refused, so it set out to
        write one. Without either a requirement may still be left to the review, as before."""
        return bool(self.req.get(filed.FILE) or self.refusal)

    def hooks(self):
        return {"register_check": self.register_check}

    def make_toolbox(self, **limits):
        tb = super().make_toolbox(**limits)
        tb.finish_gate, tb.max_refusals = self.check_finish, FINISH_REFUSALS
        tb.after_command = self.after_command
        return tb

    def after_command(self, command: str, code: int) -> str:
        """What a failing run of its own test is told, until a check is registered."""
        own = TEST_RUN.search(command) and ACCEPTANCE in command
        return RED_IS_RIGHT if own and code and not self.registered else ""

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
        if not command and self.owes_a_check():
            last = self.refusal.removeprefix("error: ")
            why = f" register_check refused your last one:\n{last}" if last else ""
            return False, NO_CHECK.format(id=self.req["id"], why=why)
        bad = self._flaws(command, strict=bool(self.registered)) if command else []
        if not bad:
            return True, ""
        return False, (f"error: finish refused: the check `{command}` cannot count as it is now:\n"
                       f"{checkrules.note(bad)}\nCorrect the test file (write_file, edit_file), run it once and call "
                       f"register_check with its command; then finish.")

    def register_check(self, req_id, command, description="") -> str:
        out = self._register(req_id, command, description)
        self.refusal = out if out.startswith("error:") else ""
        return out

    def _register(self, req_id, command, description="") -> str:
        if req_id != self.req["id"]:
            return f"error: you are working on {self.req['id']} only"
        if why := hollow(command, self.toolbox.root):
            return (f"error: not registered: {why}. Register the command that runs the test you wrote, e.g. "
                    f"`node --test {ACCEPTANCE}req_1.test.mjs` or `python -m pytest -q {ACCEPTANCE}test_req_1.py`.")
        if bad := checkrules.flaws(self.req, command, checkrules.sources(self.toolbox.root, command),
                                   self.project.get("plan") or {}, checkrules.stacks(self.toolbox.root), strict=True):
            return (f"error: not registered, the check cannot count as it is:\n{checkrules.note(bad)}\nCorrect the "
                    f"test file (write_file, edit_file), run it once, then call register_check again.")
        mark = json.dumps(checkrules.sources(self.toolbox.root, command), sort_keys=True)
        if self.unbuilt is not None and mark != self.early and (why := self.unbuilt(command)):
            self.early = mark
            return why
        # Registered again with the same files: it has looked and says the code is there (another ticket may have
        # built it). Taken, and marked: QA keeps no earlier verdict on such a check once the code changes.
        self.registered = {"command": command, "description": description} | ({"early": True} if self.early else {})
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


class ContractVerifier(Verifier):
    """The author of the locked tests of `target`, written against stubs before their bodies exist: a requirement
    (subject: its file) or a stub (subject: its source). signatures: those of the system; check: the one it registered
    before, when it is disputed."""
    skills = ("contract-tests",)

    def owes_a_check(self) -> bool:
        return True  # a stub without a locked test is never filled

    def __init__(self, pid: str, target: str, subject: str, signatures: str, check: dict | None = None, **kw):
        super().__init__(pid, {"id": target, "check": check}, **kw)
        self.subject, self.signatures = subject, signatures

    def test_file(self) -> str:
        """Where the tests of its target go: a name pytest collects. (An 8B named the file after the stub,
        `calc.py:main.txt`, and registered a command that ran nothing, six times.)"""
        return f"{ACCEPTANCE}test_{re.sub(r'[^a-z0-9]+', '_', self.req['id'].lower()).strip('_')}.py"

    def register_check(self, req_id, command, description="") -> str:
        out = super().register_check(req_id, command, description)
        file = self.test_file()
        if out.startswith("error: not registered") and not (self.toolbox.root / file).is_file():
            out += (f"\nThe tests of {self.req['id']} go into {file}: write that file (write_file), then register "
                    f"`python3 -m pytest -q -rA {file}`.")
        return out

    def task(self) -> str:
        file = (self.req.get("check") or {}).get("command", "").split(" ")[-1] or self.test_file()
        return (f"Project: {self.project['name']}\n\nSIGNATURES:\n{self.signatures}\n\nWrite the locked tests of "
                f"{self.req['id']}:\n\n{self.subject}{self.extra}{notes.context(self.pid)}{user_notes(self.project)}\n\n"
                f"REMINDER: write ONLY tests, in the file {file} (write_file, pytest), run them once with "
                f"`python3 -m pytest -q -rA {file}`, call register_check for {self.req['id']} with that command, "
                f"then finish.")
