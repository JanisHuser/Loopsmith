"""Scrum-like build: one architecture sprint for the whole system, then one sprint per feature.

S0 builds the walking skeleton of the complete system from the contract (layout, interfaces, wiring, test
harness, run commands). Each feature sprint S1..Sn then, on top of it:
  1. writes the acceptance checks for its own requirements (against the real architecture),
  2. builds its tasks on branch sprint-<n> and merges that into development,
  3. verifies its requirements plus those of earlier sprints (regressions) and runs fix iterations,
     at most SPRINT_MAX_ITERATIONS verification rounds; what still fails is carried over.
After the last sprint the normal whole-project loop runs as hardening (all requirements, all gates).

Work inside a sprint runs through the ticket pool (app/tickets.py): the Scrum Master agent (app/scrum.py) plans
the sprint into tickets, builders take them one at a time (one commit each), QA reopens the tickets of every
failing requirement (a failure no ticket owns, such as a gate, becomes a bug), fixers work on those, and what is
not done when the sprint ends is failed.

The pure helpers (normalize, assign_new, scope, ...) hold the rules; run() drives the pipeline.
"""
from typing import Any

from ..workspace import branches
from ..core import config, guidance, store
from ..agents import scrum_master as scrum
from ..project import stories, tickets

ARCH_ID = "S0"
FUNCTIONAL_GATES = ("tests", "run")

PLAN_PROMPT = """
WORK IN SPRINTS (like Scrum). The contract still covers the COMPLETE system, but it is built in order:
- Sprint S0 is the ARCHITECTURE sprint: the walking skeleton of the whole system: the full file layout, entry
  points, every public module/class/function/CLI command/endpoint from the contract with its real signature, the
  wiring between components, setup, the unit test harness with a first passing test, and working run commands.
  S0 serves no requirement on its own.
- Then as many feature sprints S1..Sn as the system needs: each delivers ONE coherent, demoable feature,
  ordered so that each builds on the ones before. Prefer more, smaller sprints over a few big ones. Sprints are
  planned in USER STORIES: every story belongs to exactly one feature sprint, and its requirements are built and
  verified there. Requirements that no story covers go to the sprint where they fit ("requirements").
- Every task names its sprint ("sprint": "S0", "S1", ...). Keep tasks small; a sprint has as many as it needs.
Add to the JSON: "sprints":[{"id":"S0","goal":"Architecture: ...","stories":[],"requirements":[]},
 {"id":"S1","goal":"...","stories":["US-1"],"requirements":[]}] and "sprint" on every task."""


# --------------------------------------------------------------------------- plan rules (pure)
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


def task_instruction(plan: dict, sprint: dict, work: str) -> str:
    """Builder instruction for one ticket (`work` is its brief) within its sprint."""
    n_features = len(plan["sprints"]) - 1
    head = work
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
                     + (f" ({', '.join(s.get('stories') or s['requirements'])})" if s["requirements"] else "")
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


def run(pid: str, stop_ev) -> bool:
    """Run every sprint that is not finished yet, then hand over to the hardening loop. False when a sprint failed
    QA and the loop stopped for the user (SPRINT_ON_FAIL=stop)."""
    p = store.load(pid)
    before = len(p["plan"]["sprints"])
    assign_new(p["plan"], [r["id"] for r in p["requirements"]], p.get("stories") or [])
    if len(p["plan"]["sprints"]) > before:
        store.save(p)
    ran: set[str] = set()
    while (todo := [x for x in pending(store.load(pid)["plan"]) if x["id"] not in ran]):  # re-read: changes may add
        ran.add(todo[0]["id"])                                                          # sprints on the way
        from . import pipeline as pl
        pl.between_iterations(pid, stop_ev, f"before sprint {todo[0]['id']}")
        if not _run_sprint(pid, stop_ev, todo[0]["id"]):
            return False
    p = store.load(pid)
    store.update(pid, built=True, max_iterations=p["iteration"] + config.MAX_ITERATIONS)
    store.emit(pid, "sprint", f"Sprints finished:\n{summary(p['plan'])}\nHardening: verifying the whole project")
    return True


