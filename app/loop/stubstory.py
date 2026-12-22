"""How a Python project Loopsmith starts itself is built: from stubs, not from a Scrum Master's plan. Inside a
story's lane the designer writes the story's functions with empty bodies, the Verifier writes a locked test per stub,
and every stub is filled along the ladder (app/loop/stubfill.py): a ticket is one unfilled stub. Everything around it
stays the feature loop's (app/loop/features.py): the acceptance tests of the requirements, the gates of the story,
the attack, delivery. What those find after the stubs are filled goes to workers as tickets.

Where no stub can stand for the work, code makes the ticket, never a planner (planned): the architecture (F0) is one
ticket for the project's skeleton, and a requirement only a reviewer can judge (a README, a look) is one ticket.

Not for a project with code that existed before (cloned, forked: it has no contracts) and not for another language
(stubs are read from Python only): those keep the ticket loop with its Scrum Master. The requirements are still the
project's (project.json): the designer gets them as text and links entry points to their ids. Stubs are designed in
the story's clone, so such a story runs alone (turn, for features.schedule).
"""
import re
from pathlib import Path

from ..agents.briefs import existing_code, req_brief
from ..agents.designer import Designer
from ..agents.verifier import ContractVerifier
from ..core import store
from ..project import filed, stub_plan, system_files, tickets
from ..project.feature_plan import ARCH_ID
from ..workspace import clones, stubs
from . import runner, stubfill

# var-annotated is off: a local the typecheck cannot infer (`seen = defaultdict(float)`) breaks no contract, and
# cost the 8B its first call on a body whose tests passed.
TYPECHECK = ("mypy --ignore-missing-imports --no-error-summary --no-color-output --disable-error-code var-annotated "
             "{file} 2>&1")


# What a ticket of the architecture of such a project is told besides (features.py): the stub loop's first run
# with real models got an architecture that implemented every function, so two stories had nothing left to design.
SKELETON = ("\n\nTHE STORIES OF THIS PROJECT ARE BUILT FROM STUBS, after the architecture: a designer writes each "
            "story's functions with their types and docstrings, and each body is written and tested on its own. So "
            "the skeleton holds the package, its modules, the test setup and one test that imports the package, and "
            "nothing of a story: no function body with logic, and no test that calls a function of a later feature. "
            "A function the contract names is at most its signature and `raise NotImplementedError(\"not "
            "implemented yet (F<n>)\")`.")
PLANNED = "planned by the Scrum Master before: the story is built from stubs instead"
_PYTEST = re.compile(r"\bpytest\b|\bpython3? -m unittest\b")


def python(plan: dict) -> bool:
    """Whether the plan's code is Python: its stack says so, or its tests run with pytest. (The recipe manager's
    stack is the name of its layout, `fastapi-service`.)"""
    test = plan.get("test")
    command = str(test.get("command", "")) if isinstance(test, dict) else str(test or "")
    return "python" in str(plan.get("stack", "")).lower() or bool(_PYTEST.search(command))


def on(p: dict) -> bool:
    """Whether this project is built from stubs: Python, and started by Loopsmith."""
    return not existing_code(p) and python(p.get("plan") or {})


def automated(p: dict, feature: dict) -> list[str]:
    """The feature's requirements that a test checks: the ones its stubs are designed for."""
    mine = feature.get("requirements") or []
    return [r["id"] for r in p["requirements"] if r["id"] in mine and r["verification"] == "automated"]


def applies(p: dict, feature: dict) -> bool:
    """A story with a requirement checked by a test is designed as stubs. One that has only requirements a reviewer
    can judge, and the architecture, get their tickets from code (planned)."""
    return on(p) and bool(automated(p, feature))


SKELETON_TITLE = "Project skeleton"
SKELETON_TICKET = ("Set the project up so that its stories can be designed into it: the package and its modules as the "
                   "plan's layout says, the plan's setup command and test command working, one test that imports the "
                   "package and passes, and the plan's run command if it has one. Done when the plan's test command "
                   "exits 0 in a fresh checkout.")


def planned(pid: str, feature: dict, label: str) -> list[str]:
    """The tickets of a feature no stub stands for, made by code once: the skeleton for the architecture, one ticket
    per requirement only a reviewer can judge. Returns the ids of the new ones."""
    sid = feature["id"]

    def add(p: dict) -> list[str]:
        have = {t["key"] for t in tickets.for_feature(p, sid)}
        new = []
        if sid == ARCH_ID and not tickets.for_feature(p, sid):
            new.append(tickets.add(p, sid, SKELETON_TITLE, "task", SKELETON_TICKET, by=tickets.CODE, key="skeleton"))
        for r in p["requirements"]:
            key = f"review:{r['id']}"
            if r["id"] in (feature.get("requirements") or []) and r["verification"] != "automated" \
                    and key not in have:
                new.append(tickets.add(p, sid, f"{r['id']}: {r['title']}", "story", req_brief(r),
                                       requirements=[r["id"]], by=tickets.CODE, key=key))
        return [t["id"] for t in new]
    made = store.mutate(pid, add)
    if made:
        store.emit(pid, "feature", f"{label}: {len(made)} ticket(s) where no stub stands for the work "
                   f"({', '.join(made)})", feature=sid)
    return made


