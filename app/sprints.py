"""Scrum-like build: one architecture sprint for the whole system, then one sprint per feature.

S0 builds the walking skeleton of the complete system from the contract (layout, interfaces, wiring, test
harness, run commands). Each feature sprint S1..Sn then, on top of it:
  1. writes the acceptance checks for its own requirements (against the real architecture),
  2. builds its tasks on branch sprint-<n> and merges that into development,
  3. verifies its requirements plus those of earlier sprints (regressions) and runs fix iterations,
     at most SPRINT_MAX_ITERATIONS verification rounds; what still fails is carried over.
After the last sprint the normal whole-project loop runs as hardening (all requirements, all gates).

The pure helpers (normalize, assign_new, scope, ...) hold the rules; run() drives the pipeline.
"""
from typing import Any

from . import branches, config, guidance, store

ARCH_ID = "S0"
FUNCTIONAL_GATES = ("tests", "run")

PLAN_PROMPT = """
WORK IN SPRINTS (like Scrum). The contract still covers the COMPLETE system, but it is built in order:
- Sprint S0 is the ARCHITECTURE sprint: the walking skeleton of the whole system: the full file layout, entry
  points, every public module/class/function/CLI command/endpoint from the contract with its real signature, the
  wiring between components, setup, the unit test harness with a first passing test, and working run commands.
  S0 serves no requirement on its own.
- Then as many feature sprints S1..Sn as the system needs: each delivers ONE coherent, demoable feature,
  ordered so that each builds on the ones before. Prefer more, smaller sprints over a few big ones. Every
  requirement belongs to exactly one feature sprint.
- Every task names its sprint ("sprint": "S0", "S1", ...). Keep tasks small; a sprint has as many as it needs.
Add to the JSON: "sprints":[{"id":"S0","goal":"Architecture: ...","requirements":[]},
 {"id":"S1","goal":"...","requirements":["REQ-1"]}] and "sprint" on every task."""


# --------------------------------------------------------------------------- plan rules (pure)
def normalize(plan: dict, req_ids: list[str]) -> None:
    """Make the planner's sprints consistent, in place: S0 first, ids S0..Sn in order, every requirement in exactly
    one feature sprint, every task in an existing sprint, every sprint with at least one task."""
    raw = [s for s in plan.get("sprints") or [] if isinstance(s, dict)]
    arch = next((s for s in raw if str(s.get("id")) == ARCH_ID), None)
    features = [s for s in raw if s is not arch]
    seen: set[str] = set()
    arch_goal = str((arch or {}).get("goal") or "Architecture: skeleton of the whole system")
    sprints: list[dict[str, Any]] = [{"id": ARCH_ID, "goal": arch_goal, "requirements": []}]
    for s in features:
        reqs = [r for r in s.get("requirements") or [] if r in req_ids and r not in seen]
        seen.update(reqs)
        if reqs:
            sprints.append({"id": "", "goal": str(s.get("goal") or ", ".join(reqs)), "requirements": reqs,
                            "_old": str(s.get("id"))})
    rest = [r for r in req_ids if r not in seen]
    if rest:
        sprints.append({"id": "", "goal": "Remaining requirements", "requirements": rest, "_old": ""})
    for i, s in enumerate(sprints):
        s.update(id=f"S{i}", status="todo", rounds=0, carried=[])
    renamed = {ARCH_ID: ARCH_ID}  # planner's sprint id -> new id
    for s in sprints[1:]:
        old = s.pop("_old")
        if old:
            renamed[old] = s["id"]
    _assign_tasks(plan, sprints, renamed)
    plan["sprints"] = sprints


def _assign_tasks(plan: dict, sprints: list[dict], renamed: dict) -> None:
    by_req = {r: s["id"] for s in sprints for r in s["requirements"]}
    order = [s["id"] for s in sprints]
    for t in plan["tasks"]:
        sid = renamed.get(str(t.get("sprint") or ""))
        if sid is None:  # unknown sprint: the latest sprint that owns one of its requirements, else the architecture
            owners = [by_req[r] for r in t.get("requirements") or [] if r in by_req]
            sid = max(owners, key=order.index) if owners else ARCH_ID
        t["sprint"] = sid
    for s in sprints:
        if not any(t["sprint"] == s["id"] for t in plan["tasks"]):
            title = "Build the architecture skeleton" if s["id"] == ARCH_ID else f"Implement: {s['goal']}"
            plan["tasks"].append({"id": "", "title": title, "details": s["goal"], "requirements": s["requirements"],
                                  "sprint": s["id"], "done": False})
    plan["tasks"].sort(key=lambda t: order.index(t["sprint"]))
    for i, t in enumerate(plan["tasks"], 1):
        t["id"] = f"T{i}"


