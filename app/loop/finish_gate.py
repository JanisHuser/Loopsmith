"""The finish gate: when a worker calls finish on its ticket (app/agents/builder.py), the deterministic part of the
ticket's QA (app/loop/ticket_qa.py) runs first, in the worker's own workspace:

  - the locked acceptance checks of the requirements QA will verify for the ticket (ticket_qa.scope_for: those it
    completes and those that passed before), restored to the authoritative copy first, after the setup command;
  - the gates the ticket owes (ticket_qa.owed_gates): the project's unit tests, and the app's run when the run gate
    is on (a fresh prod sandbox, as the run gate does it; a failing smoke does not block during features).

When the unit tests miss a package, the refusal says so: the worker adds it to the playbooks itself (skill
`environment`).

Anything failing refuses the finish, with the output, so the worker fixes it in the same run instead of QA finding it
a round later. Each check says whose it is: the ticket's own requirement, or one that passed before the ticket (a
regression: builder.REGRESSION), so a worker that keeps breaking another requirement's check is told it may be a
contradiction to dispute (Builder.check_finish). The worker's task lists these checks from the start (listing), and
run_checks runs them without a refused finish. A check the worker disputed is settled by then
(acceptance.settle_dispute). What passed replaces the worker's own claim in its report. A ticket waiting on the
user's answer is not checked: the worker stops there.

A spec'd leaf (app/agents/context.py) also owes its done_when tests: the unit tests it names, each run on its own; one
whose file is missing fails with the instruction to write it first.

In a project designed as stubs (app/loop/stubfill.py) the design is checked too: no stub gone, no signature changed,
and every filled stub in a file the ticket changed still passes its own tests.

Backup copies the ticket added (recipe.py.backup, plan.json.bak, ...) refuse it too: workers kept them "to be safe"
and they were committed with the product.
"""
import ast
import re
import shlex
from pathlib import Path

from ..agents import builder
from ..agents import context as leaf
from ..core import guidance, store
from ..domain import checks as criteria_checks
from ..domain import leaves
from ..project import feature_plan, tickets
from ..workspace import clones, deps, phases, routes, sandbox, structure, ticketwork
from ..workspace.shell import IGNORE_DIRS, run_shell
from . import acceptance, stubfill, ticket_qa, verify

OUTPUT_TAIL = 1500
CHANGED_SHOWN = 30
PLACEHOLDER = re.compile(r"not implemented yet \((F\d+)\)")  # what the architecture leaves for a later feature
BACKUP = re.compile(r"(\.(bak|backup|orig|old|fixed|rej|swp|tmp)|~)$", re.IGNORECASE)


