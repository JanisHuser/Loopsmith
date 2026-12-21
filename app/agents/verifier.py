"""The Verifier: an independent QA engineer who writes the locked acceptance test of one requirement.

It writes only under .loopsmith/acceptance/ (ToolBox mode "verifier") and registers the check command; the builder
can read these tests but never change them. It also reviews checks the builder disputes.
"""
from ..core import store
from ..project import notes
from ..workspace.shell import PROTECTED
from .base import ToolAgent
from .briefs import req_brief, user_notes


def dispute_note(req: dict, reason: str) -> str:
    """What the verifier is told when the builder (or a reviewer) disputes the requirement's check."""
    return (f"\n\nThe builder disputes the existing check ({(req.get('check') or {}).get('command')}):\n"
            f"\"{reason}\"\n\nRe-read the requirement and contract. If the check is wrong, fix it and "
            f"register it again. If the check is right, do NOT weaken it: call finish explaining why, so the "
            f"builder can fix the code instead.")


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

    def register_check(self, req_id, command, description="") -> str:
        if req_id != self.req["id"]:
            return f"error: you are working on {self.req['id']} only"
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
        return self.registered or None

    def review_dispute(self, reason: str) -> tuple[dict | None, str]:
        """Its answer to a disputed check: (the check it registered again, its words), or (None, why the check
        stays)."""
        self.extra = dispute_note(self.req, reason)
        said = str(self.run()["result"] or "")
        return self.registered or None, said


class ContractVerifier(Verifier):
    """The author of the locked tests of `target`, written against stubs before their bodies exist: a requirement
    (subject: its file) or a stub (subject: its source). signatures: those of the system; check: the one it registered
    before, when it is disputed."""
    skills = ("contract-tests",)

    def __init__(self, pid: str, target: str, subject: str, signatures: str, check: dict | None = None, **kw):
        super().__init__(pid, {"id": target, "check": check}, **kw)
        self.subject, self.signatures = subject, signatures

    def task(self) -> str:
        return (f"Project: {self.project['name']}\n\nSIGNATURES:\n{self.signatures}\n\nWrite the locked tests of "
                f"{self.req['id']}:\n\n{self.subject}{self.extra}{notes.context(self.pid)}\n\n"
                f"REMINDER: write ONLY tests under {PROTECTED}/acceptance/, run them once, register_check for "
                f"{self.req['id']}, then finish.")
