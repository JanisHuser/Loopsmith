"""The plan's commands (setup, test, start, ready, smoke) and the rules for correcting them (no LLM).

The Architect guesses them before any code exists, so they can be wrong like code can: a package that does not exist, a
port the app does not use. Workers (the set_run_commands tool) and the plan repair (app/loop/plan_repair.py) correct
them. A correction may never switch a gate off: no command is dropped, made a no-op or has its exit code hidden.
"""
import copy
import re
import sys

RUN_KEYS = ("start", "ready", "smoke")
KEYS = ("setup", "test", *RUN_KEYS)
NO_OP = re.compile(r"^\s*(true|:|exit\s+0|echo\b[^;&|]*|sleep\s+\S+)\s*;?\s*$")
_HIDES = re.compile(r"(\|\||;)\s*(true|:|exit\s+0|echo\b[^;&|]*)\s*;?\s*$")
_INSTALL = re.compile(r"^(\S*python[\d.]*\s+-m\s+)?(uv\s+)?(pip[\d.]*|npm|pnpm|yarn|apt|apt-get|poetry)\s+"
                      r"(-\S+\s+)*(install|ci|i|add|update)\b|^uv\s+sync\b")
_PREPARES = re.compile(r"^(cd|export|mkdir|source|\.|set)\b")


_PIP = re.compile(r"^((?:\S*python[\d.]*\s+-m\s+)?(?:uv\s+)?pip[\d.]*\s+install)\s+(.*)$")
_TAKES_A_VALUE = frozenset({"-r", "--requirement", "-c", "--constraint", "-e", "--editable", "-i", "--index-url",
                            "--extra-index-url", "-f", "--find-links", "-t", "--target", "--prefix", "--root"})
_PARTS = re.compile(r"(\s*(?:&&|\|\||;|\n)\s*)")


def _stdlib(word: str) -> str:
    """The standard-library module a word of a pip install names, '' when it names a package (or is no name)."""
    if word.startswith(("-", ".", "/")) or "/" in word:
        return ""
    name = re.split(r"[\[=<>!~;@]", word.strip("'\""), maxsplit=1)[0].lower().replace("-", "_")
    return name if name in sys.stdlib_module_names else ""


def _installs(part: str) -> tuple[str, list[str], list[str]]:
    """Of one command: its `pip install` ('' when it is none), the words it keeps and the standard-library modules
    among its packages."""
    m = _PIP.match(part.strip())
    if not m:
        return "", [], []
    keep, gone, value = [], [], False
    for word in m.group(2).split():
        if not value and (name := _stdlib(word)):
            gone.append(name)
        else:
            keep.append(word)
        value = word in _TAKES_A_VALUE
    return m.group(1), keep, gone


def cleaned(command: str) -> str:
    """The command without the standard-library modules its pip installs name; an install that names nothing else
    goes with them. For a plan as it is saved (the Architect's): one that has such a command already is corrected by
    the plan's repair, which runs the command and sees it fail."""
    parts = _PARTS.split(command)
    out: list[str] = []
    for n in range(0, len(parts), 2):
        pip, keep, gone = _installs(parts[n])
        text = parts[n] if not gone else (f"{pip} {' '.join(keep)}" if any(not w.startswith("-") for w in keep) else "")
        if text.strip() or not gone:
            out += ([parts[n - 1]] if out and n else []) + [text]
    return "".join(out).strip()


PACKAGING = ("pyproject.toml", "setup.py", "setup.cfg")  # what says how a Python project is installed


def without_itself(command: str) -> str:
    """The setup command without the pip installs of the project itself (`pip install -e .`, `pip install .`): for a
    plan whose layout has no file that says how it is installed. (An 8B planned a calculator of one file and
    `pip install -e .`; three builds ended on the packaging file a worker wrote for it afterwards.)"""
    parts = _PARTS.split(command)
    out: list[str] = []
    for n in range(0, len(parts), 2):
        m = _PIP.match(parts[n].strip())
        if m and [w for w in m.group(2).split() if not w.startswith("-")] == ["."]:
            continue
        out += ([parts[n - 1]] if out and n else []) + [parts[n]]
    return "".join(out).strip()