def check(pid: str, tid: str, asked: set[str] | None = None) -> dict:
    """{passed, text}: text lists every check and gate that ran, with the output of the failing ones. asked: the
    requirements whose criteria this run's worker was already asked for (a leaf's own criteria, while other tickets
    of the requirement are open, refuse one finish of a run: _own_criteria); None: they are said, not held (after
    the merge)."""
    p = store.load(pid)
    t = tickets.get(p, tid)
    if t is None or t.get("waiting_on"):
        return {"passed": True, "text": ""}
    ws = store.workspace(pid)
    clones.sync_checks(pid)
    acceptance.run_setup(pid)
    lines: list[str] = []
    failed = False
    reqs = {r["id"]: r for r in p["requirements"]}
    later = ticket_qa.later_for(p, t)
    scope, mine, repaired = checks(p, t), ticket_qa.own_criteria(p, t), repairs(p, t)
    for rid in (r["id"] for r in p["requirements"] if r["id"] in scope or r["id"] in mine or r["id"] in repaired):
        own, cmd = scope.get(rid) or (False, reqs[rid]["check"]["command"])
        c = verify.run_check(ws, reqs[rid], later, p.get("plan"))
        if fix := _repair_line(rid, cmd, c, repaired.get(rid), rid not in scope and rid not in mine):
            lines.append(fix[0])
            failed = failed or fix[1]
            continue
        parts = None if c.get("void") or c["passed"] else ticket_qa.split(t, c)
        if rid not in scope and parts is None:
            continue  # not complete with this ticket, and no word on its criteria: nothing to hold it to
        if parts is not None and (own or rid not in scope):  # a specified leaf: its own criteria, no others
            said, held = _own_criteria(p, t, reqs[rid], c, parts, own, asked)
            lines += said
            failed = failed or held
            continue
        if c.get("void"):  # not the worker's to fix, and nothing its code could pass
            lines.append(f"{rid} check: NOT RUN (`{cmd}`): it says nothing about the code as it is, so it is not "
                         f"held against this ticket. The Verifier writes it again; your done_when tests and the "
                         f"gates below decide.")
            continue
        whose = "" if c["passed"] else f" {OWN if own else builder.REGRESSION}"
        note = f" [{c['summary']}]" if c["summary"] else ""
        verdict = "PASS" if c["passed"] else f"FAIL (exit {c['exit']})"
        lines.append(f"{rid} check: {verdict} (`{cmd}`){note}{whose}"
                     + ("" if c["passed"] else f"\n{failing_output(c)}"))
        failed = failed or not c["passed"]
    for test in owed_tests(t):
        ok, line = done_when(ws, test, _plan_test(p))
        lines.append(line)
        failed = failed or not ok
    owed = ticket_qa.owed_gates(t)
    plan = p.get("plan") or {}
    if "tests" in owed:
        failed = _unit_tests(pid, t, ws, plan, lines) or failed
    g = guidance.effective(p)
    if "run" in owed and g["RUN_IN_VERIFY"]:
        run = run_gate(ws, p)
        shown = phases.summary("run", run)
        lines.append(shown + builder.setup_hint(run))
        failed = failed or run.get("passed") is False
        broke = run.get("passed") is False and builder.playbooks_failed(shown)
        why = builder.playbooks_hint(pid, t["id"]) if broke else ""
        if why:  # first: at the end of the playbooks' output it went unread (TKT-11's builder model)
            lines.insert(0, f"FIRST: {why.strip()}\n")
    if spare := leftovers(ws, t["id"]):
        failed = True
        lines.append(spare)
    if stubfill.designed(p) and (broken := stubfill.kept(pid, changed_files(ws, t["id"]))):
        failed = True
        lines.append("design: FAIL. Your ticket changed stubs of the design:\n" + "\n".join(f"- {b}" for b in broken))
    if failed:  # the cause, before the outputs it explains
        whole = "\n".join(lines)
        lines[:0] = [f"FIRST: {why}\n" for why in (unreached(ws, t, whole), later_work(p, t, whole)) if why]
    store.emit(pid, "check", f"{tid} finish gate: {'FAIL' if failed else 'PASS'}", passed=not failed)
    return {"passed": not failed, "text": "\n".join(x for x in lines if x) or "nothing to check for this ticket"}


OWN = "(this ticket's requirement: yours to make pass)"
REPAIR_FAILS = ("{rid} check: FAIL for {still} (`{cmd}`). The lane halted on exactly this, and this ticket is the "
                "repair: it is done when these pass, whatever the diagnosis in its description names as the cause. "
                "Go by what the check and the app say below.\n{output}")


def repairs(p: dict, t: dict) -> dict[str, list[str]]:
    """What a lane halt's repair ticket is held to (lanehalt._repair_ticket: its `repairs`, the tests the lane's
    tickets failed on together): {requirement: the criteria of its check those tests are for}; [] for tests that
    name no criterion (the whole check then). The recipe manager's vendor lane halted on six tests of REQ-4's check
    ("no such table: vendors"); its repair ticket changed a column's default, passed its finish gate, which held it
    to no check, and the lane's tickets went on to fail on the same six tests."""
    out: dict[str, list[str]] = {}
    for key in t.get("repairs") or []:
        files = set(ACCEPTANCE_FILE.findall(key))
        for r in p["requirements"] if files else []:
            if files & set(ACCEPTANCE_FILE.findall((r.get("check") or {}).get("command") or "")):
                ids = sorted(criteria_checks.named(key), key=ticket_qa.criterion_order)
                out[r["id"]] = sorted({*out.get(r["id"], []), *ids}, key=ticket_qa.criterion_order)
    return out


def _repair_line(rid: str, cmd: str, c: dict, cids: list[str] | None, only: bool) -> tuple[str, bool] | None:
    """(the gate's line, whether the finish is refused) for a failing check a repair is for (cids: repairs()' entry,
    None when the ticket repairs nothing of it). None too when what the repair is for passes and the ticket is held
    to the check for another reason as well (not `only`): that rule then speaks."""
    if cids is None or c.get("void") or c["passed"]:
        return None
    if still := _still_failing(c, cids):
        return REPAIR_FAILS.format(rid=rid, cmd=cmd, still=", ".join(still), output=failing_output(c)), True
    return (f"{rid} check: PASS for what this repair is for (`{cmd}`)", False) if only else None


