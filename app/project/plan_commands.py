"""The plan's commands (setup, test, start, ready, smoke) and the rules for correcting them (no LLM).

The Architect guesses them before any code exists, so they can be wrong like code can: a package that does not exist, a
port the app does not use. Workers (the set_run_commands tool) and the plan repair (app/loop/plan_repair.py) correct
them. A correction may never switch a gate off: no command is dropped, made a no-op or has its exit code hidden.
"""
import copy
import re

RUN_KEYS = ("start", "ready", "smoke")
KEYS = ("setup", "test", *RUN_KEYS)
NO_OP = re.compile(r"^\s*(true|:|exit\s+0|echo\b[^;&|]*|sleep\s+\S+)\s*;?\s*$")
_HIDES = re.compile(r"(\|\||;)\s*(true|:|exit\s+0|echo\b[^;&|]*)\s*;?\s*$")
_INSTALL = re.compile(r"^(\S*python[\d.]*\s+-m\s+)?(uv\s+)?(pip[\d.]*|npm|pnpm|yarn|apt|apt-get|poetry)\s+"
                      r"(-\S+\s+)*(install|ci|i|add|update)\b|^uv\s+sync\b")
_PREPARES = re.compile(r"^(cd|export|mkdir|source|\.|set)\b")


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
