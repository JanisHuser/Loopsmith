"""The gate of one stub (no LLM): its own tests and the typecheck of its body, nothing more. The full suite, the run of
the app and the attack are the gates of a story, once every stub it reaches is filled.

A test that reaches another stub that is still empty does not fail the body: the stub is blocked on that one.

Red before green, checked by code: a body that only raises NotImplementedError never passes (EMPTY), and tests that
pass on the empty stub prove nothing (proves_nothing). The recipe manager's first stub was "filled" at the third step
with its body still `raise NotImplementedError`: its locked test expected exactly that, so the two real bodies of
the leaf model had failed it. And red for the right reason: a case that fails on the empty stub without reaching a
stub (beside) fails every body too. RecipeManager2's first service stub lost three tries in ninety seconds to two
cases that built a recipe its own model class refuses.
"""
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..project import checkrules
from . import contractwatch, stubs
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
BESIDE = ("error: not registered: {n} case(s) of the tests of {name} fail without reaching a stub, so no body can "
          "make them pass:\n{which}\nOn the empty stub a case may fail for one reason only: the stub raises "
          "NotImplementedError. A case that fails before that (it builds a value a class of the project refuses, an "
          "import fails, it asks a server that is not running) fails every body. Build the arguments as the "
          "signatures allow and call {name} in the case itself; where the refusal is another class's (a model that "
          "rejects the value when it is built), assert it there, with pytest.raises around the construction. "
          + _AGAIN)
PROOF = 2  # the rules a locked test was held to when it was taken: 1 red on the empty stub, 2 red by reaching a stub
_CASE = re.compile(r"^_{3,} (.+?) _{3,}$", re.M)  # pytest: the head of a failed case, or of an error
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
    note: str = ""  # what was not checked this time, for the log; never a failure of the body


def own_type_errors(output: str, found: stubs.Found) -> str:
    """The lines of a typecheck's output that lie in the stub: what others left in the file is not its failure."""
    rows = []
    for row in output.splitlines():
        at = _AT.match(row)
        if at and at.group(1) == found.file and found.first <= int(at.group(2)) <= found.last:
            rows.append(row)
    return "\n".join(rows)


def _tests(ws: Path, check: str, found: stubs.Found | None,
           timeout: int) -> tuple[int, str, dict[str, Any] | None, str]:
    """The locked tests of a stub, run once: (exit code, their output, what the contract watch reported, a note when
    a stub with contract lines was not watched). A watcher that fails itself never decides: the tests run again
    without it. (Seen before the first deploy: a test command that set PYTHONPATH hid the plugin, pytest ended with
    exit 4, and every such body would have failed its gate.)"""
    if found is None or not found.contract:
        return (*run_shell(FRESH + check, ws, timeout), None, "")
    command = contractwatch.wrap(check, found.file)
    if command == check:  # no watcher for this language or this test runner
        return (*run_shell(FRESH + check, ws, timeout), None, contractwatch.UNWATCHED)
    code, out = run_shell(FRESH + command, ws, timeout)
    out, report = contractwatch.split(out)
    if code and contractwatch.lost(out, found.file):
        return (*run_shell(FRESH + check, ws, timeout), None, contractwatch.UNWATCHED)
    return code, out, report, "" if report is not None or code else contractwatch.UNWATCHED


def run(ws: Path, name: str, check: str, typecheck: str = "", timeout: int = 300, limit: int = 3000) -> Result:
    """Gate the stub `name` as it stands in the workspace. check: the command of its locked tests; typecheck: the
    project's typecheck, "" for none; `{file}` in it is the stub's file. A stub with contract lines is held to them
    while its tests run (contractwatch): what its body calls and what leaves it."""
    if not check.strip():
        return Result(False, (), f"{name} has no test: the Verifier writes it before the stub is filled")
    found = next((f for f in stubs.read(ws) if f.name == name), None)
    if found is not None and found.empty:
        return Result(False, (), EMPTY.format(name=name))
    code, out, report, note = _tests(ws, check, found, timeout)
    if code:
        blocked = tuple(stubs.blocked_on(out, name))
        return Result(False, blocked, f"`{check}` exit {code}\n{out[-limit:]}", note)
    if report is not None and found is not None and (broke := contractwatch.breaches(report, found)):
        return Result(False, (), "the tests pass, but the body does not keep its contract lines:\n"
                      + "\n".join(f"- {b}" for b in broke))
    if typecheck.strip():
        command = typecheck.replace("{file}", name.split(":")[0])
        errors = own_type_errors(run_shell(command, ws, timeout)[1], found) if found else f"{name} is gone"
        if errors:
            return Result(False, (), f"the tests pass, the typecheck fails in the body:\n{errors[-limit:]}", note)
    return Result(True, (), "", note)