def _run_sprint(pid: str, stop_ev, sid: str) -> bool:
    """One sprint. False when it failed QA and the loop stops for the user."""
    from . import pipeline as pl
    p = _save_sprint(pid, sid, status="active")
    sprint = next(s for s in p["plan"]["sprints"] if s["id"] == sid)
    label = f"Sprint {sid}: {sprint['goal']}"
    store.emit(pid, "sprint", f"{label} started", sprint=sid)
    if sprint["requirements"]:
        pl._ensure_checks(pid, stop_ev, only=set(sprint["requirements"]))
    _build(pid, stop_ev, sprint, label)
    if not _verify_fix(pid, stop_ev, sid, label):
        return False
    p = store.load(pid)
    sprint = next(s for s in p["plan"]["sprints"] if s["id"] == sid)
    store.git_commit(pid, f"sprint {sid} {sprint['status']}")
    store.emit(pid, "sprint", f"{label}: {sprint['status']}"
               + (f" · carried over: {', '.join(sprint['carried'])}" if sprint["carried"] else ""), sprint=sid)
    return True


def _build(pid: str, stop_ev, sprint: dict, label: str) -> None:
    """Sprint planning (Scrum Master), then builders take the sprint's tickets one by one on sprint-<n>."""
    from . import pipeline as pl
    sid = sprint["id"]
    p = store.load(pid)
    if not tickets.for_sprint(p, sid):
        pl._phase(pid, "planning", f"{label} · sprint planning")
        pl._step(pid, "sprint_planning", f"Scrum Master: planning sprint {sid} into tickets")
        scrum.plan_sprint(pid, stop_ev, sprint, pl._meter(p))
        if stop_ev.is_set():
            raise pl._Stopped()
    ws = store.workspace(pid)
    store.git_commit(pid, f"sprint {sid} planned", push=False)
    name = branches.start(ws, branches.sprint_branch(number(sprint)))
    _mutate(pid, lambda p: tickets.requeue_orphans(p, sid))  # a resumed run: nobody works on those any more
    while (t := _mutate(pid, lambda p: tickets.take(p, sid, "worker-1"))) is not None:
        _work(pid, stop_ev, sprint, t, label)
    p = store.load(pid)
    for task in p["plan"]["tasks"]:
        if task.get("sprint") == sid:
            task["done"] = True
    tickets.to_qa(p, sid)
    store.save(p)
    store.git_commit(pid, f"sprint {sid}: bookkeeping", push=False)
    branches.finish(ws, name)
    store.emit(pid, "info", f"{label}: merged {name} into {branches.DEV_BRANCH}")


def _work(pid: str, stop_ev, sprint: dict, t: dict, label: str) -> None:
    """One worker run on one ticket: IN_PROGRESS, then REVIEW (submitted) or back to READY / FAILED."""
    from . import pipeline as pl
    role = f"builder:{t['id']}"
    _mutate(pid, lambda p: tickets.set_status(p, t["id"], "in_progress", role))
    pl._phase(pid, "building", f"{label} · {t['id']}: {t['title']}")
    p = store.load(pid)
    work = tickets.pointer(tickets.get(p, t["id"]) or t)
    res = pl._run_builder(pid, stop_ev, role, task_instruction(p["plan"], sprint, work),
                          focus=t["requirements"] or sprint["requirements"] or None, squash=True,
                          ref=("ticket", t["id"]))
    if (tickets.get(store.load(pid), t["id"]) or {}).get("waiting_on"):
        return  # the worker asked the user; the ticket stays BLOCKED until the answer
    if res.get("ok"):
        _mutate(pid, lambda p: tickets.submit(p, t["id"], role, res.get("report")))
    else:
        _mutate(pid, lambda p: tickets.retry(p, t["id"], role, res["result"][:200], config.TASK_MAX_RETRIES))


