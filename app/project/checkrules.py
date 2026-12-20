"""What an acceptance check must be to count, whatever it tests.

The Verifier writes a requirement's check before the code exists. On the recipe manager, written by a small model,
seven of eleven checks could not pass for any implementation, and nobody noticed until the first feature was built
and its QA rounds went by on a check, not on code:

- REQ-4's started the app itself (`execSync('python3 src/app/main.py')`), a command that cannot work;
- REQ-5's fetched http://localhost:8000 while no app ran;
- REQ-1's skipped its tests when the app did not answer, so their criteria counted as not found;
- seven were `node --test` files for a project whose tests run with pytest;
- one had no test for one of its criteria (REQ-4.9), which fails the requirement for good (domain/checks.py).

And two could not fail: REQ-1's was an `echo`, REQ-4's second one counted the criteria named in its own test files
with grep (`hollow`).

And the ones written again on 2026-12-20 could not fail in another way (`cannot_fail`): REQ-3's twelve tests each
wrapped their assertions in `try: ... except Exception: pass` and accepted the status from `[200, 400, 404, 500]`;
four of REQ-10's six were the same `GET /health`. Their author said "the tests are passing", for a feature nobody had
built.

These are properties of the check's text, so they are decided here without a model: `flaws` names each with what to
write instead. The Verifier cannot register a check that has one (agents/verifier.py); a check that already exists
with one that keeps it from ever passing is written again before it is run (loop/acceptance.py). `needs_app`: a
check that talks to localhost is run with the plan's app started (loop/verify.py).
"""
import ast
import re
from pathlib import Path

from ..domain import checks, criteria
from ..workspace.shell import PROTECTED

ACCEPTANCE = f"{PROTECTED}/acceptance/"
_PATH = re.compile(rf"{re.escape(PROTECTED)}/acceptance/[\w./-]+")
_LOCAL = re.compile(r"\b(?:localhost|127\.0\.0\.1|0\.0\.0\.0)\b")
_SPAWN = re.compile(r"\bchild_process\b|\bexec(?:File)?Sync\s*\(|\bspawn(?:Sync)?\s*\(|\bsubprocess\.\w+\s*\("
                    r"|\bPopen\s*\(|\bos\.system\s*\(|\buvicorn\.run\s*\(")
_SKIP = re.compile(r"\bpytest\.skip\s*\(|\bpytest\.mark\.(?:skip|skipif|xfail)\b|\bunittest\.skip\w*\s*\("
                   r"|\b(?:test|it|t|describe|suite)\.(?:skip|todo)\s*\(|\bskip\s*:\s*true\b")
_FRAMEWORKS = (("pytest", re.compile(r"\bpytest\b")),
               ("node", re.compile(r"\b(?:node|npm|npx|yarn|pnpm|jest|vitest|mocha)\b")))
_MARKERS = {"pytest": ("pyproject.toml", "requirements.txt", "setup.py", "setup.cfg"), "node": ("package.json",)}
_EXAMPLE = {"pytest": f"`python -m pytest -q -rA {ACCEPTANCE}test_req_1.py`, tests named `def test_REQ_1_3_...():`",
            "node": f"`node --test {ACCEPTANCE}req_1.test.mjs`, tests named `test('REQ-1.3 ...', ...)`"}
IN_PROCESS = ("call the app in-process (FastAPI/Starlette: `TestClient(app)`, Flask: `app.test_client()`, Express: "
              "supertest)")


_ACCEPTANCE_PATH = re.compile(rf"{re.escape(PROTECTED)}/acceptance(?:/[\w./-]*)?")
_NO_TEST = {"echo", "printf", "true", ":", "cd", "exit", "sleep", "pwd", "ls", "cat"}
# What reads a file and never runs it: REQ-4's check was `echo "... verified" && [ -f req_4.test.mjs ] && grep -c
# "REQ-4\." req_4.test.mjs req_4.test.py | grep -q "14"`. It counted the criteria named in its own test files.
_LOOKS = _NO_TEST | {"[", "[[", "test", "grep", "egrep", "fgrep", "rg", "wc", "head", "tail", "find", "stat", "file",
                     "sort", "uniq", "cut", "diff", "cmp", "md5sum", "sha256sum"}
_SEGMENT = re.compile(r"&&|\|\||[;|\n]")