def _unit_tests(pid: str, t: dict, ws: Path, plan: dict, lines: list[str]) -> bool:
    """The test gate of a ticket that owes it: its lines are added, and whether it fails."""
    tests = phases.run_tests(ws, plan, timeout=900)
    lines.append(phases.summary("tests", tests))
    if missing := builder.missing_hint(tests.get("output", ""), ws):  # first: below the output it went unread
        lines.insert(0, f"FIRST: {missing.strip()}\n")  # (TKT-18: two refusals, never added httpx)
    if tests["passed"] is not False:
        return False
    lines.append(broken_by(pid, t))
    return True


def _still_failing(c: dict, cids: list[str]) -> list[str]:
    """Of the criteria a repair is for, those a failing check still fails for: all of them, as "the check", when it
    does not say which criteria fail or the halt's tests named none."""
    v = c.get("criteria") or {}
    said = v.get("criteria") or {}
    if not cids or v.get("by") != "criteria":
        return ["the check"]
    return [cid for cid in cids if said.get(cid) is False]
LEAF_OWN = "(this leaf's own test: yours to write and make pass)"
DONE_WHEN_TIMEOUT = 300
_JS_SPECIAL = re.compile(r"[.*+?^${}()|[\]\\/]")  # special in a JavaScript regex (--test-name-pattern)
_NO_TESTS = re.compile(r"^\S*\s*tests 0\s*$", re.MULTILINE)  # node --test whose name pattern matched nothing


def _own_criteria(p: dict, t: dict, req: dict, c: dict, parts: tuple[list[str], list[str]], completes: bool,
                  asked: set[str] | None) -> tuple[list[str], bool]:
    """(the gate's lines, whether the finish is refused) for a requirement's check that fails, for a specified leaf:
    its own criteria are held, the others are not its to make pass (ticket_qa.split). While other tickets of the
    requirement are open its own are held once per run: a test from outside can need what another ticket builds."""
    rid, cmd, (mine, theirs) = req["id"], req["check"]["command"], parts
    lines, held = [], False
    if mine and (completes or (asked is not None and rid not in asked)):
        held = True
        once = "" if completes else ticket_qa.ASKED_ONCE.format(rid=rid, open=ticket_qa.still_open(p, t, rid))
        lines.append(f"{rid} check: FAIL for {', '.join(mine)} {ticket_qa.OWN_CRITERIA}\n"
                     + ticket_qa.own_failure(req, c, mine) + once)
        if asked is not None:
            asked.add(rid)
    elif mine:
        lines.append(ticket_qa.WAITING.format(rid=rid, mine=", ".join(mine), cmd=cmd,
                                              open=ticket_qa.still_open(p, t, rid)))
    else:
        lines.append(f"{rid} check: PASS for this ticket's criteria (`{cmd}`)")
    if theirs and completes:
        lines.append(ticket_qa.NOT_ITS_OWN.format(rid=rid, theirs=", ".join(theirs), cmd=cmd,
                                                  mine=", ".join(t.get("criteria") or []) or "it has none"))
    return lines, held


def _plan_test(p: dict) -> str:
    return str(((p.get("plan") or {}).get("test") or {}).get("command") or "")


def owed_tests(t: dict) -> list[str]:
    """The done_when tests a spec'd leaf owes; none for any other ticket."""
    return [x for x in t.get("done_when") or [] if x.strip()] if leaf.is_leaf(t) else []


_PYTEST = re.compile(r"^(?:[\w./=-]+\s+)*?(?:\S*python\S*\s+-m\s+)?\S*pytest\b")


def pytest_of(plan_test: str) -> str:
    """How the project runs pytest, taken from the plan's test command ("cd x && .venv/bin/python -m pytest -q" ->
    ".venv/bin/python -m pytest"); `python3 -m pytest` when it names none."""
    last = (plan_test or "").split("&&")[-1].strip()
    m = _PYTEST.match(last)
    return m.group(0) if m and "pytest" in plan_test else "python3 -m pytest"


