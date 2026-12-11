"""The finish gate: when a worker calls finish on its ticket (app/agents/builder.py), the deterministic part of the
ticket's QA (app/loop/ticket_qa.py) runs first, in the worker's own workspace:

  - the locked acceptance checks of the requirements QA will verify for the ticket (ticket_qa.scope_for: those it
    completes and those that passed before), restored to the authoritative copy first, after the setup command;
  - the gates the ticket owes (ticket_qa.owed_gates): the project's unit tests, and the app's run when the run gate
    is on (a fresh prod sandbox, as the run gate does it; a failing smoke does not block during features).

When the unit tests fail because a module they import is not installed, that is the dev environment's gap, not the
worker's code: the DevOps agent adds the package to the playbooks (devops.fix_dev, once per module and workspace),
and the tests run again in the dev sandbox those playbooks rebuild.

Anything failing refuses the finish, with the output, so the worker fixes it in the same run instead of QA finding it
a round later. A requirement the worker disputed (dispute_check) is left to the Verifier. What passed replaces the
worker's own claim in its report. A ticket waiting on the user's answer is not checked: the worker stops there.
"""
import re
import threading

from ..agents import devops
from ..core import config, guidance, store
from ..project import tickets
from ..workspace import clones, phases, sandbox
from ..workspace.shell import run_shell
from . import acceptance, environment, runner, ticket_qa, verify

OUTPUT_TAIL = 1500
MISSING = (re.compile(r"ModuleNotFoundError: No module named '([\w.]+)'"),  # Python
           re.compile(r"Cannot find (?:module|package) '([^'./][^']*)'"))  # Node (not a relative path)
_asked: set[tuple[str, str, str]] = set()  # (project, workspace, module) DevOps was asked about
_asked_lock = threading.Lock()


def missing_modules(output: str) -> list[str]:
    """Modules the test output says are not installed, in order, once each."""
    found = [m for rx in MISSING for m in rx.findall(output or "")]
    return list(dict.fromkeys(found))


def _environment_gap(pid: str, tests: dict) -> str:
    """When the tests fail on modules that are not installed, the DevOps agent adds them to the playbooks (once per
    module and workspace). Returns what it did ('' when it was not asked)."""
    if tests.get("passed") is not False or not environment.mode_on():
        return ""
    key = sandbox.key_for(store.workspace(pid))
    with _asked_lock:
        new = [m for m in missing_modules(tests.get("output", "")) if (pid, str(key), m) not in _asked]
        _asked.update((pid, str(key), m) for m in new)
    if not new:
        return ""
    store.emit(pid, "environment", f"finish gate: the tests miss {', '.join(new)}: DevOps adds it to the playbooks")
    res, written = devops.fix_dev(pid, phases.summary("tests", tests), meter=runner.meter(store.load(pid)))
    done = (f"DevOps added the missing module(s) {', '.join(new)} to the playbooks ({', '.join(written)}): "
            if written else f"DevOps could not add the missing module(s) {', '.join(new)}: ")
    return done + str(res.get("result") or "")[:500]


def check(pid: str, tid: str, disputed: set[str] | frozenset[str] = frozenset()) -> dict:
    """{passed, text}: text lists every check and gate that ran, with the output of the failing ones."""
    p = store.load(pid)
    t = tickets.get(p, tid)
    if t is None or t.get("waiting_on"):
        return {"passed": True, "text": ""}
    ws = store.workspace(pid)
    clones.sync_checks(pid)
    acceptance.run_setup(pid)
    lines: list[str] = []
    failed = False
    scope = ticket_qa.scope_for(p, t)
    for req in p["requirements"]:
        cmd = (req.get("check") or {}).get("command")
        if req["id"] not in scope or not cmd:
            continue
        if req["id"] in disputed:
            lines.append(f"{req['id']} check: disputed by you, left to the Verifier (`{cmd}`)")
            continue
        code, out = run_shell(cmd, ws, config.COMMAND_TIMEOUT)
        lines.append(f"{req['id']} check: {'PASS' if code == 0 else f'FAIL (exit {code})'} (`{cmd}`)"
                     + ("" if code == 0 else f"\n{out[-OUTPUT_TAIL:]}"))
        failed = failed or code != 0
    owed = ticket_qa.owed_gates(t)
    plan = p.get("plan") or {}
    if "tests" in owed:
        tests = phases.run_tests(ws, plan, timeout=900)
        if gap := _environment_gap(pid, tests):
            lines.append(gap)
            tests = phases.run_tests(ws, plan, timeout=900)  # in the sandbox the changed playbooks rebuilt
        lines.append(phases.summary("tests", tests))
        failed = failed or tests["passed"] is False
    g = guidance.effective(p)
    if "run" in owed and g["RUN_IN_VERIFY"]:
        with sandbox.fresh_prod(ws, "finish gate"):
            run = phases.run_app(ws, plan.get("run"), g["RUN_READY_TIMEOUT"], g["RUN_SMOKE_TIMEOUT"],
                                 setup=plan.get("setup_command") or "")
        run = verify.smoke_not_blocking(run)
        lines.append(phases.summary("run", run))
        failed = failed or run.get("passed") is False
    store.emit(pid, "check", f"{tid} finish gate: {'FAIL' if failed else 'PASS'}", passed=not failed)
    return {"passed": not failed, "text": "\n".join(lines) or "nothing to check for this ticket"}


def refusal(text: str) -> str:
    """What the worker gets back when its finish is refused."""
    return ("error: finish refused: QA would fail this ticket. These are the checks QA runs on it, run now in "
            f"your workspace:\n{text}\n\nFix the code (never the locked checks), re-run what failed, then call "
            "finish again. If a locked check itself contradicts its requirement, call dispute_check for it.")