def of_a_program(run: dict[str, str]) -> dict[str, str]:
    """The run commands without a start and a ready probe when `smoke` runs what `start` starts, with arguments: a
    command line program is run, not started. Without a start there is nothing to wait for either. (An 8B planned to
    start `python3 calc.py` and to probe localhost:8000 for a calculator, and then to probe it and start nothing.)"""
    if not run["start"] or run["smoke"].startswith(f"{run['start']} "):
        return {**run, "start": "", "ready": ""}
    return run


_BARE_PYTEST = re.compile(r"^(\s*)pytest\b")


def from_the_root(test: str) -> str:
    """The test command with pytest run as a module of Python: the project's folder is then where imports are looked
    for. Run bare, pytest looks in the tests' own folder, and a test in tests/ cannot import a file beside it. (An
    8B's skeleton test imported the calc.py it had written and kept getting "No module named 'calc'".)"""
    parts = _PARTS.split(test)
    return "".join(p if n % 2 else _BARE_PYTEST.sub(r"\1python3 -m pytest", p) for n, p in enumerate(parts)).strip()


def of(plan: dict | None) -> dict[str, str]:
    """The plan's commands by key, '' for those it does not have."""
    plan = plan or {}
    run = plan.get("run") or {}
    return {"setup": str(plan.get("setup_command") or "").strip(),
            "test": str((plan.get("test") or {}).get("command") or "").strip(),
            **{k: str(run.get(k) or "").strip() for k in RUN_KEYS}}


def only_installs(command: str) -> bool:
    """A start command that installs packages and starts nothing."""
    parts = [x.strip() for x in re.split(r"&&|\|\||;|\n", command) if x.strip()]
    rest = [x for x in parts if not _PREPARES.match(x)]
    return bool(rest) and all(_INSTALL.match(x) for x in rest)


def problems(plan: dict | None) -> list[str]:
    """What is wrong with the commands without running them."""
    if only_installs(of(plan)["start"]):
        return [f"start `{of(plan)['start']}` only installs packages: it never starts the app (installing belongs in "
                f"setup)"]
    return []


def refuse(old: dict[str, str], given: dict[str, str]) -> str:
    """Why the correction `given` is not allowed, '' when it is."""
    for k, v in given.items():
        if old[k] and not v:
            return f"the {k} command cannot be removed, only corrected"
        if k != "setup" and v and NO_OP.match(v):  # a project may have nothing to set up
            return f"`{v}` checks nothing; give a {k} command that exercises the app"
        if _HIDES.search(v) and not _HIDES.search(old[k]):
            return f"`{v}` hides a failure: end the {k} command with the command whose exit code counts"
        if k == "start" and only_installs(v):
            return (f"`{v}` only installs packages and starts nothing. Packages belong in `setup`; `start` is the "
                    f"command that runs the app")
    now = {**old, **given}
    if given.get("start") and now["smoke"].startswith(f"{now['start']} "):  # of_a_program, where a worker writes it
        return (f"`{now['start']}` is what the smoke command runs with arguments (`{now['smoke']}`): a command line "
                f"program is run, not started, and has no start command. Leave `start` as it is")
    return ""


def changed(plan: dict, given: dict[str, str]) -> dict:
    """A copy of the plan with the commands `given`."""
    plan = copy.deepcopy(plan)
    if "setup" in given:
        plan["setup_command"] = given["setup"]
    if "test" in given:
        plan["test"] = {**(plan.get("test") or {}), "command": given["test"]}
    if run := {k: given[k] for k in RUN_KEYS if k in given}:
        plan["run"] = {**(plan.get("run") or {}), **run}
    return plan


def diff(old: dict[str, str], given: dict[str, str]) -> str:
    return ", ".join(f"{k}: `{old[k]}` -> `{given[k]}`" for k in KEYS if k in given and given[k] != old[k])
