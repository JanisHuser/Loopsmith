"""The sprint plan's rules (pure functions on the plan): sprint S0 is the architecture sprint, one feature sprint per
coherent feature after it; every user story in exactly one feature sprint, every requirement in exactly one sprint.
app/loop/sprints.py runs the sprints."""
from typing import Any

from . import stories, tickets

ARCH_ID = "S0"
FUNCTIONAL_GATES = ("tests", "run")


def normalize(plan: dict, req_ids: list[str], story_list: list[dict] | None = None) -> None:
    """Make the planner's sprints consistent, in place: S0 first, ids S0..Sn in order, every user story in exactly
    one feature sprint, every requirement in exactly one sprint (with its first story), every task in an existing
    sprint, every sprint with at least one task. Without stories, sprints list requirements directly."""
    story_reqs = {st["id"]: [r for r in st.get("requirements") or [] if r in req_ids] for st in story_list or []}
    raw = [x for x in plan.get("sprints") or [] if isinstance(x, dict)]
    arch = next((x for x in raw if str(x.get("id")) == ARCH_ID), None)
    seen_s: set[str] = set()
    seen_r: set[str] = set()
    arch_goal = str((arch or {}).get("goal") or "Architecture: skeleton of the whole system")
    sprints: list[dict[str, Any]] = [{"id": ARCH_ID, "goal": arch_goal, "stories": [], "requirements": []}]

    def add(goal: str, sts: list[str], extra: list[str], old: str) -> None:
        sts = [x for x in dict.fromkeys(sts) if x in story_reqs and x not in seen_s]
        reqs = [r for r in dict.fromkeys([*(r for x in sts for r in story_reqs[x]), *extra])
                if r in req_ids and r not in seen_r]
        seen_s.update(sts)
        seen_r.update(reqs)
        if sts or reqs:
            sprints.append({"id": "", "goal": goal or ", ".join(sts or reqs), "stories": sts, "requirements": reqs,
                            "_old": old})

    for x in raw:
        if x is not arch:
            add(str(x.get("goal") or ""), stories.ids(x.get("stories")), stories.ids(x.get("requirements")),
                str(x.get("id")))
    add("Remaining stories", [x for x in story_reqs if x not in seen_s], [], "")
    rest = [r for r in req_ids if r not in seen_r]
    if rest and len(sprints) > 1 and story_reqs:
        sprints[-1]["requirements"] += rest  # requirements no story covers: with the last feature sprint
        seen_r.update(rest)
    add("Remaining requirements", [], rest, "")
    for i, x in enumerate(sprints):
        x.update(id=f"S{i}", status="todo", rounds=0, carried=[])
    renamed = {ARCH_ID: ARCH_ID}  # planner's sprint id -> new id
    for x in sprints[1:]:
        old = x.pop("_old")
        if old:
            renamed[old] = x["id"]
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


def _home(plan: dict, st: dict) -> dict | None:
    """The sprint where a story's requirements are built: the earliest one holding any of them."""
    return next((x for x in plan["sprints"] if set(st.get("requirements") or []) & set(x["requirements"])), None)


def assign_new(plan: dict, req_ids: list[str], story_list: list[dict] | None = None) -> list[str]:
    """Stories and requirements added after planning get a sprint of their own at the end; a new story whose
    requirements are all planned already joins the sprint that builds them. Returns the new requirement ids."""
    known = {r for s in plan["sprints"] for r in s["requirements"]}
    known_s = {x for s in plan["sprints"] for x in s.get("stories") or []}
    new_s = []
    for st in story_list or []:
        if st["id"] in known_s:
            continue
        reqs = [r for r in st.get("requirements") or [] if r in req_ids]
        home = _home(plan, st)
        if reqs and all(r in known for r in reqs) and home is not None:
            home.setdefault("stories", []).append(st["id"])
        else:
            new_s.append(st["id"])
    new = list(dict.fromkeys([*(r for st in story_list or [] if st["id"] in new_s for r in st.get("requirements") or []
                                if r in req_ids and r not in known),
                              *(r for r in req_ids if r not in known)]))
    if new or new_s:
        sid = f"S{len(plan['sprints'])}"
        plan["sprints"].append({"id": sid, "goal": "Stories added later", "stories": new_s, "requirements": new,
                                "status": "todo", "rounds": 0, "carried": []})
        plan["tasks"].append({"id": f"T{len(plan['tasks']) + 1}", "title": f"Implement {', '.join(new or new_s)}",
                              "details": "", "requirements": new, "sprint": sid, "done": False})
    return new


def reconcile(plan: dict, story_list: list[dict], ticket_list: list[dict]) -> bool:
    """Keep sprints and stories consistent (plans made before user stories existed, or a duplicated story):
    sprints without a story list get the stories whose requirements they build; a story listed twice stays in the
    first sprint; an upcoming sprint left with nothing to do (no stories, requirements or tickets) is dropped.
    Returns whether the plan changed."""
    sprints = plan.get("sprints") or []
    if not sprints:
        return False
    before = [(x["id"], list(x.get("stories") or [])) for x in sprints]
    for x in sprints:
        if x.get("stories") is None:
            x["stories"] = [st["id"] for st in story_list if _home(plan, st) is x]
    seen: set[str] = set()
    for x in sprints:
        x["stories"] = [i for i in dict.fromkeys(x["stories"]) if i not in seen]
        seen.update(x["stories"])
    busy = {t["sprint"] for t in ticket_list}
    plan["sprints"] = [x for x in sprints if x["id"] == ARCH_ID or x["status"] != "todo" or x["stories"]
                       or x["requirements"] or x["id"] in busy]
    return before != [(x["id"], x["stories"]) for x in plan["sprints"]]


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


def task_instruction(plan: dict, sprint: dict, work: str, existing: bool = False) -> str:
    """Builder instruction for one ticket (`work` is its brief) within its sprint. `existing`: the project was
    imported from a repository, so S0 extends the existing code instead of laying out the whole system."""
    n_features = len(plan["sprints"]) - 1
    head = work
    if sprint["id"] == ARCH_ID:
        later = "\n".join(f"- {s['id']}: {s['goal']} ({', '.join(s['requirements'])})" for s in plan["sprints"][1:])
        if existing:
            return (f"ARCHITECTURE SPRINT (S0 of {n_features} feature sprints) ON AN EXISTING CODEBASE. {head}\n\n"
                    f"The system already exists: read the relevant code first and keep it. Add only the skeleton of "
                    f"the NEW parts the contract describes (new modules, functions, commands or endpoints with their "
                    f"real signatures) and wire them into the existing code with small edits. Never rewrite, stub "
                    f"out, rename, move or delete existing modules or tests; the existing test suite must keep "
                    f"passing. Where new feature logic is missing, raise a clear 'not implemented yet (S<n>)' error. "
                    f"Later sprints:\n{later}")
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
                     + (f" ({', '.join(s.get('stories') or s['requirements'])})" if s["requirements"] else "")
                     + (f" · carried over: {', '.join(s['carried'])}" if s.get("carried") else "")
                     for s in plan.get("sprints") or [])


def carry_over(p: dict, sid: str, why: str, failing: list[str] | None = None) -> None:
    """Close a sprint that is not done: open tickets FAILED, the sprint carried over with what still fails (given, or
    taken from the last verification results)."""
    tickets.close_sprint(p, sid)
    for x in p["plan"]["sprints"]:
        if x["id"] == sid:
            if failing is None:
                failing = [r["id"] for r in p["requirements"] if r["id"] in x["requirements"]
                           and not (r.get("result") or {}).get("passed")]
            x.update(status="carried", carried=failing or [why])