def turn(p: dict, todo: list[dict], running: set[str]) -> list[dict]:
    """Which of the features that may start do. A story built from stubs runs alone (its stubs are designed in its
    clone, and every later design reads them) and goes first; stories built from tickets run side by side, as in a
    project without stubs."""
    by_id = {f["id"]: f for f in p["plan"]["features"]}
    if any(applies(p, by_id[sid]) for sid in running if sid in by_id):
        return []
    if first := [f for f in todo if applies(p, f)]:
        return [] if running else first[:1]
    return todo


def _system(p: dict) -> str:
    return str(p.get("id") or "system")


def design(pid: str, stop_ev, feature: dict, label: str) -> None:
    """The designer's run for the story, once, and the locked tests of its stubs. A design with gaps is sent back to
    the designer once; what is still missing then shows in the story's gates. Tickets a Scrum Master planned for the
    story before (a project that began with the ticket loop) and nobody started are cancelled: the design is the
    plan."""
    sid = feature["id"]
    gone: list[str] = []
    first = not feature.get("designed")  # later rounds: only what a story designed before this rule still carries
    store.mutate(pid, lambda p: gone.extend((tickets.supersede if first else tickets.hollow)(p, sid, PLANNED)))
    if gone:
        store.emit(pid, "feature", f"{label}: built from stubs, so the {len(gone)} ticket(s) planned for it and "
                   f"not started are cancelled ({', '.join(gone)})", feature=sid)
    if first:
        _design(pid, stop_ev, feature, label)
    elif feature.get("designs", 1) < DESIGNS and (left := _left_out(pid, sid)):
        _again(pid, stop_ev, feature, label, left)
    _write_tests(pid, stop_ev, sid, label)


DESIGNS = 2  # how often a story is designed: once, and once more when its design left a function of it out


def _left_out(pid: str, sid: str) -> list[str]:
    plan = store.load(pid).get("stub_plan") or stub_plan.new()
    return stub_plan.left_out(stubs.read(store.workspace(pid)), plan["links"], sid)


def _again(pid: str, stop_ev, feature: dict, label: str, left: list[str]) -> None:
    """A story whose design left functions of it out (designed before the designer's finish was held to that) is
    designed once more, and its unfilled stubs start their ladder again: no body could pass while what it calls had
    none."""
    sid = feature["id"]
    store.emit(pid, "warn", f"{label}: its design left {len(left)} function(s) of the story without a stub "
               f"({', '.join(left)}), so nothing that calls them can pass; it is designed again", feature=sid)
    _design(pid, stop_ev, feature, label, [stub_plan.say_left_out(n, sid) for n in left])
    again = store.mutate(pid, lambda p: stub_plan.start_over(p["stub_plan"], sid))
    if again:
        store.emit(pid, "feature", f"{label}: {len(again)} stub(s) start their ladder again ({', '.join(again)})",
                   feature=sid)


def _runs(p: dict, ws: Path, feature: dict) -> tuple[list[tuple[str, str, set[str] | None]], list[str]]:
    """The designer's runs for a story, each (system, brief, the ids an entry point may be linked to), and the
    requirements every one of which needs an entry point. A story that is a folder of requirement files is designed
    from its files, once per system the user agreed (the designer reads both, and links entry points to
    `<story>/<name>`). A project without them is designed from the plan and the story's requirements as text."""
    reqs = automated(p, feature)
    systems = system_files.agreed(ws)
    if feature.get(filed.FOLDER) and systems:
        files = [r[filed.FILE] for r in p["requirements"] if r["id"] in reqs and r.get(filed.FILE)]
        return [(s["name"], "", None) for s in systems], files
    brief = stubfill.design_brief(p, {**feature, "requirements": reqs}, systems)
    return [(_system(p), brief, set(reqs))], reqs


GAPS = "\n\nYOUR DESIGN HAS GAPS. Close them, then finish:\n"


