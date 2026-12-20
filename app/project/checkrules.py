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

These are properties of the check's text, so they are decided here without a model: `flaws` names each with what to
write instead. The Verifier cannot register a check that has one (agents/verifier.py); a check that already exists
with one that keeps it from ever passing is written again before it is run (loop/acceptance.py). `needs_app`: a
check that talks to localhost is run with the plan's app started (loop/verify.py).
"""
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
    about = [seg[0] for seg in segments if _ACCEPTANCE_PATH.search(" ".join(seg))]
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
    can. has: the frameworks the workspace is set up for (`stacks`). strict (a check being registered): also what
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
    if strict and (skip := _SKIP.search(text)):
        out.append(f"it skips tests (`{skip.group(0).strip()}`): a skipped test counts as not found, never as "
                   f"passed, and hides why. Take every skip out: a test whose code does not exist yet must FAIL "
                   f"with its assertion")
    return out


def note(found: list[str]) -> str:
    return "\n".join(f"- {x}" for x in found)
