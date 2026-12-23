"""Trying the plan's commands out (no LLM), to tell a wrong plan from wrong code: the setup command in a fresh prod
sandbox, where the run gate runs it, and whether the test command runs tests at all."""
import re
from pathlib import Path

from . import phases, sandbox
from .shell import run_shell

SETUP_TIMEOUT = 900
TAIL = 2500
NOT_RUN = {126: "cannot be executed", 127: "command not found"}
PYTEST_USAGE = 4  # pytest's exit code for options or paths it does not know
_NOT_WRITTEN = re.compile(r"neither 'setup\.py' nor 'pyproject\.toml' found|Could not open requirements file|"
                          r"ENOENT[^\n]*package\.json|go\.mod file not found|could not find `?Cargo\.toml", re.I)
# what an installer says of a file of the project it cannot read, the file's name in one of the groups
_UNREADABLE = re.compile(
    r"invalid[^\n]*\b(pyproject\.toml|setup\.cfg|package\.json)|"
    r"\b(pyproject\.toml|setup\.py|setup\.cfg|package\.json)\b[^\n]*(?:invalid|could not be parsed|syntax error)|"
    r"error in (setup\.py|setup\.cfg)|(TOMLDecodeError)|(EJSONPARSE)", re.I)
_NAMED = {"tomldecodeerror": "pyproject.toml", "ejsonparse": "package.json"}


def unreadable(output: str) -> str:
    """The file of the project a setup's output says the installer could not read, '' when it says no such thing.
    That file is the code's, not the plan's: an 8B's skeleton had a pyproject.toml pip refused, the worker was told
    to correct the plan's command, and set the same command three times."""
    m = _UNREADABLE.search(output or "")
    name = next((g for g in m.groups() if g), "") if m else ""
    return _NAMED.get(name.lower(), name)


def setup_error(ws: Path, command: str, new: bool = False) -> str:
    """'' when the setup command works, else how it failed. new: the project has no code yet, so a setup that installs
    the project itself, or from a list of its packages, cannot work before its skeleton is written: no fault of the
    plan. (An 8B planned `pip install -e .`, as it should, and was asked to correct it.)"""
    if not command.strip():
        return ""
    with sandbox.fresh_prod(ws, "plan check"):
        code, out = run_shell(command, ws, SETUP_TIMEOUT)
    if new and code and _NOT_WRITTEN.search(out):
        return ""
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
