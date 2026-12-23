"""How a story becomes work. Where stubs can be read (Python, a cloned project too) the designer writes the story's
functions with empty bodies, the Verifier a locked test per stub, and every stub is filled along the ladder
(app/loop/stubfill.py): a ticket is one unfilled stub.

Where no stub can stand for the work, code makes the ticket, never a planner (planned): the skeleton of the project
(F0), a requirement only a judge can check, and in a language whose stubs cannot be read one ticket per requirement.

Everything around it is the story loop's (app/loop/features.py): the acceptance tests of the requirements, the gates of
the story, the attack, delivery. What those find goes to workers as bugs.
"""
import ast
import re
from collections.abc import Callable
from pathlib import Path

from ..agents.briefs import existing_code, existing_note, req_brief
from ..agents.designer import WIRING, Designer
from ..agents.verifier import ContractVerifier
from ..core import store
from ..project import filed, stub_plan, system_files, tickets
from ..project.feature_plan import ARCH_ID
from ..workspace import clones, layers, stubs, testfiles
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
# What the write of a skeleton is refused with. An 8B wrote the whole calculator into the skeleton, with tests of it,
# and spent 14 minutes on its indentation: nothing was left to design, and nothing it wrote had a locked test.
NO_LOGIC = ("{rel}: {what} of {n} lines. This ticket builds the skeleton, and a skeleton computes nothing: a function "
            "is its typed signature, its docstring and the body `raise NotImplementedError(\"not implemented yet\")`, "
            "and what runs when the file is started is one call of a function. Each story writes its bodies later, "
            "against locked tests. Write {rel} again without the logic, and keep one test that imports the module "
            "and calls nothing.")
NO_CALLS = ("{rel}: {test} calls {call}. This ticket builds the skeleton: nothing can be called yet, the functions are "
            "empty. Its one test imports the project's modules and asserts that they are there (`import <module>`, "
            "`assert hasattr(<module>, \"<name>\")`), and calls nothing. The tests of what the functions do are "
            "written later, by the Verifier, for each story. Write {rel} again with that one test.")
# what a test may call and still call nothing of the project
_ASKS = frozenset({"hasattr", "callable", "isinstance", "getattr", "import_module", "__import__"})
_PYTEST = re.compile(r"\bpytest\b|\bpython3? -m unittest\b")


def python(plan: dict) -> bool:
    """Whether the plan's code is Python: its stack says so, or its tests run with pytest. (The recipe manager's
    stack is the name of its layout, `fastapi-service`.)"""
    test = plan.get("test")
    command = str(test.get("command", "")) if isinstance(test, dict) else str(test or "")
    return "python" in str(plan.get("stack", "")).lower() or bool(_PYTEST.search(command))


def on(p: dict) -> bool:
    """Whether the project's stories are built from stubs: its code is Python."""
    return python(p.get("plan") or {})


def automated(p: dict, feature: dict) -> list[str]:
    """The feature's requirements that a test checks: the ones its stubs are designed for."""
    mine = feature.get("requirements") or []
    return [r["id"] for r in p["requirements"] if r["id"] in mine and r["verification"] == "automated"]


def applies(p: dict, feature: dict) -> bool:
    """A story with a requirement checked by a test is designed as stubs."""
    return on(p) and bool(automated(p, feature))


class Withdrawn(Exception):
    """The user no longer agrees the story that is being built."""


def go_on(pid: str, stop_ev, sid: str) -> None:
    """Asked before each step of a story: it ends when the user stopped it, and when one of its requirements is a draft
    again, since nothing is built from a draft."""
    runner.check(stop_ev)
    folder = next((f.get(filed.FOLDER) for f in store.load(pid)["plan"]["features"] if f["id"] == sid), None)
    if folder and not filed.agreed(store.main_workspace(pid), folder):
        raise Withdrawn(f"Story {sid} stopped: a requirement in {folder} is a draft again, and nothing is built from a "
                        f"draft. Agree the story again to go on, or continue without it.")


def names(p: dict, feature: dict) -> set[str]:
    """Every name the entry points know the requirements of a story by."""
    mine = [r for r in p["requirements"] if r["id"] in feature["requirements"]]
    return {n for r in mine for n in (r["id"], r.get(filed.FILE)) if n}


def take_up(pid: str, sid: str = "") -> None:
    """The stub plan is that of the story about to be worked on, in its workspace: what the designs of other unfinished
    stories did is set aside, and what was set aside of this one comes back. sid "": no story, the development branch
    alone."""
    here = stubs.read(store.workspace(pid))
    dev = stubs.read(store.main_workspace(pid))

    def change(p: dict) -> list[str]:
        plan = p.get("stub_plan")
        if not plan:
            return []
        for f in p["plan"]["features"]:
            if f["id"] != sid and f.get("designed") and f["status"] != "done" and f["id"] not in plan.get("aside", {}):
                stub_plan.set_aside(plan, f["id"], names(p, f), dev)
        return stub_plan.take_up(plan, sid, here)
    if reopened := store.mutate(pid, change):
        store.emit(pid, "feature", f"Story {sid} is taken up again · unfilled again: {', '.join(reopened)}",
                   feature=sid)


