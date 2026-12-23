"""Planning: the Architect writes the plan (stack, contract, commands, layout), the structure rules check its layout
and, on code that existed, that it adds no new top-level directory. It is asked again with the findings, up to three
times. The stories come from the requirement files (project/filed.py), not from the plan."""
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


def plan_violations(p: dict, plan: dict, existing_top: list[str] | None = None) -> list[dict]:
    """Structure rules the planned layout breaks (gate 'off' = no check; layout missing = nothing to check), commands
    that cannot be right, and on an existing codebase (`existing_top`: its top level) new top-level directories."""
    layout = plan["structure"]["layout"]
    out = [{"file": f"{d}/", "category": "architecture", "rule": "layout",
            "message": "a new top-level directory changes the project's layout: put new code into the existing "
                       "packages and directories (see docs/notes/codebase-analysis.md)"}
           for d in (new_top_level(layout, existing_top) if existing_top is not None else [])]
    have = {x.strip().removeprefix("./") for x in layout}
    out += [{"file": f, "category": "plan", "rule": "layout",
             "message": f"the requirements run `{f}`, and the layout does not have it: plan every file they name, "
                        f"at the path they name it by, and the others around it"}
            for f in named_files(p) if layout and existing_top is None and f not in have]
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