def assign_new(plan: dict, req_ids: list[str]) -> list[str]:
    """Requirements added after planning get a sprint of their own at the end. Returns their ids."""
    known = {r for s in plan["sprints"] for r in s["requirements"]}
    new = [r for r in req_ids if r not in known]
    if new:
        sid = f"S{len(plan['sprints'])}"
        plan["sprints"].append({"id": sid, "goal": "Requirements added later", "requirements": new,
                                "status": "todo", "rounds": 0, "carried": []})
        plan["tasks"].append({"id": f"T{len(plan['tasks']) + 1}", "title": f"Implement {', '.join(new)}",
                              "details": "", "requirements": new, "sprint": sid, "done": False})
    return new


def scope(plan: dict, sprint: dict) -> set[str]:
    """Requirements verified in this sprint: its own and those of every earlier sprint (regressions)."""
    out: set[str] = set()
    for s in plan["sprints"]:
        out.update(s["requirements"])
        if s["id"] == sprint["id"]:
            break
    return out


def pending(plan: dict) -> list[dict]:
    return [s for s in plan.get("sprints") or [] if s["status"] not in ("done", "carried")]


def number(sprint: dict) -> int:
    return int(sprint["id"][1:])


def task_instruction(plan: dict, sprint: dict, task: dict) -> str:
    n_features = len(plan["sprints"]) - 1
    head = f"{task['id']}: {task['title']}\n{task.get('details', '')}"
    if sprint["id"] == ARCH_ID:
        later = "\n".join(f"- {s['id']}: {s['goal']} ({', '.join(s['requirements'])})" for s in plan["sprints"][1:])
        return (f"ARCHITECTURE SPRINT (S0 of {n_features} feature sprints). {head}\n\n"
                f"Build the walking skeleton of the WHOLE system exactly as the contract says: full file layout, "
                f"entry points, every public module/class/function/command/endpoint with its real signature, the "
                f"wiring between them, setup, a unit test harness with at least one passing test, and run commands "
                f"that work. Feature logic comes in later sprints. Where it is missing, raise or return a clear "
                f"'not implemented yet (S<n>)' error; never fake results. Later sprints:\n{later}")
    return (f"SPRINT {sprint['id']} of {n_features}: {sprint['goal']} "
            f"(requirements {', '.join(sprint['requirements'])}). {head}\n\n"
            f"Implement this feature completely on top of the existing architecture. Keep the contract, replace the "
            f"'not implemented yet' parts this feature needs, and keep everything from earlier sprints working "
            f"(re-run their acceptance checks).")


def summary(plan: dict) -> str:
    marks = {"done": "✅", "carried": "⚠️", "active": "▶", "todo": "⬜"}
    return "\n".join(f"{marks.get(s['status'], '⬜')} {s['id']} {s['goal']}"
                     + (f" ({', '.join(s['requirements'])})" if s["requirements"] else "")
                     + (f" · carried over: {', '.join(s['carried'])}" if s.get("carried") else "")
                     for s in plan.get("sprints") or [])


# --------------------------------------------------------------------------- driver
def _save_sprint(pid: str, sid: str, **fields) -> dict:
    p = store.load(pid)
    for s in p["plan"]["sprints"]:
        if s["id"] == sid:
            s.update(fields)
    store.save(p)
    return p


def run(pid: str, stop_ev) -> None:
    """Run every sprint that is not finished yet, then hand over to the hardening loop."""
    p = store.load(pid)
    if assign_new(p["plan"], [r["id"] for r in p["requirements"]]):
        store.save(p)
    for sprint in pending(store.load(pid)["plan"]):
        _run_sprint(pid, stop_ev, sprint["id"])
    p = store.load(pid)
    store.update(pid, built=True, max_iterations=p["iteration"] + config.MAX_ITERATIONS)
    store.emit(pid, "sprint", f"Sprints finished:\n{summary(p['plan'])}\nHardening: verifying the whole project")