SKELETON_TITLE = "Project skeleton"
SKELETON_TICKET = ("Set the project up so that its stories can be designed into it: the package and its modules as the "
                   "plan's layout says, the plan's setup command and test command working, one test that imports the "
                   "package and passes, and the plan's run command if it has one. Done when the plan's test command "
                   "exits 0 in a fresh checkout.")


GROUNDWORK_TITLE = "The project works as it is"
GROUNDWORK_TICKET = ("Check that the setup, the test command and the run command of this existing project work in a "
                     "fresh checkout, and correct what keeps them from it (a missing package, a wrong command). Add "
                     "nothing else: no feature, no restructuring.")


def no_logic(rel: str, text: str) -> str:
    """Why a skeleton may not save `rel` with this text, '' when it may: a function, or the block that runs the file,
    does more than pass on (the designer's limit for wiring: short, and a call of a function of the project), or a
    test calls something. (An 8B's skeleton held `print(a + b)`: one line, and the whole story.)"""
    if not rel.endswith(".py"):
        return ""
    if testfiles.is_test_file(rel):
        return _calls(rel, text)
    for symbol, n in stubs.bodies(text, rel).items():
        if n > WIRING or (symbol != "__main__" and not stubs.passes_on(text, symbol)):  # the designer's wiring
            what = "the block that runs the file has a body" if symbol == "__main__" else f"{symbol} has a body"
            return NO_LOGIC.format(rel=rel, what=what, n=n) + _as_a_stub(text, symbol)
    return ""


AS_A_STUB = ("\nIn the skeleton {symbol} is exactly this, with the rest of the file as you sent it:\n{source}")


def _as_a_stub(text: str, symbol: str) -> str:
    """The function as the skeleton holds it, made from what the run sent: its signature and docstring, and no body.
    '' for the block that runs the file. (An 8B was refused six times in a row: it took one line out of the body
    each time.)"""
    if symbol == "__main__":
        return ""
    empty = stubs.splice(text, symbol, 'raise NotImplementedError("not implemented yet")')
    return AS_A_STUB.format(symbol=symbol, source=stubs.source(empty, symbol))


def _calls(rel: str, text: str) -> str:
    """Why a skeleton may not save the test file `rel`: a test of it calls something. '' when none does, and for a
    file that does not parse (the write says so itself)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return ""
    for test in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)):
        for call in (n for n in ast.walk(test) if isinstance(n, ast.Call)):
            name = call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")
            if name not in _ASKS:
                return NO_CALLS.format(rel=rel, test=test.name, call=f"`{ast.unparse(call)[:60]}`")
    return ""


def write_gate(p: dict, tid: str) -> Callable[[str, str], str] | None:
    """What the worker of ticket `tid` may not write besides: the skeleton of a new project built from stubs holds
    no logic. For every ticket of the skeleton's story (an 8B's skeleton failed the run gate on its setup, and the
    ticket for that wrote the whole calculator, so the story after it had no stub). None for every other ticket."""
    t = tickets.get(p, tid) if tid else None
    skeleton = t is not None and t.get("feature") == ARCH_ID and on(p) and not existing_code(p)
    if not skeleton:
        return None
    layout = ((p.get("plan") or {}).get("structure") or {}).get("layout") or []
    return lambda rel, text: elsewhere(layout, rel) or no_logic(rel, text)


ELSEWHERE = ("{rel}: the plan's layout has this file as {planned}, and the commands of the plan run it there. Write it "
             "there: write_file(path=\"{planned}\", ...) with the same content.")


def elsewhere(layout: list[str], rel: str) -> str:
    """Why the skeleton may not save `rel`, '' when it may: the plan's layout names a file of this name once, in
    another folder. (An 8B wrote src/calc.py where the plan had calc.py; its test imported calc, and it ran that
    test 43 times.)"""
    files = [str(x).strip().removeprefix("./") for x in layout if not str(x).strip().endswith("/")]
    name = rel.rsplit("/", 1)[-1]
    same = [x for x in files if x.rsplit("/", 1)[-1] == name]
    if rel in files or len(same) != 1 or name in ("__init__.py", "conftest.py"):
        return ""
    return ELSEWHERE.format(rel=rel, planned=same[0])


def planned(pid: str, feature: dict, label: str) -> list[str]:
    """The tickets of a story no stub stands for, made by code once: the skeleton (or, for code that existed, the
    check that it works), a requirement only a judge can check, and every requirement where stubs cannot be read.
    Returns the ids of the new ones."""
    sid = feature["id"]

    def add(p: dict) -> list[str]:
        have = {t["key"] for t in tickets.for_feature(p, sid)}
        new = []
        if sid == ARCH_ID and "skeleton" not in have:
            title, text = (GROUNDWORK_TITLE, GROUNDWORK_TICKET) if existing_code(p) else (SKELETON_TITLE,
                                                                                         SKELETON_TICKET)
            new.append(tickets.add(p, sid, title, "task", text, by=tickets.CODE, key="skeleton"))
        for r in p["requirements"]:
            key = f"build:{r['id']}"
            if (r["id"] in (feature.get("requirements") or []) and key not in have
                    and not (on(p) and r["verification"] == "automated")):
                new.append(tickets.add(p, sid, f"{r['id']}: {r['title']}", "story", req_brief(r),
                                       requirements=[r["id"]], by=tickets.CODE, key=key))
        return [t["id"] for t in new]
    made = store.mutate(pid, add)
    if made:
        store.emit(pid, "feature", f"{label}: {len(made)} ticket(s) where no stub stands for the work "
                   f"({', '.join(made)})", feature=sid)
    return made


def _system(p: dict) -> str:
    return str(p.get("id") or "system")


def design(pid: str, stop_ev, feature: dict, label: str) -> None:
    """The designer's run for the story, once, and the locked tests of its stubs. A design with gaps is sent back to
    the designer once; what is still missing then shows in the story's gates."""
    sid = feature["id"]
    if not feature.get("designed"):
        _design(pid, stop_ev, feature, label)
    _write_tests(pid, stop_ev, sid, label)