def work_on(pid: str, stop_ev, tid: str) -> None:
    """A worker builds one ticket the user handed over, outside the sprint loop, on its own branch `ticket-<id>`
    that is merged into the development branch. The ticket ends in REVIEW (QA verifies it when its sprint is
    verified) or back in READY / FAILED; the project keeps the status it had."""
    p = store.load(pid)
    before = p["status"]
    t = tickets.get(p, tid)
    sprint = next((s for s in (p.get("plan") or {}).get("sprints") or [] if t and s["id"] == t["sprint"]), None)
    if t is None or sprint is None:
        raise RuntimeError(f"{tid} has no sprint in the plan")
    ws = store.workspace(pid)
    store.git_commit(pid, f"before {tid}", push=False)
    name = branches.start(ws, f"ticket-{tid.lower()}")
    _work(pid, stop_ev, sprint, t, f"{tid} (given by you)")
    store.git_commit(pid, f"{tid}: bookkeeping", push=False)
    branches.finish(ws, name)
    t = tickets.get(store.load(pid), tid) or t
    store.update(pid, status=before, phase_detail=f"{tid}: {t['status']} after the worker run")
    store.emit(pid, "info", f"{tid}: worker finished, ticket is {t['status']}; merged {name} into "
               f"{branches.DEV_BRANCH}")


def _mutate(pid: str, fn):
    """Load, change and save the project in one step; returns what fn returned."""
    p = store.load(pid)
    out = fn(p)
    store.save(p)
    return out


def _qa(pid: str, sid: str, results: list[dict], blocked: list[str], gates: dict, stalled: bool,
        round_no: int) -> None:
    """QA verdicts per story after a verification round: PASS -> DONE; FAIL -> the tickets that own the story are
    REOPENED with the finding. A failure no ticket of the sprint owns (a gate, an earlier sprint's story) becomes a
    bug ticket. Bugs whose failure is gone are DONE."""
    from . import pipeline as pl
    p = store.load(pid)
    failing = [r for r in results if not r["passed"]]  # FAIL and NEEDS_REVIEW (no fix work for the latter)
    failed = {r["id"] for r in failing} | {f"gate:{k}" for k in blocked}
    items = pl.fix_items(p, failing, blocked, gates, stalled)
    details = {r["id"]: f"{r['id']} needs review: it could not be verified automatically" for r in failing}
    details.update({item["key"]: item["instruction"] for item in items})
    tickets.apply_qa(p, sid, {r["id"] for r in results if r["passed"]}, failed, not blocked, round_no, details)
    for item in items:
        if any(t["status"] == "reopened" for t in tickets.owners(p, sid, item["key"])):
            continue  # the failing ticket itself goes back; no new ticket
        what = item["key"].replace("gate:", "the ") + (" gate" if item["key"].startswith("gate:") else "")
        tickets.file_bug(p, sid, item["key"], f"{what} fails QA", item["instruction"], item["requirements"],
                         round_no)
    store.save(p)


def _fix_targets(p: dict, sid: str, key: str) -> list[dict]:
    """The tickets a fix for failure `key` works on: its reopened owners (most recent last), else its bug."""
    out = [t for t in tickets.owners(p, sid, key) if t["status"] in ("reopened", "in_progress")]  # creation order
    if out:
        return out
    return [t for t in tickets.for_sprint(p, sid) if t["type"] == "bug" and t["key"] == key][:1]


