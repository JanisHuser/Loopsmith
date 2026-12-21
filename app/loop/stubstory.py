"""A story built from stubs instead of tickets (setting STUB_LOOP), inside its feature's lane: the designer writes
the story's functions with empty bodies, the Verifier writes a locked test per stub, and every stub is filled along
the ladder (app/loop/stubfill.py). Everything around it stays the feature loop's (app/loop/features.py): the
acceptance tests of the requirements, the gates of the story, the attack, delivery. What those find after the stubs
are filled goes to workers as tickets, as before.

Only for Python projects Loopsmith starts itself, and only for a story whose requirements are all checked by a test:
the architecture (F0) and a story with a requirement only a reviewer can judge are planned into tickets as before. The
requirements are still the project's (project.json): the designer gets them as text and links entry points to
their ids. Stubs are designed in the story's clone, so stories run one at a time (features.schedule).
"""
from ..agents.briefs import existing_code, req_brief
from ..agents.designer import Designer
from ..agents.verifier import ContractVerifier
from ..core import config, store
from ..project import stub_plan
from ..workspace import clones, stubs
from . import runner, stubfill

TYPECHECK = "mypy --ignore-missing-imports --no-error-summary --no-color-output {file} 2>&1"


def on(p: dict) -> bool:
    """Whether this project's stories are built from stubs."""
    plan = p.get("plan") or {}
    return bool(config.STUB_LOOP) and not existing_code(p) and "python" in str(plan.get("stack", "")).lower()


def applies(p: dict, feature: dict) -> bool:
    """A story whose requirements are all checked by a test. One with a requirement that only a reviewer can judge
    (a README, a look) is planned into tickets as before: no stub would stand for that work."""
    reqs = [r for r in p["requirements"] if r["id"] in (feature.get("requirements") or [])]
    return on(p) and bool(reqs) and all(r["verification"] == "automated" for r in reqs)


def _system(p: dict) -> str:
    return str(p.get("id") or "system")


def brief(p: dict, feature: dict) -> str:
    """What the designer designs from, while requirements are not files: the plan as the system, the story's
    requirements in full."""
    plan = p["plan"]
    reqs = [r for r in p["requirements"] if r["id"] in feature["requirements"]]
    layout = ", ".join((plan.get("structure") or {}).get("layout") or []) or "-"
    return (f"THE SYSTEM:\nStack: {plan.get('stack', '')}\nLayout: {layout}\n"
            f"CONTRACT:\n{plan.get('contract', '')}\n\n"
            f"THE STORY ({feature['id']}): {feature.get('goal', '')}\n\nITS REQUIREMENTS (link entry points to these "
            f"ids):\n" + "\n\n".join(req_brief(r) for r in reqs)
            + "\n\nThe skeleton of the system exists. A function this story needs that only says 'not implemented "
              "yet' is yours: make it a stub (typed, a docstring, `raise NotImplementedError`). Leave the "
              "placeholders of other features as they are.")


def design(pid: str, stop_ev, feature: dict, label: str) -> None:
    """The designer's run for the story, once, and the locked tests of its stubs. A design with gaps is sent back to
    the designer once; what is still missing then shows in the story's gates."""
    sid = feature["id"]
    if not feature.get("designed"):
        _design(pid, stop_ev, feature, label)
    _write_tests(pid, stop_ev, sid, label)


def _design(pid: str, stop_ev, feature: dict, label: str) -> None:
    sid, extra = feature["id"], ""
    for _ in range(2):
        p = store.load(pid)
        runner.phase(pid, "planning", f"{label} · design")
        runner.step(pid, "feature_planning", f"Designer: the stubs of {sid}")
        made = Designer(pid, _system(p), sid, extra, brief=brief(p, feature), known=set(feature["requirements"]),
                        should_stop=stop_ev.is_set, meter=runner.meter(p)).design()
        runner.check(stop_ev)
        reopened = stubfill.take_design(pid, _system(p), sid, made["links"], TYPECHECK)
        gaps = stub_plan.gaps(store.load(pid)["stub_plan"], feature["requirements"])
        if not gaps:
            break
        extra = "\n\nYOUR DESIGN HAS GAPS. Close them, then finish:\n" + "\n".join(f"- {g}" for g in gaps)
    plan = store.load(pid)["stub_plan"]
    mine = [n for n, s in plan["stubs"].items() if s["story"] == sid]
    store.git_commit(pid, f"{sid}: design, {len(mine)} stub(s)")
    store.emit(pid, "feature", f"{label}: designed as {len(mine)} stub(s)"
               + (f" · unfilled again: {', '.join(reopened)}" if reopened else "")
               + (f" · gaps left: {'; '.join(gaps)}" if gaps else ""), feature=sid)

    def done(p: dict) -> None:
        for f in p["plan"]["features"]:
            if f["id"] == sid:
                f["designed"] = True
    store.mutate(pid, done)


def _write_tests(pid: str, stop_ev, sid: str, label: str) -> None:
    """A locked test for every stub that has none: its ticket does not start without one."""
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
        check = ContractVerifier(pid, name, source, signatures, should_stop=stop_ev.is_set,
                                 meter=runner.meter(store.load(pid))).write_check()
        runner.check(stop_ev)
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