def done_when_command(test: str, plan_test: str = "") -> str:
    """The command that runs one done_when test "path::name" on its own: pytest for a .py file (the plan's own way to
    run it, `plan_test`), node --test for the rest (.js, .mjs, .ts)."""
    path, _, name = (x.strip() for x in test.partition("::"))
    if path.endswith(".py"):
        prefix = (plan_test.split("&&")[0].strip() + " && ") if "&&" in plan_test and "cd " in plan_test else ""
        return f"{prefix}{pytest_of(plan_test)} -q -rA {shlex.quote(f'{path}::{name}' if name else path)}"
    escaped = _JS_SPECIAL.sub(lambda m: "\\" + m.group(0), name)
    pattern = f" --test-name-pattern={shlex.quote(escaped)}" if name else ""
    return f"node --test{pattern} {shlex.quote(path)}"


PYTEST_NOT_FOUND = 4  # pytest's exit code for a node id that matches nothing


def _in_class(file: Path, name: str) -> str:
    """"Class::name" when the Python file defines the test `name` as a method of exactly one class, else ""."""
    if file.suffix != ".py" or not name or "::" in name:
        return ""
    try:
        tree = ast.parse(file.read_text(errors="replace"))
    except (OSError, SyntaxError):
        return ""
    owners = [c.name for c in tree.body if isinstance(c, ast.ClassDef)
              and any(isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef) and f.name == name for f in c.body)]
    return f"{owners[0]}::{name}" if len(owners) == 1 else ""


def _test_named(ws: Path, name: str) -> str:
    """The one test file in `ws` that defines a test called `name`, "" when none or several do. For a done_when that
    names the code file instead of the test's (the plan's mistake, not the worker's to pay for)."""
    if not name:
        return ""
    quoted = re.escape(name)
    rx = re.compile(rf"^\s*(?:async\s+)?def\s+{quoted}\s*\(|\b(?:test|it)\(\s*['\"`]{quoted}['\"`]", re.M)
    hits = []
    for f in sorted(ws.rglob("*")):
        rel = f.relative_to(ws).as_posix()
        if any(part in IGNORE_DIRS or part.startswith(".") for part in rel.split("/")[:-1]):
            continue
        if (f.is_file() and leaves.is_test_file(rel) and f.suffix in (".py", ".js", ".mjs", ".ts")
                and rx.search(f.read_text(errors="replace"))):
            hits.append(rel)
    return hits[0] if len(hits) == 1 else ""


def done_when(ws: Path, test: str, plan_test: str = "") -> tuple[bool, str]:
    """One done_when test of a leaf, run in workspace `ws`: (passed, the line the gate shows)."""
    label = f"done_when {test.strip()}"
    if not leaves.is_test_file(test.partition("::")[0].strip()):
        found = _test_named(ws, test.partition("::")[2].strip())
        if not found:
            return False, (f"{label}: FAIL (missing) {LEAF_OWN}\n{test.partition('::')[0].strip()} is the code, not a "
                           f"test file: write a test with exactly the name `{test.partition('::')[2].strip()}` in a "
                           f"test file of its own under tests/ (one file only); the gate finds it by its name")
        test = f"{found}::{test.partition('::')[2].strip()}"
        label += f" (in {found})"
    path = test.partition("::")[0].strip()
    if not (ws / path).is_file():
        return False, f"{label}: FAIL (missing) {LEAF_OWN}\n{path} does not exist: write this test first, then the code"
    cmd = done_when_command(test, plan_test)
    code, out = run_shell(cmd, ws, DONE_WHEN_TIMEOUT)
    if code == PYTEST_NOT_FOUND and (inside := _in_class(ws / path, test.partition("::")[2].strip())):
        # written as a method of a test class: the same test (TKT-60 failed for good on exactly this)
        cmd = done_when_command(f"{path}::{inside}", plan_test)
        code, out = run_shell(cmd, ws, DONE_WHEN_TIMEOUT)
    if code == 0 and _NO_TESTS.search(out):
        return False, (f"{label}: FAIL (not found) (`{cmd}`) {LEAF_OWN}\nNo test of that name ran: write it in {path} "
                       "with exactly that name.")
    if code == 0:
        return True, f"{label}: PASS (`{cmd}`)"
    return False, f"{label}: FAIL (exit {code}) (`{cmd}`) {LEAF_OWN}\n{phases.digest(out, OUTPUT_TAIL)}"


