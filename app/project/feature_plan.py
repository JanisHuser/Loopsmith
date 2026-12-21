"""The feature plan's rules (pure functions on the plan): F0 is the architecture, then one feature per coherent
piece of functionality, ordered so that a feature comes after every feature it needs (`after`); every user story in
exactly one feature, every requirement in exactly one feature. app/loop/features.py builds the features.

A requirement's criteria are built and verified in its feature, unless a later feature claims some of them
(`"criteria": ["REQ-1.9"]`): those need that feature's work (REQ-1's import from a web page needs the importer of F6),
so they are held only from that feature on (later_criteria, domain/checks.py).

The plan keeps them under `plan["features"]`; tickets and planned tasks name theirs in `feature`. Older projects called
them sprints (`plan["sprints"]`, ticket `sprint`, ids S0..Sn): `migrate` turns those into features when they load.
"""
import re
from typing import Any

from ..domain import criteria
from . import stories, tickets

ARCH_ID = "F0"
EXISTING_GOAL = "Groundwork in the existing architecture (no restructuring)"
EXISTING_TASK = "Check that the existing setup, tests and run commands work"
KEEP_ARCHITECTURE = ("The existing architecture is fixed (docs/notes/codebase-analysis.md): extend the existing "
                     "modules in their style, add no new framework or layout, and never restructure, move or rewrite "
                     "existing code.")
FUNCTIONAL_GATES = ("tests", "run")
CRITERION = re.compile(r"REQ-\d+\.\d+")


def _fid(i: int) -> str:
    return f"F{i}"


def _rekey(d: dict, old: str, new: str) -> bool:
    """Rename key `old` to `new` in `d` (an existing `new` wins). Returns whether `old` was there."""
    if old not in d:
        return False
    value = d.pop(old)
    d.setdefault(new, value)
    return True


def migrate(p: dict) -> bool:
    """Older projects planned sprints: `plan["sprints"]` becomes `plan["features"]`, `sprint` on tasks and tickets
    becomes `feature`, and the ids S0..Sn become F0..Fn (in the plan, its tasks and the tickets). Returns whether
    anything changed."""
    plan = p.get("plan") or {}
    changed = _rekey(plan, "sprints", "features")
    for t in [*(plan.get("tasks") or []), *(p.get("tickets") or [])]:
        changed = _rekey(t, "sprint", "feature") or changed
    old = {x["id"]: _fid(int(x["id"][1:])) for x in plan.get("features") or []
           if re.fullmatch(r"S\d+", str(x.get("id")))}
    if not old:
        return changed
    for x in plan["features"]:
        x["id"] = old.get(x["id"], x["id"])
        x["after"] = [old.get(a, a) for a in x.get("after") or []]
    for t in [*(plan.get("tasks") or []), *(p.get("tickets") or [])]:
        t["feature"] = old.get(t.get("feature"), t.get("feature"))
    return True


def _order(raw: list[dict]) -> list[dict]:
    """The planner's features in build order: each after the features it names in `after`, otherwise in the order
    given. A cycle is broken by taking the earliest feature still waiting."""
    ids = {str(x.get("id")) for x in raw}
    waits = {id(x): [str(a) for a in stories.ids(x.get("after")) if str(a) in ids] for x in raw}
    out: list[dict] = []
    done: set[str] = set()
    todo = list(raw)
    while todo:
        nxt = next((x for x in todo if all(a in done for a in waits[id(x)])), todo[0])
        todo.remove(nxt)
        out.append(nxt)
        done.add(str(nxt.get("id")))
    return out


