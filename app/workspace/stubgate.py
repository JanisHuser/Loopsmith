"""The gate of one stub (no LLM): its own tests and the typecheck of its body, nothing more. The full suite, the run of
the app and the attack are the gates of a story, once every stub it reaches is filled.

A test that reaches another stub that is still empty does not fail the body: the stub is blocked on that one.
"""
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from . import stubs
from .shell import run_shell

# A body is replaced within the same second and may have the same length: Python would run the old one from its cache.
# pytest abbreviates both sides of a failed comparison ('id,name,gram...20'), and the part it leaves out is often the
# fault: -vvv shows them whole even where the check itself says -q, --tb=short keeps the traceback to the failing line.
# -rN: without the summary at the end, which says every failed comparison a second time and pushed the first failure
# out of what the next try is shown.
FRESH = 'export PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS="-vvv --tb=short -rN"; '
_AT = re.compile(r"^(?:\./)?(.+?\.py):(\d+):", re.M)  # mypy and pyright: file:line: ...


_SUGGESTED = re.compile(r'Suggestion: "((?:from [\w.]+ )?import [\w., ]+)"')  # mypy, for a name of the standard library
_UNDEFINED = re.compile(r'Name "(\w+)" is not defined')


def missing_imports(output: str) -> list[str]:
    """The import statements a typecheck's output asks for: the ones it suggests, and `import x` for an undefined name
    that is a module of the standard library. Code adds them: a body is all its builder may write."""
    found = _SUGGESTED.findall(output)
    named = {m for line in found for m in re.findall(r"\w+", line.split("import", 1)[1])}
    found += [f"import {name}" for name in _UNDEFINED.findall(output)
              if name in sys.stdlib_module_names and name not in named]
    return list(dict.fromkeys(found))


@dataclass(frozen=True)
class Result:
    passed: bool
    blocked: tuple[str, ...]  # the empty stubs its tests reached
    output: str  # what failed, for the next try; "" when it passed


def own_type_errors(output: str, found: stubs.Found) -> str:
    """The lines of a typecheck's output that lie in the stub: what others left in the file is not its failure."""
    rows = []
    for row in output.splitlines():
        at = _AT.match(row)
        if at and at.group(1) == found.file and found.first <= int(at.group(2)) <= found.last:
            rows.append(row)
    return "\n".join(rows)


def run(ws: Path, name: str, check: str, typecheck: str = "", timeout: int = 300, limit: int = 3000) -> Result:
    """Gate the stub `name` as it stands in the workspace. check: the command of its locked tests; typecheck: the
    project's typecheck, "" for none; `{file}` in it is the stub's file."""
    if not check.strip():
        return Result(False, (), f"{name} has no test: the Verifier writes it before the stub is filled")
    code, out = run_shell(FRESH + check, ws, timeout)
    if code:
        blocked = tuple(stubs.blocked_on(out, name))
        return Result(False, blocked, f"`{check}` exit {code}\n{out[-limit:]}")
    if typecheck.strip():
        found = next((f for f in stubs.read(ws) if f.name == name), None)
        command = typecheck.replace("{file}", name.split(":")[0])
        errors = own_type_errors(run_shell(command, ws, timeout)[1], found) if found else f"{name} is gone"
        if errors:
            return Result(False, (), f"the tests pass, the typecheck fails in the body:\n{errors[-limit:]}")
    return Result(True, (), "")