STANDS = "=== WHERE YOUR TESTS STAND (run just now, before your first step) ==="
STANDS_GREEN = ("They pass on the code as it is: do not write it again. Call run_checks, change code only where one "
                "of its checks fails, then call finish.")
STANDS_RED = ("Start with the first one that fails. A missing test: write it with write_file, then the code it needs. "
              "A failing one: the lines that start with `E` give the error, the file and the line; your next call is "
              "the edit_file that corrects it, then run_tests with that test.")


def standing(pid: str, tid: str) -> str:
    """Where the leaf's own done_when tests stand right now, for the top of its worker's task; '' for a ticket
    that owes none. A run on the leaf model waited 17 minutes for its turn, then read the same three ranges of its
    files 19 times in 26 seconds and ended without having run a test: what a worker would have to find out with
    its first steps is there before the first one."""
    p = store.load(pid)
    t = tickets.get(p, tid)
    tests = owed_tests(t) if t is not None else []
    if not tests:
        return ""
    ws = store.workspace(pid)
    deps.install(ws)  # as the worker's run_tests does: the result it would get with its first call
    rows = [done_when(ws, test, _plan_test(p)) for test in tests]
    said = "\n".join(line.replace(f" {LEAF_OWN}", "") for _, line in rows)
    return f"{STANDS}\n{said}\n{STANDS_GREEN if all(ok for ok, _ in rows) else STANDS_RED}"


ACCEPTANCE_FILE = re.compile(r"\.loopsmith/acceptance/[\w./-]*\w")
def run_gate(ws: Path, p: dict) -> dict:
    """The run gate in `ws`: the plan's app started in a sandbox of its own, ready, smoke (which never blocks)."""
    g, plan = guidance.effective(p), p.get("plan") or {}
    with sandbox.fresh_prod(ws, "finish gate"):
        run = phases.run_app(ws, plan.get("run"), g["RUN_READY_TIMEOUT"], g["RUN_SMOKE_TIMEOUT"],
                             setup=plan.get("setup_command") or "")
    return verify.smoke_not_blocking(run)


def failing_output(c: dict) -> str:
    """A failing check's output for the worker: the tests shortened, what the app logged kept whole. Shortened as one
    text the app's lines went first: the vendor bug's worker read "expected 201, got 500" for seven criteria three
    times over, while the app had logged the reason each time."""
    out, app = str(c.get("output") or ""), str(c.get("app") or "")
    if not app or not out.endswith(app):
        return phases.digest(out, OUTPUT_TAIL)
    return f"{phases.digest(out[:-len(app)].rstrip(), OUTPUT_TAIL)}\n{app}"


BY_HAND = ("This is the check as QA runs it: all of it, whichever test of it you named, against the app started fresh "
           "from the code.")
HELD_TO = " What your finish is held to is listed in your task; run_checks runs exactly that."
# The recipe manager's TKT-21 (REQ-2.1, .3, .5) had all three passing after five minutes, went on with REQ-2.4, which
# was never its own, and lost its work on the way; its finish would have passed.
YOURS_PASS = ("\nYOUR criteria of {rid} ({own}) all PASS now. What still fails ({theirs}) is not this ticket's: do "
              "not work on it, a bug of the feature has it. Call run_checks now, then finish.")
YOURS_FAIL = "\nOf what fails, this ticket's own: {mine}. Not this ticket's, leave them: {theirs}."


def _whose(t: dict | None, rid: str, c: dict) -> str:
    """For a specified leaf, which of a failing check's criteria are its own: said right under the result."""
    parts = ticket_qa.split(t, c) if t else None
    if not parts or not parts[1]:
        return ""
    mine, theirs = parts
    said = (c.get("criteria") or {}).get("criteria") or {}
    own = [x for x in (t or {}).get("criteria") or [] if said.get(x) is True]
    if mine:
        return YOURS_FAIL.format(mine=", ".join(mine), theirs=", ".join(theirs))
    return YOURS_PASS.format(rid=rid, own=", ".join(own), theirs=", ".join(theirs)) if own else ""