def _run_sprint(pid: str, stop_ev, sid: str) -> None:
    from . import pipeline as pl
    p = _save_sprint(pid, sid, status="active")
    sprint = next(s for s in p["plan"]["sprints"] if s["id"] == sid)
    label = f"Sprint {sid}: {sprint['goal']}"
    store.emit(pid, "sprint", f"{label} started", sprint=sid)
    if sprint["requirements"]:
        pl._ensure_checks(pid, stop_ev, only=set(sprint["requirements"]))
    _build(pid, stop_ev, sprint, label)
    _verify_fix(pid, stop_ev, sid, label)
    p = store.load(pid)
    sprint = next(s for s in p["plan"]["sprints"] if s["id"] == sid)
    store.git_commit(pid, f"sprint {sid} {sprint['status']}")
    store.emit(pid, "sprint", f"{label}: {sprint['status']}"
               + (f" · carried over: {', '.join(sprint['carried'])}" if sprint["carried"] else ""), sprint=sid)


def _build(pid: str, stop_ev, sprint: dict, label: str) -> None:
    from . import pipeline as pl
    tasks = [t for t in store.load(pid)["plan"]["tasks"] if t["sprint"] == sprint["id"] and not t.get("done")]
    if not tasks:
        return
    ws = store.workspace(pid)
    store.git_commit(pid, f"before sprint {sprint['id']}", push=False)
    name = branches.start(ws, branches.sprint_branch(number(sprint)))
    for t in tasks:
        pl._phase(pid, "building", f"{label} · {t['id']}: {t['title']}")
        p = store.load(pid)
        pl._run_builder(pid, stop_ev, f"builder:{t['id']}", task_instruction(p["plan"], sprint, t),
                        focus=sprint["requirements"] or None)
        p = store.load(pid)
        for tt in p["plan"]["tasks"]:
            if tt["id"] == t["id"]:
                tt["done"] = True
        store.save(p)
    store.git_commit(pid, f"sprint {sprint['id']}: leftovers", push=False)
    branches.finish(ws, name)
    store.emit(pid, "info", f"{label}: merged {name} into {branches.DEV_BRANCH}")


def _verify_fix(pid: str, stop_ev, sid: str, label: str) -> None:
    """Verify (this sprint + earlier ones) and fix until it passes or the round budget is spent."""
    from . import pipeline as pl
    budget = max(1, config.SPRINT_MAX_ITERATIONS)
    best, stalled = -1, False
    for round_no in range(1, budget + 1):
        p = store.load(pid)
        sprint = next(s for s in p["plan"]["sprints"] if s["id"] == sid)
        results, gates = pl._verify(pid, stop_ev, scope=scope(p["plan"], sprint))
        failing = [r for r in results if not r["passed"]]
        blocked = [k for k in pl.failing_gates(gates, guidance.effective(p)) if k in FUNCTIONAL_GATES]
        n_pass = len(results) - len(failing)
        store.emit(pid, "iteration", f"{label} · round {round_no}/{budget}: {n_pass}/{len(results)} requirements met"
                   + (f" · failing gates: {', '.join(blocked)}" if blocked else ""),
                   passed=n_pass, total=len(results), gates=blocked, sprint=sid)
        if not failing and not blocked:
            _save_sprint(pid, sid, status="done", rounds=round_no, carried=[])
            return
        if round_no == budget:
            _save_sprint(pid, sid, status="carried", rounds=round_no,
                         carried=[r["id"] for r in failing] + [f"gate:{k}" for k in blocked])
            return
        score = n_pass + sum(1 for k in FUNCTIONAL_GATES if k not in blocked)
        stalled, best = score <= best, max(best, score)
        p = store.update(pid, iteration=p["iteration"] + 1)
        _save_sprint(pid, sid, rounds=round_no)
        pl._fix_iteration(pid, stop_ev, p["iteration"], failing, blocked, gates, stalled)
