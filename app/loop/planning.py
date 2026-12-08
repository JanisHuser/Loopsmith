"""Planning: the Architect writes the plan, the structure rules check its layout (it is asked again with the
findings, up to three times), features are normalized (ordered by what they need), and the plan is saved and
committed."""
from ..agents import architect
from ..core import config, guidance, store
from ..project import lifecycle, sprint_plan
from ..workspace import structure
from . import runner

ATTEMPTS = 3


def plan_violations(p: dict, plan: dict) -> list[dict]:
    """Structure rules the planned layout breaks. Gate 'off' = no check; layout missing = nothing to check."""
    g = guidance.effective(p)
    if not guidance.gate_active(g, "STRUCTURE_GATE") or not plan["structure"]["layout"]:
        return []
    return structure.validate_layout(plan["structure"]["layout"], guidance.rules({**p, "plan": plan}, g))


def make_plan(pid: str, stop_ev) -> None:
    p = store.load(pid)
    runner.phase(pid, "planning", "Planning architecture and contract")
    runner.step(pid, "architect", "Architect: planning architecture, contract and features")
    user = architect.brief(pid)
    in_sprints = config.BUILD_MODE == "sprints"
    feedback = ""
    for attempt in range(ATTEMPTS):
        plan = architect.write_plan(pid, user + feedback, in_sprints)
        violations = plan_violations(p, plan)
        if not violations:
            break
        last = attempt == ATTEMPTS - 1
        store.emit(pid, "warn", f"Plan breaks {len(violations)} structure rule(s)"
                                f"{'; continuing anyway' if last else '; asking the planner again'}:\n"
                                f"{structure.format_findings(violations, 15)}")
        feedback = (f"\n\nYOUR PREVIOUS PLAN BROKE THESE STRUCTURE RULES. Produce the whole plan again and fix the "
                    f"layout and contract:\n{structure.format_findings(violations, 40)}")
    if in_sprints:
        sprint_plan.normalize(plan, [r["id"] for r in p["requirements"]], p.get("stories") or [])
    else:
        plan.pop("sprints", None)
        plan.pop("features", None)
    p = store.load(pid)
    p.update(plan=plan, plan_reqs=[r["id"] for r in p["requirements"]], plan_feedback="")
    lifecycle.set_stage(p, "planning", f"architect planned {len(plan['tasks'])} tasks", "planner")
    store.save(p)
    store.emit(pid, "plan", f"Plan: {plan['stack']} — {len(plan['tasks'])} tasks"
               + (f" in {len(plan['sprints'])} features:\n{sprint_plan.summary(plan)}" if in_sprints else ""))
    store.git_commit(pid, "plan + contract")