def by_hand(pid: str, tid: str, command: str, told: str = "") -> str:
    """The acceptance checks a worker's shell command names, run as the gate runs them: the app started fresh from
    the code, the criteria judged, what the app logged. '' when the command names no requirement's check. The recipe
    manager's TKT-134 (a repair for REQ-2's failing check, with no requirement of its own) asked for REQ-2's test and
    was answered with its own gate: "All of it passes". tid: '' for a judge of a requirement; told: what a worker
    is told after it (HELD_TO)."""
    p = store.load(pid)
    t = tickets.get(p, tid)
    asked = set(ACCEPTANCE_FILE.findall(command))
    named = [r for r in p["requirements"]
             if asked & set(ACCEPTANCE_FILE.findall((r.get("check") or {}).get("command") or ""))]
    if not named:
        return ""
    ws = store.workspace(pid)
    clones.sync_checks(pid)
    acceptance.run_setup(pid)
    later = ticket_qa.later_for(p, t) if t else set()
    out = []
    for r in named[:3]:
        c, cmd = verify.run_check(ws, r, later, p.get("plan")), r["check"]["command"]
        note = f" [{c['summary']}]" if c.get("summary") else ""
        if c.get("void"):
            out.append(f"{r['id']} check: NOT RUN (`{cmd}`)\n{c['output']}")
        elif c["passed"]:
            out.append(f"{r['id']} check: PASS (`{cmd}`){note}")
        else:
            out.append(f"{r['id']} check: FAIL (exit {c['exit']}) (`{cmd}`){note}\n{failing_output(c)}"
                       + _whose(t, r["id"], c))
    return "\n\n".join(out) + f"\n\n{BY_HAND}{told}"


def checks(p: dict, t: dict) -> dict[str, tuple[bool, str]]:
    """The acceptance checks QA runs on ticket `t`, in requirement order: {id: (the ticket's own, command)}. Own: a
    requirement the ticket completes; the others passed before it and must not regress (ticket_qa.scope_for)."""
    scope, own = ticket_qa.scope_for(p, t), ticket_qa.completes(p, t)
    return {r["id"]: (r["id"] in own, r["check"]["command"]) for r in p["requirements"]
            if r["id"] in scope and (r.get("check") or {}).get("command")}


def listing(pid: str, tid: str) -> str:
    """What the finish gate will run on ticket `tid`, for the worker's task: workers learned about a check that
    passed before only from a refused finish, after they had built around it. '' when nothing is checked."""
    p = store.load(pid)
    t = tickets.get(p, tid)
    if t is None:
        return ""
    reqs = {r["id"]: r for r in p["requirements"]}
    out = [f"- {rid} check: `{cmd}` "
           + ("(this ticket completes it)" if own else "(passed before this ticket: must keep passing)")
           for rid, (own, cmd) in checks(p, t).items()]
    out += [f"- {rid} check, for {', '.join(cs)}: `{reqs[rid]['check']['command']}` (this ticket's own criteria: "
            "they must pass; the check calls the app from outside)"
            for rid, cs in ticket_qa.own_criteria(p, t).items() if rid not in checks(p, t)]
    out += [f"- {rid} check" + (f", for {', '.join(cs)}" if cs else "") + f": `{reqs[rid]['check']['command']}` "
            "(what the lane halted on: this repair is done when it passes; the check calls the app from outside)"
            for rid, cs in repairs(p, t).items()]
    if owed_tests(t):
        out += [f"- done_when {x.strip()}: `{done_when_command(x, _plan_test(p))}` "
                "(this leaf's own test: write it first)"
                for x in owed_tests(t)]
    owed = ticket_qa.owed_gates(t)
    if "tests" in owed:
        test = ((p.get("plan") or {}).get("test") or {}).get("command")
        out.append(f"- the unit tests: `{test}`" if test else "- the unit tests (no test command yet)")
    if "run" in owed and guidance.effective(p)["RUN_IN_VERIFY"]:
        out.append("- the app's run, as run_app does it")
    out.append("- no backup copies (*.bak, *.backup, *.orig, ...) added by the ticket")
    return "\n".join(out)


def broken_by(pid: str, t: dict) -> str:
    """Said when the unit tests fail that passed before the ticket started: workers take what an earlier run of their
    ticket broke for an old problem, "not related to my implementation", and call finish again. '' otherwise."""
    if (t.get("gate_baseline") or {}).get("tests") is not True:
        return ""
    ws = store.workspace(pid)
    files = ticketwork.changed(ws, ticketwork.start(ws, t["id"]))
    if not files:
        return ""
    return ("These failures are NOT old: all unit tests passed before this ticket started. Something it changed since, "
            "in this run or an earlier one, causes them:\n" + "\n".join(files[:CHANGED_SHOWN]) + "\n"
            "undo_changes puts a file of this list back when the ticket does not need its change.")


