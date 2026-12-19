"""The project's declared dependencies, installed by Loopsmith in every sandbox it runs the project in.

A project says what it needs in its own files: requirements*.txt, pyproject.toml / setup.py, package.json, go.mod.
Workers keep those files right; installing from them is not their job, and not the plan's: the recipe manager's
setup command named the packages known at planning time, so every package added later (sqlalchemy, psycopg2) was
missing in each new sandbox, and ticket after ticket failed on it. The playbooks stay for what is not a project
dependency (system packages, runtimes).

command() is a shell snippet that installs them, once per sandbox and per content of those files (a stamp in the
sandbox's /tmp): cheap to run before every test run, check and app start. Only inside a sandbox: never into
Loopsmith's own environment."""
import hashlib
import re
from pathlib import Path

from .shell import run_shell

TIMEOUT = 900
_REQUIREMENTS = re.compile(r"^requirements(?:[-_.](?:dev|test|tests|ci))?\.txt$")
PIP = "python3 -m pip install -q --disable-pip-version-check --root-user-action=ignore"


def manifests(ws: Path) -> list[str]:
    """The dependency files at the top of the workspace, in install order."""
    names = sorted(f.name for f in ws.iterdir() if f.is_file()) if ws.is_dir() else []
    out = [n for n in names if _REQUIREMENTS.match(n)]
    out.sort(key=lambda n: n != "requirements.txt")  # the main one first
    if not out and ("setup.py" in names or ("pyproject.toml" in names and _declares(ws / "pyproject.toml"))):
        out.append("pyproject.toml" if "pyproject.toml" in names else "setup.py")
    return out + [n for n in ("package.json", "go.mod") if n in names]


def _declares(pyproject: Path) -> bool:
    """Whether a pyproject.toml declares a package with dependencies (one that only configures tools does not)."""
    text = pyproject.read_text(errors="replace")
    return "[project]" in text and re.search(r"^\s*dependencies\s*=", text, re.M) is not None


def _install(name: str) -> str:
    if name.endswith(".txt"):
        return f"command -v python3 >/dev/null && {PIP} -r {name}"
    if name in ("pyproject.toml", "setup.py"):
        return f"command -v python3 >/dev/null && {PIP} -e ."
    if name == "package.json":
        return "command -v npm >/dev/null && npm install --no-audit --no-fund --loglevel=error"
    return "command -v go >/dev/null && go mod download"  # go.mod


def command(ws: Path) -> str:
    """The snippet that installs the declared dependencies unless this sandbox has them already ('' when the
    workspace declares none or commands do not run in a sandbox)."""
    from . import sandbox
    if not sandbox.enabled() or not sandbox.pid_for(ws):
        return ""
    files = manifests(ws)
    if not files:
        return ""
    digest = hashlib.sha256(b"".join((ws / f).read_bytes() for f in files)).hexdigest()[:16]
    stamp = f"/tmp/.loopsmith-deps-{digest}"
    steps = " && ".join(f"{{ {_install(f)} || {{ echo 'installing from {f} failed'; false; }}; }}" for f in files)
    return f"test -f {stamp} || {{ {steps} && touch {stamp}; }}"


def install(ws: Path) -> tuple[str, int, str] | None:
    """Install them now: (command, exit code, output), None when there was nothing to run."""
    cmd = command(ws)
    if not cmd:
        return None
    code, out = run_shell(cmd, ws, TIMEOUT)
    return cmd, code, out


def failure(result: tuple[str, int, str] | None) -> str:
    """A block for the worker when installing failed ('' otherwise)."""
    if not result or result[1] == 0:
        return ""
    files = ", ".join(re.findall(r"installing from (\S+) failed", result[2])) or "the dependency files"
    return (f"dependencies: FAIL (installing from {files}, exit {result[1]}): fix the file, a version that does not "
            f"exist or a package name that is wrong\n{result[2].strip()[-1500:]}\n")


_PIP_INSTALL = re.compile(r"\b(?:pip3?|python3?\s+-m\s+pip|uv\s+pip)\s+install\s+([^;&|\n]*)")
_PIP_TAKES_VALUE = {"-r", "--requirement", "-c", "--constraint", "-e", "--editable", "-i", "--index-url",
                    "--extra-index-url", "-f", "--find-links", "-t", "--target", "--prefix", "--root"}
_PY_FILES = re.compile(r"^(?:requirements[^/]*\.txt|pyproject\.toml|setup\.py|setup\.cfg)$")


def normalized(name: str) -> str:
    """A Python package's name as pip compares them (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def pip_packages(command: str) -> list[str]:
    """The packages a shell command installs with pip by name: not those from a file (-r), the project itself (-e .,
    a path) or an option's value. `pip install 'httpx>=0.27' pytest-cov` -> ['httpx', 'pytest-cov']."""
    out: list[str] = []
    for args in _PIP_INSTALL.findall(command):
        skip = False
        for word in args.split():
            word = word.strip("'\"")
            if skip or not word:
                skip = False
                continue
            if word.startswith("-"):
                skip = word in _PIP_TAKES_VALUE
                continue
            if "/" in word or word.startswith(".") or "://" in word:
                continue
            if m := re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", word):
                out.append(m.group(0))
    return out


def undeclared(ws: Path, packages: list[str]) -> list[str]:
    """The packages no Python dependency file at the top of the workspace names (a name anywhere in one counts: a
    false "declared" costs nothing, a false "undeclared" a refused finish)."""
    files = [f for f in ws.iterdir() if f.is_file() and _PY_FILES.match(f.name)] if ws.is_dir() else []
    words = (w for f in files for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9._-]*", f.read_text(errors="replace")))
    named = {normalized(w) for w in words}
    seen: list[str] = []
    for p in packages:
        if normalized(p) not in named and p not in seen:
            seen.append(p)
    return seen


def undeclared_note(packages: list[str]) -> str:
    """The finish gate's line for packages a worker installed by hand that no dependency file names."""
    return (f"dependencies: FAIL. You installed {', '.join(packages)} by hand in this sandbox, and no dependency file "
            f"names {'it' if len(packages) == 1 else 'them'}: every other sandbox (the feature branch after the merge, "
            f"QA, the other leaves) lacks {'it' if len(packages) == 1 else 'them'} and the tests fail there. Add "
            f"{'it' if len(packages) == 1 else 'them'} to requirements.txt (or the project's pyproject.toml); "
            f"Loopsmith installs that file in every sandbox before the tests.")