def hollow(command: str, ws: Path | None = None) -> str:
    """Why `command` checks nothing ('' when it may): REQ-1's locked check was `echo "... acceptance tests are properly
    structured ..."`, which passes whatever the code does. A command that runs only echo, cd, true and the like tests
    nothing, and neither does one that only reads its test files under .loopsmith/acceptance (grep, [ -f ], wc)
    without running them; with `ws`, a test it names there must exist too."""
    segments = [seg.split() for seg in _SEGMENT.split(command or "") if seg.split()]
    firsts = [seg[0] for seg in segments]
    if all(f in _NO_TEST for f in firsts):
        ran = ", ".join(dict.fromkeys(firsts)) or "nothing"
        return f"it runs {ran} and no test, so it passes whatever the code does"
    named = _ACCEPTANCE_PATH.findall(command)
    # `cd .loopsmith/acceptance && python -m pytest -q test_req_1.py` runs its tests: where a command goes is not
    # what it does there
    about = [seg[0] for seg in segments if _ACCEPTANCE_PATH.search(" ".join(seg)) and seg[0] not in ("cd", "pushd")]
    if about and all(f in _LOOKS for f in about):
        return (f"it only reads the test files under {ACCEPTANCE} ({', '.join(dict.fromkeys(about))}) and never "
                f"runs them, so it passes whatever the code does")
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


def sources(ws: Path, command: str) -> dict[str, str]:
    """{path: text} of the test files under .loopsmith/acceptance/ the check command names (a `::test` suffix cut
    off). A directory or a file that is not there is left out: the rules then do not apply to it."""
    out: dict[str, str] = {}
    for found in dict.fromkeys(_PATH.findall(command or "")):
        rel = found.split("::", 1)[0].rstrip(".")
        try:
            if (ws / rel).is_file():
                out[rel] = (ws / rel).read_text(errors="replace")
        except OSError:
            continue
    return out


def framework(command: str) -> str:
    """The test framework a command runs with: "pytest", "node" or "" (another one, or none named)."""
    return next((name for name, rx in _FRAMEWORKS if rx.search(command or "")), "")


def stacks(ws: Path) -> set[str]:
    """The frameworks the workspace is set up for, by its project files (package.json, pyproject.toml, ...)."""
    return {name for name, files in _MARKERS.items() if any((ws / f).is_file() for f in files)}


def _start(plan: dict) -> str:
    return ((plan.get("run") or {}).get("start") or "").strip()


def needs_app(texts: dict[str, str], plan: dict) -> bool:
    """The check talks to an app on this machine, and the plan says how to start one: it is run with the app up."""
    return bool(_start(plan)) and any(_LOCAL.search(t) for t in texts.values())


def flaws(req: dict, command: str, texts: dict[str, str], plan: dict, has: set[str] | None = None,
          strict: bool = False, later: set[str] | None = None) -> list[str]:
    """Why the check `command` (its test files: `texts`) cannot count, each with what to write instead; [] when it
    can: it cannot pass whatever the code does, or tests of it cannot fail (`cannot_fail`). has: the frameworks the
    workspace is set up for (`stacks`). strict (a check being registered): also what
    only blurs its result (skips, a pytest or node check that names no criterion at all); without it only what keeps
    the check from ever passing. later: criteria another unfinished feature delivers (feature_plan.later_criteria):
    the check is not held to them yet, so a test they still lack does not keep it from passing now."""
    out: list[str] = []
    own = framework(((plan.get("test") or {}).get("command")) or "")
    used = framework(command)
    if own and used and used != own and used not in (has or set()):
        out.append(f"it runs with {used}, but this project's tests run with `{plan['test']['command']}`: write the "
                   f"test for {own} ({_EXAMPLE[own]}) and register that command")
    text = "\n".join(texts.values())
    if not text:
        return out
    named = checks.named(text)
    missing = [c for c in criteria.ids(req) if c not in named and (strict or c not in (later or set()))]
    if missing and (named or (strict and used)):  # a script names no test: its exit code decides (domain/checks.py)
        out.append(f"no test is named with {', '.join(missing)}: write one test (or more) per criterion with the "
                   f"criterion's id in its name ({_EXAMPLE.get(used or own, _EXAMPLE['pytest'])}); a criterion "
                   f"without a test fails the whole requirement")
    start = _start(plan)
    local, spawns = _LOCAL.search(text), _SPAWN.search(text)
    if start and local and spawns:
        out.append(f"it starts the app itself (`{spawns.group(0).strip()}`) and talks to http://{local.group(0)}: "
                   f"Loopsmith starts the app with the plan's run commands (`{start}`) before a check that names "
                   f"localhost, so take the start out of the test and only send the requests; or {IN_PROCESS}")
    elif local and not start and not spawns:
        out.append(f"it talks to http://{local.group(0)}, but the plan has no start command, so no app runs when "
                   f"the check does: {IN_PROCESS}, or call the code's functions directly")
    out += cannot_fail(texts)
    if strict and (skip := _SKIP.search(text)):
        out.append(f"it skips tests (`{skip.group(0).strip()}`): a skipped test counts as not found, never as "
                   f"passed, and hides why. Take every skip out: a test whose code does not exist yet must FAIL "
                   f"with its assertion")
    return out


