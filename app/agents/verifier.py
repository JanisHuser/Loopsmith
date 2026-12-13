"""The Verifier: an independent QA engineer who writes the locked acceptance test of one requirement.

It writes only under .loopsmith/acceptance/ (ToolBox mode "verifier") and registers the check command; the builder
can read these tests but never change them. It also reviews checks the builder disputes.
"""
from ..core import store
from ..project import notes
from ..workspace.shell import PROTECTED
from .briefs import req_brief, user_notes
from .runtime import run_agent
from .tools import ToolBox

SYSTEM = f"""You are an independent QA engineer. You write ACCEPTANCE TESTS that decide whether a
requirement is truly met. The builder cannot change your files, and cannot game them.

You NEVER write implementation code. The implementation usually does NOT exist yet (src/ may be empty): that is
expected, a separate builder agent writes it later to make your tests pass. Do not create, stub or fix it, and do
not look for it beyond reading what already exists. Your tests are SUPPOSED to fail right now.

Rules:
- Put all files under `{PROTECTED}/acceptance/`. You cannot write anywhere else.
- Test the observable behaviour from the acceptance criteria, through the public contract (CLI, API,
  functions, files). Do not test implementation details that the contract does not fix.
- Cover every acceptance criterion, including edge and error cases. No trivial or always-passing tests.
- Write the tests in the PROJECT'S OWN language and test framework from the plan/guidance (e.g. a JavaScript
  project gets `node --test` tests, a Python project gets pytest). Never switch languages just to test.
- The check command runs from the workspace root and must exit 0 only when ALL criteria pass. Use one
  test file per requirement, e.g. `node --test {PROTECTED}/acceptance/req_3.test.mjs` or
  `python3 -m pytest -q {PROTECTED}/acceptance/test_req_3.py`.
- Make sure the test file itself is valid: run it once. A failure because the implementation is missing
  (module not found, ImportError, missing file) is CORRECT at this stage. A syntax error in your test is not.
- Steps: write the test file under {PROTECTED}/acceptance/ -> run it once -> register_check -> finish."""

TOOLS = ["list_files", "read_file", "write_file", "edit_file", "search", "run_command", "register_check", "finish"]


def dispute_note(req: dict, reason: str) -> str:
    """What the verifier is told when the builder (or a reviewer) disputes the requirement's check."""
    return (f"\n\nThe builder disputes the existing check ({(req.get('check') or {}).get('command')}):\n"
            f"\"{reason}\"\n\nRe-read the requirement and contract. If the check is wrong, fix it and "
            f"register it again. If the check is right, do NOT weaken it: call finish explaining why, so the "
            f"builder can fix the code instead.")


def write_check(pid: str, req: dict, extra: str = "", should_stop=lambda: False, meter: dict | None = None
                ) -> dict | None:
    """Write (or revise) the acceptance test of `req`. Returns the registered {command, description}, or None
    when the verifier registered none (the requirement is then judged by review only)."""
    registered, said = _write(pid, req, extra, should_stop, meter)
    if registered or should_stop():
        return registered or None
    store.emit(pid, "warn", f"{req['id']}: verifier registered no check ({said[:200]}); it will be judged by "
                            f"review only")
    return None


def review_dispute(pid: str, req: dict, reason: str, should_stop=lambda: False, meter: dict | None = None
                   ) -> tuple[dict | None, str]:
    """The verifier's answer to a disputed check: (the check it registered again, its words), or (None, why the
    check stays)."""
    registered, said = _write(pid, req, dispute_note(req, reason), should_stop, meter)
    return registered or None, said


def _write(pid: str, req: dict, extra: str, should_stop, meter: dict | None) -> tuple[dict, str]:
    p = store.load(pid)
    registered: dict = {}

    def register_check(req_id, command, description=""):
        if req_id != req["id"]:
            return f"error: you are working on {req['id']} only"
        registered.update(command=command, description=description)
        return f"check registered for {req_id}: {command}"

    tb = ToolBox(store.workspace(pid), "verifier", TOOLS, hooks={"register_check": register_check})
    task = (f"Project: {p['name']}\nStack: {p['plan']['stack']}\nSetup command: {p['plan']['setup_command']}\n\n"
            f"CONTRACT:\n{p['plan']['contract']}\n\nWrite the acceptance check for this requirement:\n\n"
            f"{req_brief(req)}{extra}{notes.context(pid)}{user_notes(p)}\n\n"
            f"REMINDER: write ONLY the test under {PROTECTED}/acceptance/ (never implementation code; it is expected "
            f"to be missing), run it once, register_check for {req['id']}, then finish.")
    res = run_agent(pid, f"verifier:{req['id']}", SYSTEM, task, tb, should_stop=should_stop, meter=meter)
    return registered, str(res["result"] or "")
