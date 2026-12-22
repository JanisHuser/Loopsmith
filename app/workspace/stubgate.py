"""The gate of one stub (no LLM): its own tests and the typecheck of its body, nothing more. The full suite, the run of
the app and the attack are the gates of a story, once every stub it reaches is filled.

A test that reaches another stub that is still empty does not fail the body: the stub is blocked on that one.

Red before green, checked by code: a body that only raises NotImplementedError never passes (EMPTY), and tests that
pass on the empty stub prove nothing (proves_nothing). The recipe manager's first stub was "filled" at the third step
with its body still `raise NotImplementedError`: its locked test expected exactly that, so the two real bodies of
the leaf model had failed it.
"""
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from ..project import checkrules
from . import stubs
from .shell import run_shell

# A body is replaced within the same second and may have the same length: Python would run the old one from its cache.
# pytest abbreviates both sides of a failed comparison ('id,name,gram...20'), and the part it leaves out is often the
# fault: -vvv shows them whole even where the check itself says -q, --tb=short keeps the traceback to the failing line.
# -rN: without the summary at the end, which says every failed comparison a second time and pushed the first failure
# out of what the next try is shown.
FRESH = 'export PYTHONDONTWRITEBYTECODE=1 PYTEST_ADDOPTS="-vvv --tb=short -rN"; '
EMPTY = ("{name} is still a stub: its body only raises NotImplementedError. Write the body that does what its "
         "signature and docstring say.")
_AGAIN = ("Assert what the signature and the docstring promise (the values returned, the cases refused). Correct the "
          "test file (write_file, edit_file), run it once (it must FAIL now: the body is not written yet), then call "
          "register_check again.")
GREEN = ("error: not registered: `{cmd}` passes although {name} is still an empty stub, so it says nothing about a "
         "body. Register a command that runs every case (for example `python -m pytest -q <your test file>`; a file "
         "of test functions run with plain `python` runs none of them), and let no case catch the stub's "
         "NotImplementedError. " + _AGAIN)
EXPECTS = ("error: not registered: the test of {name} names NotImplementedError. That is what the EMPTY stub raises, "
           "not what {name} promises: a test that expects it fails every real body. " + _AGAIN)
_AT = re.compile(r"^(?:\./)?(.+?\.py):(\d+):", re.M)  # mypy and pyright: file:line: ...


_SUGGESTED = re.compile(r'Suggestion: "((?:from [\w.]+ )?import [\w., ]+)"')  # mypy, for a name of the standard library
_UNDEFINED = re.compile(r"""Name "(\w+)" is not defined|NameError: name '(\w+)' is not defined""")  # mypy, Python
# The names of the standard library a body uses without importing them, by where they come from.
_FROM = {"collections": "defaultdict Counter OrderedDict deque namedtuple ChainMap",
         "typing": "Any Callable Dict Iterable Iterator List Optional Sequence Set Tuple Union Mapping",
         "decimal": "Decimal ROUND_HALF_UP", "fractions": "Fraction", "datetime": "date timedelta timezone",
         "pathlib": "Path", "dataclasses": "dataclass field", "functools": "reduce lru_cache partial",
         "itertools": "chain groupby product", "enum": "Enum"}
_HOME = {name: module for module, names in _FROM.items() for name in names.split()}


def missing_imports(output: str) -> list[str]:
    """The import statements a gate's output asks for: the ones the typecheck suggests, and for a name that is not
    defined (the typecheck's finding, or a NameError of the tests) the import of the standard library it comes from.
    Code adds them: a body is all its builder may write. A name of the project's own is not guessed."""
    found = _SUGGESTED.findall(output)
    named = {m for line in found for m in re.findall(r"\w+", line.split("import", 1)[1])}
    for name in dict.fromkeys(a or b for a, b in _UNDEFINED.findall(output)):
        if name in named:
            continue
        if name in _HOME:
            found.append(f"from {_HOME[name]} import {name}")
        elif name in sys.stdlib_module_names:
            found.append(f"import {name}")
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
    if _empty(ws, name):
        return Result(False, (), EMPTY.format(name=name))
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


def _empty(ws: Path, name: str) -> bool:
    return any(f.name == name and f.empty for f in stubs.read(ws))


def proves_nothing(ws: Path, name: str, check: str, timeout: int = 300) -> str:
    """Why the locked tests `check` of the stub `name` cannot count ('' when they can): they expect what only the
    empty stub does (NotImplementedError, unless its docstring names that itself), or they pass while it is empty. A
    stub that has a body by now (a test disputed later) is not run for this."""
    found = next((f for f in stubs.read(ws) if f.name == name), None)
    if not check.strip() or found is None:
        return ""
    wanted = "NotImplementedError"
    if wanted not in found.signature and any(wanted in text for text in checkrules.sources(ws, check).values()):
        return EXPECTS.format(name=name)
    if not found.empty or run_shell(FRESH + check, ws, timeout)[0]:
        return ""
    return GREEN.format(cmd=check, name=name)