def proves_nothing(ws: Path, name: str, check: str, timeout: int = 300) -> str:
    """Why the locked tests `check` of the stub `name` cannot count ('' when they can): they expect what only the
    empty stub does (NotImplementedError, unless its docstring names that itself), they pass while it is empty, or a
    case of them fails without reaching a stub. A stub that has a body by now (a test disputed later) is not run for
    this."""
    found = next((f for f in stubs.read(ws) if f.name == name), None)
    if not check.strip() or found is None:
        return ""
    wanted = "NotImplementedError"
    if wanted not in found.signature and any(wanted in text for text in checkrules.sources(ws, check).values()):
        return EXPECTS.format(name=name)
    if not found.empty:
        return ""
    code, out = run_shell(FRESH + check, ws, timeout)
    if not code:
        return GREEN.format(cmd=check, name=name)
    if missed := beside(out):
        return BESIDE.format(n=len(missed), name=name, which="\n".join(f"- {m}" for m in missed[:5]))
    return ""


def beside(output: str) -> list[str]:
    """The failed cases of a pytest run that reached no stub, each with its last error line: on an empty stub, cases
    that fail for a reason of their own. [] for output that shows no cases (another runner): nothing can be said."""
    parts = _CASE.split(output)  # what is before the first case, then a name and its part, in turn
    out = []
    for case, part in zip(parts[1::2], parts[2::2], strict=True):
        part = re.split(r"^={5,}", part, maxsplit=1, flags=re.M)[0]
        if not stubs.blocked_on(part):
            errors = [row[1:].strip() for row in part.splitlines() if row.startswith("E ")]
            out.append(f"{case}: {errors[-1] if errors else 'no error line'}"[:240])
    return out


_STATUS = re.compile(r"status_code\s*==\s*([45]\d\d)\b")
_RAISES = re.compile(r"\b(?:pytest\.raises|assertRaises(?:Regex)?)\(\s*\(?\s*([\w.]+)")
UNSTATED = ("error: not registered: the test of {name} expects a refusal the stub does not state ({what}). The "
            "contract lines above {name} state: {stated}. A test expects of a refusal only what a `@refuses` line of "
            "the stub, or of a function it calls, states. Take that case out of the test (edit_file), run it once and "
            "call register_check again; say in finish what the stub leaves open, so the designer can state it.")
UNTESTED = ("error: not registered: {name} states `@refuses {what} when {when}`, and no case of its test expects "
            "{what}. Add a case that makes exactly that happen and expects {what} (edit_file), run it once and call "
            "register_check again.")


def _reached(found: list[stubs.Found], name: str) -> list[stubs.Found]:
    """The function and every function of the project it calls, directly or through others."""
    by_name, out, todo = {f.name: f for f in found}, [], [name]
    while todo:
        f = by_name.get(todo.pop())
        if f is not None and f not in out:
            out.append(f)
            todo += f.calls
    return out


def misstates(ws: Path, name: str, check: str) -> str:
    """Why the locked tests `check` of the stub `name` cannot count beside its contract lines ('' when they can):
    they expect a refusal (an error status, an exception) that neither the stub nor a function it calls states, or
    they leave out a refusal the stub states. A stub without contract lines is not held to any."""
    found = stubs.read(ws)
    own = next((f for f in found if f.name == name), None)
    if own is None or not own.contract or not check.strip():
        return ""
    texts = "\n".join(checkrules.sources(ws, check).values())
    allowed = {r.what.split(".")[-1] for f in _reached(found, name) for r in f.contract.refuses}
    stated = ", ".join(f"`@refuses {r.what} when {r.when}`" for r in own.contract.refuses) or "no refusal"
    for status in dict.fromkeys(_STATUS.findall(texts)):
        if status not in allowed:
            return UNSTATED.format(name=name, what=f"status {status}", stated=stated)
    for raised in dict.fromkeys(_RAISES.findall(texts)):
        if raised.split(".")[-1] not in allowed:
            return UNSTATED.format(name=name, what=raised, stated=stated)
    for r in own.contract.refuses:
        if not re.search(rf"\b{re.escape(r.what.split('.')[-1])}\b", texts):
            return UNTESTED.format(name=name, what=r.what, when=r.when)
    return ""