_BROAD = {"Exception", "BaseException", "AssertionError"}
_ABSENT = (404, 405)  # what a route answers that nobody has written
_FAILS = ("fail", "raise_for_status", "check_call", "check_output")
_SKIPS = ("skip", "skipTest", "xfail", "importorskip")
_SHOWN = 5


def _dotted(node: ast.AST) -> str:
    """a.b.c of a name or an attribute chain; the attributes alone when it starts at a call (`client.get().json`)."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _codes(node: ast.expr) -> set[int]:
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return {e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, int)}
    return set()


def _accepts_absent(codes: set[int]) -> bool:
    """A list of status codes that takes more than one outcome and a missing route (404, 405) or a crash (5xx)
    among them."""
    return len(codes) > 1 and any(c in _ABSENT or c >= 500 for c in codes)


def _loose(test: ast.expr) -> str:
    """Why an assertion holds on an app that has none of it ('' when it may fail there): a constant, or a status
    code taken from a list or a range that a missing route is in."""
    if isinstance(test, ast.Constant):
        return f"`assert {test.value!r}`" if test.value else ""
    if (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.GtE)
            and isinstance(test.left, ast.Call) and _dotted(test.left.func) == "len"
            and isinstance(test.comparators[0], ast.Constant) and test.comparators[0].value == 0):
        return f"`assert {ast.unparse(test)}`"  # a length is never below 0
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        codes: set[int] = set()
        for v in test.values:
            if not (isinstance(v, ast.Compare) and len(v.ops) == 1 and isinstance(v.ops[0], ast.Eq)
                    and _dotted(v.left).endswith(("status_code", "status"))
                    and isinstance(v.comparators[0], ast.Constant) and isinstance(v.comparators[0].value, int)):
                return ""
            codes.add(v.comparators[0].value)
        return f"the status may be any of {sorted(codes)}" if _accepts_absent(codes) else ""
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1
            and _dotted(test.left).endswith(("status_code", "status"))):
        return ""
    op, right = test.ops[0], test.comparators[0]
    if isinstance(op, ast.In) and _accepts_absent(codes := _codes(right)):
        return f"the status may be any of {sorted(codes)}"
    if isinstance(right, ast.Constant) and isinstance(right.value, int):
        n = right.value
        if ((isinstance(op, ast.Lt) and n > 404) or (isinstance(op, ast.LtE) and n >= 404)
                or (isinstance(op, ast.NotEq) and n >= 500) or (isinstance(op, (ast.Gt, ast.GtE)) and n < 404)):
            return f"the status only has to be `{ast.unparse(test).split('status', 1)[-1].split(' ', 1)[-1]}`"
    return ""


def _failing_call(node: ast.AST) -> bool:
    """A call that fails the test by itself: pytest.fail, self.fail, assertEqual and the like, a mock's assert_*,
    response.raise_for_status(), a helper named assert_/expect_/verify_/check_."""
    if isinstance(node, ast.Await):
        node = node.value
    if not isinstance(node, ast.Call):
        return False
    last = _dotted(node.func).rsplit(".", 1)[-1]
    return last in _FAILS or last.lower().startswith(("assert", "expect", "verify", "check_", "should"))


def _raises(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and _dotted(node.func).rsplit(".", 1)[-1] in (
        "raises", "warns", "assertRaises", "assertRaisesRegex", "assertWarns", "deprecated_call")


def _swallows(handler: ast.ExceptHandler) -> bool:
    """The handler catches a failed assertion and lets the test pass: `except:`, `except Exception:` (or
    AssertionError) whose body neither raises nor fails."""
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    broad = handler.type is None or any(_dotted(k).rsplit(".", 1)[-1] in _BROAD for k in kinds if k is not None)
    if not broad:
        return False
    return not any(isinstance(n, (ast.Raise, ast.Assert)) or _failing_call(n) for b in handler.body
                   for n in ast.walk(b))


def _fixed(it: ast.expr) -> bool:
    """A loop over cases written in the test (a literal with entries, range(n)): it always runs."""
    if isinstance(it, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
        return bool(getattr(it, "elts", None) or getattr(it, "keys", None))
    return isinstance(it, ast.Call) and _dotted(it.func) in ("range", "enumerate", "zip") and bool(it.args) and (
        _dotted(it.func) == "range" or all(_fixed(a) for a in it.args))


def _under(found: list[tuple[str, str]], also_fail: bool = False) -> list[tuple[str, str]]:
    """What assertions are worth inside an `if` or a loop that may not run. An explicit failure under an `if`
    (pytest.fail, raise) checks the condition itself and stays what it is; in a loop that may not run it does not."""
    weak = ("plain", "loose", "fail") if also_fail else ("plain", "loose")
    return [("cond" if kind in weak else kind, why) for kind, why in found]


Found = list[tuple[str, str]]
Test = ast.FunctionDef | ast.AsyncFunctionDef


def _simple(s: ast.stmt, helpers: dict[str, Test], depth: int) -> Found:
    """What one statement without a body asserts."""
    if isinstance(s, ast.Assert):
        why = _loose(s.test)
        return [("loose" if why else "plain", why)]
    if isinstance(s, ast.Raise):
        return [("fail", "")]
    value = s.value if isinstance(s, (ast.Expr, ast.Assign, ast.AnnAssign, ast.Return)) else None
    call = value.value if isinstance(value, ast.Await) else value
    if not isinstance(call, ast.Call):
        return []
    name = _dotted(call.func)
    last = name.rsplit(".", 1)[-1]
    if last in _SKIPS:
        return [("skip", "")]  # the rule against skips says what to do about it
    if _failing_call(call):
        return [("fail" if last == "fail" else "plain", "")]
    if name in helpers and depth < 3:
        return _assertions(helpers[name].body, helpers, depth + 1)
    return []


def _try(s: ast.Try, helpers: dict[str, Test], depth: int) -> Found:
    inner = _assertions(s.body, helpers, depth)
    if any(_swallows(h) for h in s.handlers):
        inner = [("swallowed" if kind != "skip" else kind, why) for kind, why in inner]
    for h in s.handlers:
        inner += _assertions(h.body, helpers, depth)
    return inner + _assertions(s.orelse, helpers, depth) + _assertions(s.finalbody, helpers, depth)


def _branches(s: ast.stmt, helpers: dict[str, Test], depth: int) -> Found:
    """What an `if`, a loop or a `match` asserts: its assertions count only when they are sure to run."""
    if isinstance(s, ast.If):
        a, b = _assertions(s.body, helpers, depth), _assertions(s.orelse, helpers, depth)
        solid = [any(k in ("plain", "fail") for k, _ in x) for x in (a, b)]
        return a + b if all(solid) else _under(a + b)  # both branches can fail: as good as unconditional
    if isinstance(s, (ast.For, ast.AsyncFor, ast.While)):
        inner = _assertions(s.body, helpers, depth)
        if not (isinstance(s, (ast.For, ast.AsyncFor)) and _fixed(s.iter)):
            inner = _under(inner, also_fail=True)
        return inner + _assertions(s.orelse, helpers, depth)
    if isinstance(s, ast.Match):
        return [x for case in s.cases for x in _under(_assertions(case.body, helpers, depth))]
    return []


def _assertions(stmts: list[ast.stmt], helpers: dict[str, Test], depth: int = 0) -> Found:
    """Every assertion on the way through `stmts` as (kind, why): "plain" can fail the test, "fail" is an explicit
    failure (pytest.fail, raise), "loose" holds whatever the app answers, "cond" sits under an `if` or a loop
    that may not run, "swallowed" inside a try whose except lets the test pass, "skip" is a skip."""
    out: Found = []
    for s in stmts:
        if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(s, (ast.With, ast.AsyncWith)):
            if any(_raises(i.context_expr) for i in s.items):
                out.append(("plain", ""))
            out += _assertions(s.body, helpers, depth)
        elif isinstance(s, ast.Try):
            out += _try(s, helpers, depth)
        elif isinstance(s, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Match)):
            out += _branches(s, helpers, depth)
        else:
            out += _simple(s, helpers, depth)
    return out


def _tests(tree: ast.Module) -> list[Test]:
    """The test functions of a pytest file: `test*` at module level and in `Test*` classes."""
    found: list[Test] = []
    for node in tree.body:
        members = node.body if isinstance(node, ast.ClassDef) and node.name.startswith("Test") else [node]
        found += [m for m in members if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
                  and m.name.startswith("test")]
    return found


def _body(fn: Test) -> list[ast.stmt]:
    """The statements of a test without its docstring."""
    first = fn.body[0] if fn.body else None
    doc = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str)
    return fn.body[1:] if doc else fn.body


def _some(names: list[str]) -> str:
    more = len(names) - _SHOWN
    return ", ".join(names[:_SHOWN]) + (f" and {more} more" if more > 0 else "")


def _weak(texts: dict[str, str]) -> dict[str, dict[str, list[str]]]:
    """The tests of the pytest files in `texts` by what keeps them from failing: {"swallowed" | "loose" | "cond" |
    "empty" | "same": {why or the test's body: [test names]}}. Under "same": the tests that CAN fail, by their body."""
    out: dict[str, dict[str, list[str]]] = {k: {} for k in ("swallowed", "loose", "cond", "empty", "same")}
    for path, text in texts.items():
        if not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            continue
        helpers = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and not n.name.startswith("test")}
        for fn in _tests(tree):
            met = _assertions(_body(fn), helpers)
            found = [(k, w) for k, w in met if k != "skip"]
            kinds = {k for k, _ in found}
            if met and not found:  # it only skips: the rule against skips says what to do about it
                continue
            if kinds & {"plain", "fail"}:
                kind, why = "same", ast.dump(ast.Module(body=_body(fn), type_ignores=[]))
            elif not found:
                kind, why = "empty", ""
            elif "cond" in kinds:
                kind, why = "cond", ""
            elif "loose" in kinds:
                kind, why = "loose", next(w for k, w in found if k == "loose")
            else:
                kind, why = "swallowed", ""
            out[kind].setdefault(why, []).append(fn.name)
    return out


def cannot_fail(texts: dict[str, str]) -> list[str]:
    """Why tests of the check pass on an app that has none of what they are named for, each with what to write
    instead; [] when every test can fail. Read from the tests' own text, pytest files only: a test whose assertions
    are all caught by its own try/except, accept a missing route's answer, sit under an `if` or a loop that may not
    run, or are not there; and tests of several criteria that are one and the same test. A file that does not parse
    is not judged here (it fails when it is run), and a test that does nothing but skip is the skip rule's."""
    weak = _weak(texts)
    out: list[str] = []
    for names in weak["swallowed"].values():
        out.append(f"{_some(names)}: every assertion is inside a try/except that catches it (`except Exception: "
                   f"pass`), so the test passes whatever happens. Take the try/except out: while the code is missing "
                   f"a test must FAIL, with its assertion or its import error")
    for why, names in weak["loose"].items():
        if why.startswith("`assert"):
            out.append(f"{_some(names)}: the only assertion is {why}, which holds whatever the code does. Assert "
                       f"what the criterion describes: the returned value, the status and the content of the answer")
            continue
        out.append(f"{_some(names)}: the only assertion holds on an app that has none of it ({why}; a route nobody "
                   f"wrote answers 404). Assert the ONE result the criterion describes (`== 200`, `== 201`, `== 404` "
                   f"for an item that is not there) and then the content of the answer")
    for names in weak["cond"].values():
        out.append(f"{_some(names)}: they assert only inside an `if` or a loop (`if response.status_code == 200:`, "
                   f"`for item in items:`), so they pass when that does not run. Assert the condition itself first "
                   f"(`assert response.status_code == 200`, `assert items`), then what follows")
    for names in weak["empty"].values():
        out.append(f"{_some(names)}: no assertion at all. Assert what the criterion describes: the returned value, "
                   f"the status and the content of the answer")
    for names in weak["same"].values():
        if len(names) > 1 and len({frozenset(checks.named(n)) for n in names}) > 1:
            out.append(f"{_some(names)} are one and the same test under {len(names)} names: a criterion is not "
                       f"tested by the test of another one. Give each test what ITS criterion says, so that it "
                       f"fails while that is missing")
    return out


def note(found: list[str]) -> str:
    return "\n".join(f"- {x}" for x in found)