def unreached(ws: Path, t: dict, said: str) -> str:
    """Said first in a refusal: the routes that are never reached (workspace/routes.py) among those the ticket is
    about: named in its interface, in its done_when tests or in what the checks just said (`said`). '' when none.
    Four leaves of the recipe manager were to serve GET /api/v1/recipes/import, declared below
    /api/v1/recipes/{recipe_id}: their tests got that route's 500, and none of their workers found out why."""
    about = [str(t.get("interface") or ""), said]
    for test in leaves.tests_by_file(t):
        try:
            about.append((ws / test).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
    text = "\n".join(about)
    found = [routes.note(f, s) for f, s in routes.in_files(ws, structure.list_files(ws)) if s.path in text]
    if not found:
        return ""
    return ("a route this ticket's checks call is never reached, whatever its function does:\n"
            + "\n".join(f"- {x}" for x in found[:5]))


def later_work(p: dict, t: dict, said: str) -> str:
    """Said first in a refusal: what the checks said (`said`) shows the placeholder of a feature that is built later,
    so a test asks this ticket for another feature's work. '' when there is none.
    The architecture (F0) of a small library got a ticket "integration tests for complete functionality": its own
    test called a function F1 builds. The worker saw that, wrote it into two comments, and its run ended on the same
    refusal: nothing told it that the test was its own to change."""
    later = {s["id"] for s in feature_plan.pending(p.get("plan") or {})} - {t.get("feature")}
    hit = sorted(set(PLACEHOLDER.findall(said)) & later)
    if not hit:
        return ""
    return (f"a test ran into the placeholder of {', '.join(hit)} (\"not implemented yet ({hit[0]})\"): that part "
            f"is built later, by another ticket. Never implement it here, and no test of this ticket may need it. If "
            f"the failing test is one this ticket wrote, change it so that it checks only what this ticket delivers "
            f"(the modules import, the functions exist and are wired): the finished behaviour is tested by "
            f"{hit[0]}'s tickets. If it is a locked check, load the skill `disputed-check` and dispute it.")


def changed_files(ws, tid: str) -> list[str]:
    """The files the ticket changed or added since it started."""
    return [ln.split(" ", 1)[1].split(" (")[0] for ln in ticketwork.changed(ws, ticketwork.start(ws, tid))
            if not ln.startswith("D ")]


def leftovers(ws, tid: str) -> str:
    """The backup copies the ticket added since it started, as the refusal names them; '' when there are none."""
    added = [ln.split(" ", 1)[1].split(" (")[0] for ln in ticketwork.changed(ws, ticketwork.start(ws, tid))
             if ln.startswith("A ")]
    spare = [a for a in added if BACKUP.search(a)]
    if not spare:
        return ""
    return ("backup copies: FAIL. Your ticket added these files, which would be committed with the product:\n"
            + "\n".join(spare[:CHANGED_SHOWN]) + "\n"
            "git keeps every earlier state, so no copy is needed: remove them with undo_changes.")


# Said when the unit tests failed: workers took "never the locked checks" to cover the unit tests too, and kept
# calling finish while an old test pinned behaviour their ticket was meant to change.
UNIT_TESTS_HINT = ("\nThe unit tests are not locked (only .loopsmith/acceptance/ is). If a failing unit test pins "
                   "behaviour your ticket deliberately changes (a placeholder \"not implemented\" test, an old error "
                   "type or interface), update that test with edit_file to assert what the ticket asks for, and say "
                   "so in your report. So does a test whose mock does not know a call your code now makes: set the "
                   "mock up for it. Code another feature owns stays as it is: a placeholder raising \"not "
                   "implemented yet (F4)\" is not yours to implement. If your ticket replaced one, in this run or an "
                   "earlier one, put the file back with undo_changes and leave its test alone. If a test fails on "
                   "behaviour nobody asked to change, fix the code instead.")


def refusal(text: str) -> str:
    """What the worker gets back when its finish is refused."""
    return ("error: finish refused: QA would fail this ticket. These are the checks QA runs on it, run now in "
            f"your workspace:\n{text}\n\nFix the code (never the locked checks), re-run what failed, then call "
            "finish again. If a locked check itself contradicts its requirement, load the skill `disputed-check`; "
            "the verifier answers right away."
            + (UNIT_TESTS_HINT if "tests: FAIL" in text else ""))
