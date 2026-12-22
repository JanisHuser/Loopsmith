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

In a project designed as stubs (app/loop/stubfill.py) the design is checked too: no stub gone, no signature changed,
and every filled stub in a file the ticket changed still passes its own tests.

Backup copies the ticket added (recipe.py.backup, plan.json.bak, ...) refuse it too: workers kept them "to be safe"
and they were committed with the product.
"""
import re
from pathlib import Path

from ..agents import builder
from ..core import guidance, store
from ..project import feature_plan, tickets
from ..workspace import clones, phases, routes, sandbox, structure, ticketwork
from . import acceptance, stubfill, ticket_qa, verify

OUTPUT_TAIL = 1500
CHANGED_SHOWN = 30
PLACEHOLDER = re.compile(r"not implemented yet \((F\d+)\)")  # what the architecture leaves for a later feature
BACKUP = re.compile(r"(\.(bak|backup|orig|old|fixed|rej|swp|tmp)|~)$", re.IGNORECASE)


def check(pid: str, tid: str) -> dict:
    """{passed, text}: text lists every check and gate that ran, with the output of the failing ones."""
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
    for rid, (own, cmd) in checks(p, t).items():
        c = verify.run_check(ws, reqs[rid], p.get("plan"))
        if c.get("void"):  # not the worker's to fix, and nothing its code could pass
            lines.append(f"{rid} check: NOT RUN (`{cmd}`): it says nothing about the code as it is, so it is not "
                         f"held against this ticket. The Verifier writes it again; the gates below decide.")
            continue
        whose = "" if c["passed"] else f" {OWN if own else builder.REGRESSION}"
        note = f" [{c['summary']}]" if c["summary"] else ""
        verdict = "PASS" if c["passed"] else f"FAIL (exit {c['exit']})"
        lines.append(f"{rid} check: {verdict} (`{cmd}`){note}{whose}"
                     + ("" if c["passed"] else f"\n{failing_output(c)}"))
        failed = failed or not c["passed"]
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
        lines[:0] = [f"FIRST: {why}\n" for why in (unreached(ws, whole), later_work(p, t, whole)) if why]
    store.emit(pid, "check", f"{tid} finish gate: {'FAIL' if failed else 'PASS'}", passed=not failed)
    return {"passed": not failed, "text": "\n".join(x for x in lines if x) or "nothing to check for this ticket"}


OWN = "(this ticket's requirement: yours to make pass)"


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


def _plan_test(p: dict) -> str:
    return str(((p.get("plan") or {}).get("test") or {}).get("command") or "")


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


def by_hand(pid: str, tid: str, command: str, told: str = "") -> str:
    """The acceptance checks a worker's shell command names, run as the gate runs them: the app started fresh from
    the code, the criteria judged, what the app logged. '' when the command names no requirement's check. The recipe
    manager's TKT-134 (a repair for REQ-2's failing check, with no requirement of its own) asked for REQ-2's test and
    was answered with its own gate: "All of it passes". tid: '' for a judge of a requirement; told: what a worker
    is told after it (HELD_TO)."""
    p = store.load(pid)
    asked = set(ACCEPTANCE_FILE.findall(command))
    named = [r for r in p["requirements"]
             if asked & set(ACCEPTANCE_FILE.findall((r.get("check") or {}).get("command") or ""))]
    if not named:
        return ""
    ws = store.workspace(pid)
    clones.sync_checks(pid)
    acceptance.run_setup(pid)
    out = []
    for r in named[:3]:
        c, cmd = verify.run_check(ws, r, p.get("plan")), r["check"]["command"]
        note = f" [{c['summary']}]" if c.get("summary") else ""
        if c.get("void"):
            out.append(f"{r['id']} check: NOT RUN (`{cmd}`)\n{c['output']}")
        elif c["passed"]:
            out.append(f"{r['id']} check: PASS (`{cmd}`){note}")
        else:
            out.append(f"{r['id']} check: FAIL (exit {c['exit']}) (`{cmd}`){note}\n{failing_output(c)}"
                      )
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
    out = [f"- {rid} check: `{cmd}` "
           + ("(this ticket completes it)" if own else "(passed before this ticket: must keep passing)")
           for rid, (own, cmd) in checks(p, t).items()]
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


def unreached(ws: Path, said: str) -> str:
    """Said first in a refusal: the routes that are never reached (workspace/routes.py) among those the checks just
    said something about (`said`). '' when none."""
    found = [routes.note(f, s) for f, s in routes.in_files(ws, structure.list_files(ws)) if s.path in said]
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
