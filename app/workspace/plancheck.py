"""Trying the plan's commands out (no LLM), to tell a wrong plan from wrong code: the setup command in a fresh prod
sandbox, where the run gate runs it, and whether the test command runs tests at all."""
from pathlib import Path

from . import phases, sandbox
from .shell import run_shell

SETUP_TIMEOUT = 900
TAIL = 2500
NOT_RUN = {126: "cannot be executed", 127: "command not found"}
PYTEST_USAGE = 4  # pytest's exit code for options or paths it does not know


def setup_error(ws: Path, command: str) -> str:
    """'' when the setup command works, else how it failed."""
    if not command.strip():
        return ""
    with sandbox.fresh_prod(ws, "plan check"):
        code, out = run_shell(command, ws, SETUP_TIMEOUT)
    return "" if code == 0 else f"setup: FAIL (`{command}` exit {code})\n{out[-TAIL:]}"


def test_error(ws: Path, plan: dict) -> str:
    """'' when the test command runs tests, passing or not; else why the command itself is broken."""
    r = phases.run_tests(ws, plan)
    why = NOT_RUN.get(r.get("exit") or 0)
    if r.get("exit") == PYTEST_USAGE and "pytest" in r["command"]:
        why = "pytest does not accept it"
    if r["skipped"] or why is None:
        return ""
    return f"test: the command itself is broken, {why} (`{r['command']}` exit {r['exit']})\n{r['output'][-TAIL:]}"