def _design(pid: str, stop_ev, feature: dict, label: str, gaps: list[str] | None = None) -> None:
    """gaps: what the design that is there lacks, for a story designed again."""
    sid, gaps = feature["id"], gaps or []
    extra = stubfill.EXISTS + (GAPS + "\n".join(f"- {g}" for g in gaps) if gaps else "")
    reopened: list[str] = []
    for _ in range(2):
        p = store.load(pid)
        runs, reqs = _runs(p, store.workspace(pid), feature)
        story = feature.get(filed.FOLDER) or sid
        for i, (system, brief, known) in enumerate(runs):
            runner.phase(pid, "planning", f"{label} · design")
            runner.step(pid, "feature_planning", f"Designer: the stubs of {sid}"
                        + (f" in {system}" if len(runs) > 1 else ""))
            linked = {r for rs in store.load(pid).get("stub_plan", {}).get("links", {}).values() for r in rs}
            last = i == len(runs) - 1  # what no system served so far is the last one's to serve
            designer = Designer(pid, system, story, extra, brief=brief, known=known,
                                needs=[r for r in reqs if r not in linked] if last else (),
                                feature=sid if last else "", should_stop=stop_ev.is_set, meter=runner.meter(p))
            made = designer.design()
            runner.check(stop_ev)
            stubfill.emptied(pid, designer.bodies())  # refused at its finish, and still there
            reopened += stubfill.take_design(pid, system, sid, made["links"], TYPECHECK)
        gaps = [*stub_plan.gaps(store.load(pid)["stub_plan"], reqs),
                *(stub_plan.say_left_out(n, sid) for n in _left_out(pid, sid))]
        if not gaps:
            break
        extra = stubfill.EXISTS + GAPS + "\n".join(f"- {g}" for g in gaps)
    plan = store.load(pid)["stub_plan"]
    mine = [n for n, s in plan["stubs"].items() if s["story"] == sid]
    store.git_commit(pid, f"{sid}: design, {len(mine)} stub(s)")
    store.emit(pid, "feature", f"{label}: designed as {len(mine)} stub(s)"
               + (f" · unfilled again: {', '.join(reopened)}" if reopened else "")
               + (f" · gaps left: {'; '.join(gaps)}" if gaps else ""), feature=sid)

    def done(p: dict) -> None:
        for f in p["plan"]["features"]:
            if f["id"] == sid:
                f["designs"] = f.get("designs", 1) + 1 if f.get("designed") else 1
                f["designed"] = True
    store.mutate(pid, done)


def _write_tests(pid: str, stop_ev, sid: str, label: str) -> None:
    """A locked test for every stub that has none: its ticket does not start without one. A test counts only when
    it fails on the empty stub (stubfill.red_first, counts); what an earlier round took without that is repaired
    first (stubfill.unproven)."""
    stubfill.unproven(pid)
    todo = stub_plan.untested(store.load(pid).get("stub_plan") or stub_plan.new())
    if not todo:
        return
    ws = store.workspace(pid)
    runner.phase(pid, "testing", f"{label} · locked tests for {len(todo)} stub(s)")
    clones.sync_checks(pid)
    signatures = stubs.signatures(stubs.read(ws))
    for name in todo:
        runner.step(pid, "write_tests", f"QA: writing the test of {name}")
        file, symbol = name.split(":")
        source = stubs.source((ws / file).read_text(errors="replace"), symbol)
        check = ContractVerifier(pid, name, source, signatures, unbuilt=stubfill.red_first(ws, name),
                                 should_stop=stop_ev.is_set, meter=runner.meter(store.load(pid))).write_check()
        runner.check(stop_ev)
        check = stubfill.counts(pid, ws, name, check)
        if check and check.get("command"):
            stubfill.tested(pid, name, check["command"])
    store.git_commit(pid, f"{sid}: tests of the stubs")
    clones.publish_checks(pid, f"{sid}: tests of the stubs")


def fill(pid: str, stop_ev, sid: str, label: str) -> None:
    """Fill every stub that can be filled, a stub after the stubs it calls, until none is left that can go on by
    itself. What stays open (waiting for the user, without a test) is reported; the story's gates decide."""
    filled = 0
    while ready := stub_plan.ready(store.load(pid)["stub_plan"]):
        before = filled
        for name in ready:
            runner.check(stop_ev)
            runner.phase(pid, "building", f"{label} · {name}")
            runner.step(pid, "tickets", f"Filling {name}")
            if stubfill.fill(pid, name, stop_ev.is_set) == "filled":
                filled += 1
                store.git_commit(pid, f"{name}: filled")
        runner.check(stop_ev)
        if filled == before:
            break
    plan = store.load(pid)["stub_plan"]
    m = stub_plan.measures(plan, sid)
    left = [f"{len(x)} {what}: {', '.join(x)}" for x, what in ((stub_plan.waiting(plan), "wait for you"),
                                                             (stub_plan.untested(plan), "without a test")) if x]
    store.emit(pid, "feature", f"{label}: {m['filled']}/{m['stubs']} stubs filled, {m['first_call']} % at the first "
               f"call, {m['per_minute']} per minute, {m['disputes']} dispute(s)"
               + (f" · {'; '.join(left)}" if left else ""), feature=sid, measures=m)


def refill(pid: str, stop_ev, sid: str, label: str) -> None:
    """After the story's tickets: fill what they left unfilled again (a signature the designer changed for a worker)."""
    if stub_plan.ready(store.load(pid).get("stub_plan") or stub_plan.new()):
        fill(pid, stop_ev, sid, label)