def normalize(plan: dict, req_ids: list[str], story_list: list[dict] | None = None, existing: bool = False) -> None:
    """Make the planner's features consistent, in place: F0 first, then in build order (`after`), ids F0..Fn,
    every user story in exactly one feature, every requirement in exactly one feature (with its first story), every
    task in an existing feature, every feature with at least one task. Without stories, features list requirements
    directly. The planner writes `features` (older planners: `sprints`); the result is kept in plan["features"].
    `existing`: an existing codebase, where F0 is groundwork within its architecture, not a new skeleton."""
    story_reqs = {st["id"]: [r for r in st.get("requirements") or [] if r in req_ids] for st in story_list or []}
    raw = [x for x in plan.pop("features", None) or plan.pop("sprints", None) or [] if isinstance(x, dict)]
    for t in plan.get("tasks") or []:
        t["feature"] = t.get("feature") or t.pop("sprint", None)
        t.pop("sprint", None)
    arch = next((x for x in raw if str(x.get("id")) in (ARCH_ID, "S0")), None)
    seen_s: set[str] = set()
    seen_r: set[str] = set()
    seen_c: set[str] = set()
    default_goal = EXISTING_GOAL if existing else "Architecture: skeleton of the whole system"
    arch_goal = str((arch or {}).get("goal") or default_goal)
    features: list[dict[str, Any]] = [{"id": ARCH_ID, "goal": arch_goal, "stories": [], "requirements": [],
                                      "_old": "", "_after": []}]

    def add(goal: str, sts: list[str], extra: list[str], old: str, after: list[str] | None = None,
            claims: list[str] | None = None) -> None:
        sts = [x for x in dict.fromkeys(sts) if x in story_reqs and x not in seen_s]
        reqs = [r for r in dict.fromkeys([*(r for x in sts for r in story_reqs[x]), *extra])
                if r in req_ids and r not in seen_r]
        crit = [c for c in dict.fromkeys(claims or []) if criteria.requirement(c) in req_ids and c not in seen_c
                and CRITERION.fullmatch(c) and criteria.requirement(c) not in reqs]  # its own: no claim needed
        seen_s.update(sts)
        seen_r.update(reqs)
        seen_c.update(crit)
        if sts or reqs or crit:
            features.append({"id": "", "goal": goal or ", ".join(sts or reqs or crit), "stories": sts,
                             "requirements": reqs, **({"criteria": crit} if crit else {}), "_old": old,
                             "_after": after or []})

    for x in _order([x for x in raw if x is not arch]):
        add(str(x.get("goal") or ""), stories.ids(x.get("stories")), stories.ids(x.get("requirements")),
            str(x.get("id")), [str(a) for a in stories.ids(x.get("after"))],
            [str(c) for c in x.get("criteria") or [] if isinstance(c, str)])
    add("Remaining stories", [x for x in story_reqs if x not in seen_s], [], "")
    rest = [r for r in req_ids if r not in seen_r]
    if rest and len(features) > 1 and story_reqs:
        features[-1]["requirements"] += rest  # requirements no story covers: with the last feature
        seen_r.update(rest)
    add("Remaining requirements", [], rest, "")
    for i, x in enumerate(features):
        x.update(id=_fid(i), status="todo", rounds=0, carried=[])
    renamed = {ARCH_ID: ARCH_ID, "S0": ARCH_ID}  # planner's feature id -> new id
    for x in features[1:]:
        if x["_old"]:
            renamed[x["_old"]] = x["id"]
    for x in features:
        x.pop("_old")
        x["after"] = [renamed[a] for a in dict.fromkeys(x.pop("_after")) if renamed.get(a) not in (None, x["id"])]
    _assign_tasks(plan, features, renamed, existing)
    plan["features"] = features


def _assign_tasks(plan: dict, features: list[dict], renamed: dict, existing: bool = False) -> None:
    by_req = {r: s["id"] for s in features for r in s["requirements"]}
    order = [s["id"] for s in features]
    for t in plan["tasks"]:
        sid = renamed.get(str(t.get("feature") or ""))
        if sid is None:  # unknown feature: the latest one that owns one of its requirements, else F0
            owners = [by_req[r] for r in t.get("requirements") or [] if r in by_req]
            sid = max(owners, key=order.index) if owners else ARCH_ID
        t["feature"] = sid
    for s in features:
        if not any(t["feature"] == s["id"] for t in plan["tasks"]):
            arch_title = EXISTING_TASK if existing else "Build the architecture skeleton"
            title = arch_title if s["id"] == ARCH_ID else f"Implement: {s['goal']}"
            plan["tasks"].append({"id": "", "title": title, "details": s["goal"], "requirements": s["requirements"],
                                  "feature": s["id"], "done": False})
    plan["tasks"].sort(key=lambda t: order.index(t["feature"]))
    for i, t in enumerate(plan["tasks"], 1):
        t["id"] = f"T{i}"


def _home(plan: dict, st: dict) -> dict | None:
    """The feature where a story's requirements are built: the earliest one holding any of them."""
    return next((x for x in plan["features"] if set(st.get("requirements") or []) & set(x["requirements"])), None)


