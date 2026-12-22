"""Planning: the Architect writes the plan, the structure rules check its layout and, on an existing codebase, the
architecture rules check that it keeps the existing architecture (it is asked again with the findings, up to three
times), features are normalized (ordered by what they need), and the plan is saved and committed."""
from ..agents.architect import Architect
from ..agents.briefs import existing_code
from ..core import config, guidance, store
from ..project import architecture, feature_plan, filed, lifecycle, plan_commands
from ..workspace import structure, survey
from . import runner

ATTEMPTS = 3


def plan_violations(p: dict, plan: dict, existing_top: list[str] | None = None) -> list[dict]:
    """Structure rules the planned layout breaks (gate 'off' = no check; layout missing = nothing to check), and on an
    existing codebase (`existing_top`: its top level) how the plan breaks the existing architecture."""
    out = architecture.findings(plan, existing_top) if existing_top is not None else []
    out += [{"file": "run.start", "category": "plan", "rule": "commands", "message": x}
            for x in plan_commands.problems(plan)]
    g = guidance.effective(p)
    if not guidance.gate_active(g, "STRUCTURE_GATE") or not plan["structure"]["layout"]:
        return out
    return structure.validate_layout(plan["structure"]["layout"], guidance.rules({**p, "plan": plan}, g)) + out


def make_plan(pid: str, stop_ev) -> None:
    p = store.load(pid)
    runner.phase(pid, "planning", "Planning architecture and contract")
    runner.step(pid, "architect", "Architect: planning architecture, contract and features")
    architect = Architect(pid)
    user = architect.brief()
    in_features = config.BUILD_MODE == "features"
    existing = existing_code(p)
    top = survey.top_level(survey.tracked_files(store.workspace(pid))) if existing else None
    feedback = ""
    for attempt in range(ATTEMPTS):
        plan = architect.write_plan(user + feedback, in_features, existing)
        violations = plan_violations(p, plan, top)
        if not violations:
            break
        last = attempt == ATTEMPTS - 1
        store.emit(pid, "warn", f"Plan breaks {len(violations)} structure or architecture rule(s)"
                                f"{'; continuing anyway' if last else '; asking the planner again'}:\n"
                                f"{structure.format_findings(violations, 15)}")
        feedback = (f"\n\nYOUR PREVIOUS PLAN BROKE THESE STRUCTURE OR ARCHITECTURE RULES. Produce the whole plan again "
                    f"and fix the layout, contract and tasks:\n{structure.format_findings(violations, 40)}")
    if in_features:  # a story that is a folder of requirement files is a feature of its own, made by filed.sync
        feature_plan.normalize(plan, [r["id"] for r in p["requirements"] if not r.get(filed.FILE)],
                               [st for st in p.get("stories") or [] if not st.get(filed.FOLDER)], existing)
    else:
        plan.pop("features", None)
    p = store.load(pid)
    p.update(plan=plan, plan_reqs=[r["id"] for r in p["requirements"]], plan_feedback="")
    if in_features:
        filed.sync(p, store.main_workspace(pid))
    lifecycle.set_stage(p, "planning", f"architect planned {len(plan['tasks'])} tasks", "planner")
    store.save(p)
    store.emit(pid, "plan", f"Plan: {plan['stack']} — {len(plan['tasks'])} tasks"
               + (f" in {len(plan['features'])} features:\n{feature_plan.summary(plan)}" if in_features else ""))
    store.git_commit(pid, "plan + contract")
