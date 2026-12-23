"""Planning: the Architect writes the plan (stack, contract, commands, layout), code puts the files the requirements
name into its layout, the structure rules check it and, on code that existed, that it adds no new top-level directory.
It is asked again with the findings, up to three times. The stories come from the requirement files
(project/filed.py), not from the plan."""
import re

from ..agents.architect import Architect
from ..agents.briefs import existing_code
from ..core import guidance, store
from ..project import feature_plan, filed, plan_commands
from ..workspace import structure, survey
from . import runner

ATTEMPTS = 3
ADDED_WITHOUT_CHANGE = {"docs", ".github"}  # adding documentation or CI does not change the layout


def new_top_level(layout: list[str], existing_top: list[str]) -> list[str]:
    """Top-level directories the planned layout adds."""
    have = {t.rstrip("/") for t in existing_top} | ADDED_WITHOUT_CHANGE
    tops = [path.strip().removeprefix("./").lstrip("/").split("/")[0] for path in map(str, layout) if "/" in path]
    return list(dict.fromkeys(t for t in tops if t and t not in have))


_RUNS = re.compile(r"\b(?:python[\d.]*|node|ruby|php|bash|sh)\s+(?:-\w\s+)*([\w./-]+\.[a-z]\w*)")


def named_files(p: dict) -> list[str]:
    """The files the agreed requirements run: `python calc.py add 7 2` names calc.py."""
    texts = [t for r in p.get("requirements") or [] for t in (r["description"], *r["acceptance_criteria"])]
    return list(dict.fromkeys(f.removeprefix("./") for t in texts for f in _RUNS.findall(t)))


def decided(p: dict, plan: dict) -> str:
    """Puts into the layout of a new project what the requirements decide, and says what it changed ('' when nothing).
    The files they run are in it at the path they name them by. A preset the planner picked itself does not fit when
    it requires a directory the layout has no file in while such a file lies outside it: the plan's own layout is
    then the one the code is held to. (An 8B was told three times that `calc.py` is missing and never planned it, and
    picked a preset with `src/` for a program of one file.)"""
    st = plan["structure"]
    have = {x.strip().removeprefix("./") for x in st["layout"]}
    named = named_files(p)
    added = [f for f in named if f not in have]
    st["layout"] += added
    said = [f"the requirements run {', '.join(added)}: now in the layout"] if added else []
    setup = str(plan.get("setup_command") or "")
    packaged = any(x.strip().removeprefix("./") in plan_commands.PACKAGING for x in st["layout"])
    if not packaged and (bare := plan_commands.without_itself(setup)) != setup:
        plan["setup_command"] = bare
        said.append("the setup installed the project itself, and the layout names no file that says how: "
                    f"the setup is now `{bare or '-'}`")
    if guidance.effective(p)["STRUCTURE_PRESET"] != "auto":
        return "; ".join(said)
    files = [x for x in st["layout"] if not x.endswith("/")]
    empty = [d for d in guidance.rules({**p, "plan": plan}).require
             if d.endswith("/") and not any(f.startswith(d) for f in files)]
    outside = [f for f in named if not any(f.startswith(d) for d in empty)]
    if empty and outside:
        said.append(f"the preset {st['preset']} requires {', '.join(empty)}, where the plan has no file, and the "
                    f"requirements put {', '.join(outside)} elsewhere: the plan's own layout counts")
        st["preset"] = "custom"
    return "; ".join(said)


def plan_violations(p: dict, plan: dict, existing_top: list[str] | None = None) -> list[dict]:
    """Structure rules the planned layout breaks (gate 'off' = no check; layout missing = nothing to check), commands
    that cannot be right, and on an existing codebase (`existing_top`: its top level) new top-level directories."""
    layout = plan["structure"]["layout"]
    out = [{"file": f"{d}/", "category": "architecture", "rule": "layout",
            "message": "a new top-level directory changes the project's layout: put new code into the existing "
                       "packages and directories (see docs/notes/codebase-analysis.md)"}
           for d in (new_top_level(layout, existing_top) if existing_top is not None else [])]
    out += [{"file": "run.start", "category": "plan", "rule": "commands", "message": x}
            for x in plan_commands.problems(plan)]
    g = guidance.effective(p)
    if not guidance.gate_active(g, "STRUCTURE_GATE") or not layout:
        return out
    return structure.validate_layout(layout, guidance.rules({**p, "plan": plan}, g)) + out


def make_plan(pid: str, stop_ev) -> None:
    p = store.load(pid)
    runner.phase(pid, "planning", "Planning the stack, the contract and the commands")
    runner.step(pid, "architect", "Architect: stack, contract, commands and layout")
    architect = Architect(pid)
    user = architect.brief()
    existing = existing_code(p)
    top = survey.top_level(survey.tracked_files(store.workspace(pid))) if existing else None
    feedback = ""
    for attempt in range(ATTEMPTS):
        plan = architect.write_plan(user + feedback)
        if not existing and (said := decided(p, plan)):
            store.emit(pid, "info", f"Plan: {said}")
        violations = plan_violations(p, plan, top)
        if not violations:
            break
        last = attempt == ATTEMPTS - 1
        store.emit(pid, "warn", f"Plan breaks {len(violations)} structure or architecture rule(s)"
                                f"{'; continuing anyway' if last else '; asking the planner again'}:\n"
                                f"{structure.format_findings(violations, 15)}")
        feedback = (f"\n\nYOUR PREVIOUS PLAN BROKE THESE RULES. Produce the whole plan again and fix the layout, the "
                    f"commands and the contract:\n{structure.format_findings(violations, 40)}")
    feature_plan.begin(plan, existing)

    def change(p: dict) -> None:
        p["plan"] = plan
        filed.sync(p, store.main_workspace(pid))
    store.mutate(pid, change)
    store.emit(pid, "plan", f"Plan: {plan['stack']}\n{feature_plan.summary(plan)}")
    store.git_commit(pid, "plan + contract")