def assign_new(plan: dict, req_ids: list[str], story_list: list[dict] | None = None) -> list[str]:
    """Stories and requirements added after planning get a feature of their own at the end; a new story whose
    requirements are all planned already joins the feature that builds them. Returns the new requirement ids."""
    known = {r for s in plan["features"] for r in s["requirements"]}
    known_s = {x for s in plan["features"] for x in s.get("stories") or []}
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
        sid = _fid(len(plan["features"]))
        plan["features"].append({"id": sid, "goal": "Stories added later", "stories": new_s, "requirements": new,
                                "status": "todo", "rounds": 0, "carried": [], "after": []})
        plan["tasks"].append({"id": f"T{len(plan['tasks']) + 1}", "title": f"Implement {', '.join(new or new_s)}",
                              "details": "", "requirements": new, "feature": sid, "done": False})
    return new


def reconcile(plan: dict, story_list: list[dict], ticket_list: list[dict]) -> bool:
    """Keep features and stories consistent (plans made before user stories existed, or a duplicated story):
    features without a story list get the stories whose requirements they build; a story listed twice stays in the
    first feature; an upcoming feature left with nothing to do (no stories, requirements or tickets) is dropped.
    Returns whether the plan changed."""
    features = plan.get("features") or []
    if not features:
        return False
    before = [(x["id"], list(x.get("stories") or [])) for x in features]
    for x in features:
        if x.get("stories") is None:
            x["stories"] = [st["id"] for st in story_list if _home(plan, st) is x]
    seen: set[str] = set()
    for x in features:
        x["stories"] = [i for i in dict.fromkeys(x["stories"]) if i not in seen]
        seen.update(x["stories"])
    busy = {t["feature"] for t in ticket_list}
    plan["features"] = [x for x in features if x["id"] == ARCH_ID or x["status"] != "todo" or x["stories"]
                       or x["requirements"] or x["id"] in busy]
    return before != [(x["id"], x["stories"]) for x in plan["features"]]


FINISHED = ("done", "carried")


def scope(plan: dict, feature: dict) -> set[str]:
    """Requirements verified in this feature: its own, those whose criteria it claims, and those of every finished
    feature (regressions). Features still running beside it are not merged into it yet, so they are not its
    regression scope."""
    out: set[str] = {*feature["requirements"], *(criteria.requirement(c) for c in feature.get("criteria") or [])}
    for s in plan["features"]:
        if s["status"] in FINISHED:
            out.update([*s["requirements"], *(criteria.requirement(c) for c in s.get("criteria") or [])])
    return out


def later_criteria(plan: dict, feature: dict | None) -> set[str]:
    """Criteria not held in this feature: claimed by another feature that has not finished (it delivers them).
    With no feature (the whole project at once): none."""
    if feature is None:
        return set()
    return {c for s in plan.get("features") or [] if s["id"] != feature["id"] and s["status"] not in FINISHED
            for c in s.get("criteria") or []}


def held_elsewhere(p: dict, feature: dict | None) -> set[str]:
    """Requirements not completed in this feature: tickets of another unfinished feature serve them too. The recipe
    manager's F1 owned REQ-1 with a CRUD and a search ticket while F6's tickets import recipes for REQ-1, and F1's
    search ticket was held to the imports. They are verified where the last feature that serves them finishes (its own
    requirement, or a finished feature's, its regression scope). With no feature: none."""
    if feature is None:
        return set()
    others = {s["id"] for s in pending(p.get("plan") or {}) if s["id"] != feature["id"]}
    return {r for t in tickets.all_(p) if t.get("feature") in others and t["status"] not in ("cancelled", "failed")
            for r in t.get("requirements") or []}


def own_criteria(p: dict, feature: dict) -> list[str]:
    """The criteria this feature delivers, in order: those of its requirements that no unfinished feature claims
    (later_criteria), then those it claims of other requirements (feature["criteria"], those that still exist)."""
    reqs = {r["id"]: r for r in p.get("requirements") or []}
    later = later_criteria(p.get("plan") or {}, feature)
    own = [c for rid in feature.get("requirements") or [] if rid in reqs for c in criteria.ids(reqs[rid])
           if c not in later]
    known = criteria.of(p)
    return list(dict.fromkeys([*own, *(c for c in feature.get("criteria") or [] if c in known)]))


def others_work(plan: dict, requirements: list[str]) -> str:
    """The unfinished features that do not own `requirements`, as a judge reads them: their work is not missing, it
    comes later. '' when there are none. Without it a reviewer took a "not implemented yet (F4)" for a gap of the
    feature it judged, and the worker built F4 and broke the tests of its placeholders."""
    own = set(requirements)
    rows = [f"- {s['id']}: {s['goal']} ({', '.join(s['requirements']) or 'no requirement of its own'})"
            for s in pending(plan) if not own & set(s["requirements"])]
    if not rows:
        return ""
    return ("\n\nOTHER FEATURES, NOT BUILT YET (a \"not implemented yet (Fn)\" placeholder of one of them is right as "
            "it is: never a reason to fail, and never ask to implement it here):\n" + "\n".join(rows))