def _fix_hook(pid: str, sid: str):
    """Fix agents work on the ticket of their failure (the reopened owners, or the bug): in progress while fixing,
    back to QA when committed. The fixer sees the ticket (with its comments) and can answer on it."""
    def on_item(item: dict, phase: str, res: dict | None = None) -> str:
        p = store.load(pid)
        targets = _fix_targets(p, sid, item["key"])
        if not targets:
            return ""
        lead = targets[-1]
        if phase == "start":
            for t in targets:
                if t["status"] != "in_progress":
                    tickets.set_status(p, t["id"], "assigned", item["role"])
                    tickets.set_status(p, t["id"], "in_progress", item["role"])
            item["ref"] = ("ticket", lead["id"])
        else:
            for t in targets:
                tickets.set_status(p, t["id"], "qa", item["role"], "fix committed; QA verifies it next round")
            tickets.attach_report(p, lead["id"], item["role"], (res or {}).get("report"))
        store.save(p)
        others = [t["id"] for t in targets[:-1]]
        head = tickets.pointer(lead) + (f"\n(also fixes {', '.join(others)})" if others else "")
        return head + "\n\n" if phase == "start" else ""
    return on_item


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


def _verify_fix(pid: str, stop_ev, sid: str, label: str) -> bool:
    """Verify (this sprint + earlier ones) and fix until it passes or this run's round budget is spent. Then either
    stop the loop for the user (SPRINT_ON_FAIL=stop, the default; continuing gives the sprint another budget) or carry
    the sprint over. Returns whether the loop may go on."""
    from . import pipeline as pl
    budget = max(1, config.SPRINT_MAX_ITERATIONS)
    done_before = next(x for x in store.load(pid)["plan"]["sprints"] if x["id"] == sid).get("rounds") or 0
    best, stalled = -1, False
    for round_no in range(1, budget + 1):
        p = store.load(pid)
        sprint = next(s for s in p["plan"]["sprints"] if s["id"] == sid)
        if pl.between_iterations(pid, stop_ev, f"before QA round {round_no} of sprint {sid}",
                                 only=scope(p["plan"], sprint)):
            p = store.load(pid)
            sprint = next(s for s in p["plan"]["sprints"] if s["id"] == sid)
        results, gates = pl._verify(pid, stop_ev, scope=scope(p["plan"], sprint), smoke_blocks=False,
                                    label=f"{sid} r{done_before + round_no}")
        failing = [r for r in results if not r["passed"]]
        blocked = [k for k in pl.failing_gates(gates, guidance.effective(p)) if k in FUNCTIONAL_GATES]
        n_pass = len(results) - len(failing)
        rounds = done_before + round_no
        store.emit(pid, "iteration", f"{label} · round {round_no}/{budget}: {n_pass}/{len(results)} requirements met"
                   + (f" · failing gates: {', '.join(blocked)}" if blocked else ""),
                   passed=n_pass, total=len(results), gates=blocked, sprint=sid)
        score = n_pass + sum(1 for k in FUNCTIONAL_GATES if k not in blocked)
        stalled, best = score <= best, max(best, score)
        _qa(pid, sid, results, blocked, gates, stalled, rounds)
        if not failing and not blocked:
            _mutate(pid, lambda p: tickets.close_sprint(p, sid))
            _save_sprint(pid, sid, status="done", rounds=rounds, carried=[])
            return True
        what = [r["id"] for r in failing] + [f"gate:{k}" for k in blocked]
        if round_no == budget:
            _save_sprint(pid, sid, rounds=rounds)
            if config.SPRINT_ON_FAIL == "carry_over":
                _mutate(pid, lambda p, failed=what: carry_over(p, sid, "out of QA rounds", failed))
                return True
            pl._phase(pid, "needs_attention",
                      f"Sprint {sid} fails QA after {rounds} round(s): {', '.join(what)}. Add guidance or fix the "
                      f"stories, then continue (another {budget} rounds), or skip the sprint.")
            store.git_commit(pid, f"sprint {sid}: fails QA, waiting for you")
            return False
        p = store.update(pid, iteration=p["iteration"] + 1)
        _save_sprint(pid, sid, rounds=rounds)
        pl._fix_iteration(pid, stop_ev, p["iteration"], failing, blocked, gates, stalled,
                          on_item=_fix_hook(pid, sid))
    return False