def _left_out(pid: str, sid: str) -> list[str]:
    plan = store.load(pid).get("stub_plan") or stub_plan.new()
    return stub_plan.left_out(stubs.read(store.workspace(pid)), plan["links"], sid)


def _layers(pid: str) -> list[str]:
    """What the stubs of each agreed system do against the layers of its file."""
    ws, plan = store.workspace(pid), store.load(pid)["stub_plan"]
    return [found for system in system_files.agreed(ws)
            for found in layers.problems([s["file"] for s in plan["stubs"].values() if s["system"] == system["name"]],
                                         ws, system["layers"])]


def _runs(p: dict, ws: Path, feature: dict) -> tuple[list[str], list[str]]:
    """The systems the designer runs for, once each: those the user agreed, else the project as its plan describes it.
    And the requirements of the story that need an entry point (`<story>/<name>`): those a test checks."""
    mine = set(automated(p, feature))
    return ([s["name"] for s in system_files.agreed(ws)] or [_system(p)],
            [r[filed.FILE] for r in p["requirements"] if r["id"] in mine])


GAPS = "\n\nYOUR DESIGN HAS GAPS. Close them, then finish:\n"


def _design(pid: str, stop_ev, feature: dict, label: str) -> None:
    sid, first = feature["id"], store.load(pid)
    gaps: list[str] = []
    extra = existing_note(first) + stubfill.EXISTS
    if existing_code(first):
        stubfill.set_apart(pid)
    reopened: list[str] = []
    for _ in range(2):
        p = store.load(pid)
        systems, reqs = _runs(p, store.workspace(pid), feature)
        for i, system in enumerate(systems):
            runner.phase(pid, "planning", f"{label} · design")
            runner.step(pid, "feature_planning", f"Designer: the stubs of {sid}"
                        + (f" in {system}" if len(systems) > 1 else ""))
            linked = {r for rs in store.load(pid).get("stub_plan", {}).get("links", {}).values() for r in rs}
            last = i == len(systems) - 1  # what no system served so far is the last one's to serve
            designer = Designer(pid, system, feature[filed.FOLDER], extra, plan=stubfill.plan_as_system(p),
                                needs=[r for r in reqs if r not in linked] if last else (),
                                feature=sid if last else "", should_stop=stop_ev.is_set, meter=runner.meter(p))
            made = designer.design()
            runner.check(stop_ev)
            stubfill.emptied(pid, {*designer.made, *designer.bodies()})  # taken out at its finish, or never finished
            reopened += stubfill.take_design(pid, system, sid, made["links"], TYPECHECK)
        gaps = [*stub_plan.gaps(store.load(pid)["stub_plan"], reqs),
                *(stub_plan.say_left_out(n, sid) for n in _left_out(pid, sid)), *_layers(pid)]
        if not gaps:
            break
        extra = existing_note(first) + stubfill.EXISTS + GAPS + "\n".join(f"- {g}" for g in gaps)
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
    """A locked test for every stub that has none: its ticket does not start without one. A test counts only when
    it fails on the empty stub (stubfill.red_first, counts)."""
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
        check = ContractVerifier(pid, name, stubfill.subject(pid, ws, name, source), signatures,
                                 unbuilt=stubfill.asked(ws, name),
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
            go_on(pid, stop_ev, sid)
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
    _write_tests(pid, stop_ev, sid, label)
    if stub_plan.ready(store.load(pid).get("stub_plan") or stub_plan.new()):
        fill(pid, stop_ev, sid, label)