def pending(plan: dict) -> list[dict]:
    return [s for s in plan.get("features") or [] if s["status"] not in FINISHED]


def ready(plan: dict, running: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """Pending features that may start now, in plan order: not running yet, and every feature they build on
    (`after`, and the architecture F0 for every other feature) finished."""
    ids = {s["id"] for s in plan.get("features") or []}
    finished = {s["id"] for s in plan.get("features") or [] if s["status"] in FINISHED}
    out = []
    for s in pending(plan):
        needs = {a for a in s.get("after") or [] if a in ids}
        if s["id"] != ARCH_ID and ARCH_ID in ids:
            needs.add(ARCH_ID)
        if s["id"] not in running and needs <= finished:
            out.append(s)
    return out


def number(feature: dict) -> int:
    return int(feature["id"][1:])


def task_instruction(plan: dict, feature: dict, work: str, existing: bool = False) -> str:
    """Builder instruction for one ticket (`work` is its brief) within its feature. `existing`: the project was
    imported from a repository, so F0 is groundwork in the existing architecture instead of laying out the whole
    system, and every feature keeps that architecture."""
    n_features = len(plan["features"]) - 1
    head = work
    if feature["id"] == ARCH_ID:
        later = "\n".join(f"- {s['id']}: {s['goal']} ({', '.join(s['requirements'])})" for s in plan["features"][1:])
        if existing:
            return (f"GROUNDWORK (F0, before {n_features} features) ON AN EXISTING CODEBASE. {head}\n\n"
                    f"The system and its architecture already exist: read docs/notes/codebase-analysis.md and the "
                    f"relevant code first, and keep them. Make only the small shared preparations the contract needs "
                    f"for the new parts (new modules, functions, commands or endpoints with their real signatures, "
                    f"in the existing packages and style) and wire them into the existing code with small edits. "
                    f"{KEEP_ARCHITECTURE} Never stub out, rename or delete existing modules or tests; the existing "
                    f"test suite must keep passing. Where new feature logic is missing, raise a clear 'not "
                    f"implemented yet (F<n>)' error. Later features:\n{later}")
        return (f"ARCHITECTURE (F0, before {n_features} features). {head}\n\n"
                f"Build the walking skeleton of the WHOLE system exactly as the contract says: full file layout, "
                f"entry points, every public module/class/function/command/endpoint with its real signature, the "
                f"wiring between them, setup, a unit test harness with at least one passing test, and run commands "
                f"that work. Feature logic comes in later features. Where it is missing, raise or return a clear "
                f"'not implemented yet (F<n>)' error; never fake results. Later features:\n{later}")
    after = f", builds on {', '.join(feature['after'])}" if feature.get("after") else ""
    return (f"FEATURE {feature['id']} of {n_features}: {feature['goal']} "
            f"(requirements {', '.join(feature['requirements'])}{after}). {head}\n\n"
            f"Implement this ticket completely on top of the existing architecture. Keep the contract, replace the "
            f"'not implemented yet' parts this ticket needs, and keep everything from earlier features working "
            f"(re-run their acceptance checks). QA checks the ticket as soon as you finish."
            + (f" {KEEP_ARCHITECTURE}" if existing else ""))


def summary(plan: dict) -> str:
    marks = {"done": "✅", "carried": "⚠️", "active": "▶", "todo": "⬜"}
    return "\n".join(f"{marks.get(s['status'], '⬜')} {s['id']} {s['goal']}"
                     + (f" [after {', '.join(s['after'])}]" if s.get("after") else "")
                     + (f" ({', '.join(s.get('stories') or s['requirements'])})" if s["requirements"] else "")
                     + (f" · carried over: {', '.join(s['carried'])}" if s.get("carried") else "")
                     for s in plan.get("features") or [])


def carry_over(p: dict, sid: str, why: str, failing: list[str] | None = None) -> None:
    """Close a feature that is not done: open tickets FAILED, the feature carried over with what still fails (given,
    or taken from the last verification results)."""
    tickets.close_feature(p, sid)
    for x in p["plan"]["features"]:
        if x["id"] == sid:
            if failing is None:
                failing = [r["id"] for r in p["requirements"] if r["id"] in x["requirements"]
                           and not (r.get("result") or {}).get("passed")]
            x.update(status="carried", carried=failing or [why])
