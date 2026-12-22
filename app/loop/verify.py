"""One verification round, in separate phases:
     PROD CHECK -> setup -> TEST (acceptance checks + unit tests) -> STATIC (structure + quality) -> RUN -> REVIEW
The prod check (app/loop/prod_check.py) is DevOps': the app must start in a fresh prod sandbox before QA judges it.
The project-level gates (tests, run, structure, quality) are decided here; the Reviewer agent
(app/agents/reviewer.py) judges each requirement."""
import json
import re
from pathlib import Path

from ..agents.reviewer import Reviewer
from ..agents.briefs import existing_code
from ..core import config, guidance, store
from ..domain import checks as criteria_checks
from ..domain import criteria
from ..project import checkrules, clarify, tickets
from ..workspace import clones, phases, quality, sandbox, screenshots, ticketwork, treeguard
from ..workspace.shell import run_shell
from . import acceptance, prod_check, report, runner
from .report import GATES



def verify(pid: str, stop_ev, scope: set[str] | None = None, smoke_blocks: bool = True,
           label: str = "", later: set[str] | None = None, review: bool = True) -> tuple[list[dict], dict]:
    """`scope` limits the round to those requirements (a feature); the gates always cover the whole project.
    `later`: criteria a later feature delivers, not held in this round (feature_plan.later_criteria).
    review=False: the checks and gates decide, no reviewer is asked and no requirement's verdict is changed (the QA
    of a specified leaf: its parent and its feature are reviewed).
    Returns (per-requirement results, project-level gates)."""
    p = store.load(pid)
    reqs = [r for r in p["requirements"] if scope is None or r["id"] in scope]
    ws = store.workspace(pid)
    g = guidance.effective(p)
    runner.phase(pid, "verifying", f"Iteration {p['iteration']}: verifying {len(reqs)} requirements")
    prod = prod_check.check(pid, stop_ev) if g["RUN_IN_VERIFY"] else {}
    clones.sync_checks(pid)  # in a feature's clone: the locked checks, whatever a command did to them
    acceptance.run_setup(pid)
    quality.write_configs(store.lsdir(pid), g)
    checks = _run_checks(pid, stop_ev, p, reqs, later or set())
    runner.step(pid, "unit_tests", f"Iteration {p['iteration']}: unit tests and coverage")
    tests = phases.run_tests(ws, p["plan"], timeout=900, coverage=True)
    store.emit(pid, "gate", phases.summary("tests", tests).split("\n")[0], gate="tests", passed=tests["passed"])
    runner.check(stop_ev)
    analysis = _static(pid, p, tests)
    run = _run_app(pid, stop_ev, p, g, smoke_blocks, prod_check.gate_note(prod)) if g["RUN_IN_VERIFY"] else None
    gates = {"tests": slim_tests(tests), "run": run, "structure": slim(analysis["structure"]),
             "quality": slim(analysis["quality"]), "iteration": p["iteration"]}
    # what a requirement's reviewer goes by; structure and quality are gates of their own, and a small reviewer
    # that was shown their findings failed REQ-4 over lint and directory names although its check passed
    round_info = "\n".join([phases.summary("tests", tests), phases.summary("run", run) if run else "run: off"])
    results = []
    whole = treeguard.code_state(ws)
    broken = tests.get("passed") is False or (run is not None and run.get("passed") is False)
    for req in reqs:
        runner.check(stop_ev)
        runner.step(pid, "review", f"Iteration {p['iteration']}: QA reviewing {req['id']}")
        held = {**req, "later_criteria": sorted(set(criteria.ids(req)) & (later or set()))}
        if not review:
            c = checks.get(req["id"])
            ok = c is None or c["passed"]
            results.append({"id": req["id"], "passed": ok, "check": c, "verdict": None,
                            "outcome": "PASS" if ok else "FAIL", "code": ""})
            continue
        result = _judge(pid, stop_ev, p, held, checks.get(req["id"]), round_info, req_code(ws, p, req["id"], whole),
                        broken=broken)
        results.append({"id": req["id"], **result})
    def record(p: dict) -> None:
        p["gates"] = gates
        p["history"].append({"iteration": p["iteration"], "label": label or f"it {p['iteration']}",
                             "passed": [r["id"] for r in results if r["passed"]],
                             "failed": [r["id"] for r in results if not r["passed"]],
                             "gates": {k: (gates[k] or {}).get("passed") for k in GATES}})
    store.mutate(pid, record)
    report.write_report(pid)
    return results, gates


def _run_checks(pid: str, stop_ev, p: dict, reqs: list[dict], later: set[str]) -> dict[str, dict]:
    """TEST: the locked acceptance checks."""
    checks: dict[str, dict] = {}
    for req in reqs:
        runner.check(stop_ev)
        if (req.get("check") or {}).get("command"):
            runner.step(pid, "acceptance_tests", f"Iteration {p['iteration']}: acceptance test of {req['id']}")
            c = run_check(store.workspace(pid), req, later, p.get("plan"))
            if c.get("void"):  # judged by review this round; acceptance.ensure_checks has it written again
                store.emit(pid, "warn", f"{req['id']} check not run, it says nothing about the code:\n"
                                        f"{checkrules.note(c['void'])}", req=req["id"])
                continue
            checks[req["id"]] = c
            store.emit(pid, "check", f"{req['id']} check {'PASS' if c['passed'] else 'FAIL'} (exit {c['exit']})"
                                     + (f": {c['summary']}" if c["summary"] else ""),
                       req=req["id"], passed=c["passed"])
    return checks


# A check that talks to the app over HTTP needs it running. The recipe manager's REQ-5 check fetched
# http://localhost:8000 nine times, "fetch failed", and no ticket could ever pass it. One that names localhost
# (project/checkrules.py) is run with the plan's app started; so is one whose output says nobody answered.
_NO_APP = re.compile(r"ECONNREFUSED|fetch failed|Connection refused|Failed to establish a new connection"
                     r"|Connect call failed|connection attempts failed", re.IGNORECASE)
_CHECK_EXIT = "__LOOPSMITH_CHECK_EXIT__"
WITH_APP = "(run with the app started by the plan's run commands, since the check talks to it over HTTP)"
VOID = ("NOT RUN: this check says nothing about the code (it cannot pass, or cannot fail, whatever the code does), "
        "so it is not held against the code:\n{why}\nThe Verifier writes it again before the next QA round.")
NO_APP = ("(the check talks to the app over HTTP, but the app did not start with the plan's run commands: {why}. "
          "The check ran without it.)")


_REQUEST = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE) (/\S*?)(?:\?\S*)?(?: HTTP/[\d.]+)?\"? (\d{3})\b")
_NUMBER = re.compile(r"/\d+(?=/|$)")
_RAISED = re.compile(r"^[A-Za-z_][\w.]*(?:Error|Exception)\b.*$", re.MULTILINE)
APP_SAID = ("What the app logged while the check ran (the requests it did not answer with success, what it logged "
            "before an error, what it raised):")


_NAMES_ERROR = re.compile(r"(?:Error|Exception)\b|\bERROR\b")
_NO_TABLE = re.compile(r"no such table:? ?[`'\"]?([\w.]+)|relation \"([\w.]+)\" does not exist"
                       r"|Table '([\w.]+)' doesn't exist")
NO_TABLE = ("  -> The app has no table `{table}`. A check starts the app on the database a fresh checkout has (the "
            "database files git ignores are removed first), so only what the app itself does when it starts counts: "
            "a table your tests, a script or a command of yours created is not there. Read the code that creates "
            "the tables when the app starts and make it create `{table}`. With an ORM: compare the base class whose "
            "tables that code creates with the base class the model of `{table}` is defined on (two bases of the "
            "same name in two modules are two sets of tables), and see that the model's module is imported before. "
            "Then run the check again.")


def no_table(log: str) -> str:
    """What a worker is told when the app answered without a table of its database: '' when the log names none.
    The recipe manager's builder model read "no such table: vendors", found that create_all made no table on the
    base the app's start imports and made them on the models' base, and went on to change the model's id column:
    in its clone the table had always been there, left by its own tests."""
    m = _NO_TABLE.search(log or "")
    return NO_TABLE.format(table=next(g for g in m.groups() if g)) if m else ""


def _reason(before: list[str]) -> list[str]:
    """Of what the app logged before it answered with an error, the lines that say why: the last two, and the
    latest line shortly before them that names an error. A message of several lines ends in its details: the vendor
    bug's worker was shown the parameters of a statement and a link to SQLAlchemy's help, and not the line above
    them, "(sqlite3.OperationalError) no such table: vendors"."""
    named = next((x for x in reversed(before[-8:-2]) if _NAMES_ERROR.search(x)), None)
    return [*([named] if named else []), *before[-2:]]


def app_said(log: str, limit: int = 12) -> str:
    """What the app's log says about a failing check: each request it answered with a redirect or an error, counted,
    with what it logged right before the first such answer, and the errors it raised. '' when it logged neither. A
    check from outside says "expected 201, got 500": the recipe manager's worker on the bug for seven such criteria
    ended without a change, while the app's log named the one route behind all seven (POST /api/v1/vendors/) and
    why ("'contact_email' is an invalid keyword argument for Vendor")."""
    seen: dict[str, int] = {}
    why: dict[str, list[str]] = {}
    before: list[str] = []  # what was logged since the last request
    for line in (log or "").splitlines():
        m = _REQUEST.search(line)
        if m is None:
            if line.strip():
                before.append(line.strip()[:300])
            continue
        method, path, status = m.groups()
        if status[0] in "345":
            key = f"{method} {_NUMBER.sub('/<id>', path)} -> {status}"
            seen[key] = seen.get(key, 0) + 1
            if status[0] == "5" and before:
                why.setdefault(key, _reason(before))
        before = []
    shown = {x for lines in why.values() for x in lines}
    raised = [x for x in dict.fromkeys(m.group(0).strip()[:300] for m in _RAISED.finditer(log or ""))
              if x not in shown]
    rows = []
    for key, n in sorted(seen.items(), key=lambda kv: -kv[1])[:limit]:
        rows += [f"  {key}" + (f" ({n} times)" if n > 1 else ""), *(f"      {x}" for x in why.get(key, []))]
    rows += [f"  raised: {x}" for x in raised[-5:]]
    if rows and (hint := no_table(log)):
        rows.append(hint)
    return "\n".join([APP_SAID, *rows]) if rows else ""


def _with_app(ws: Path, cmd: str, plan: dict) -> tuple[int, str, str] | str:
    """The check `cmd` run while the plan's app is up (started and ready): (exit, output, the app's log); why not,
    when the app did not get ready. The smoke command is left out: it is the run gate's."""
    r = phases.run_app(ws, {**(plan.get("run") or {}), "smoke": ""}, smoke_timeout=config.COMMAND_TIMEOUT,
                       after_ready=f"( {cmd} ) 2>&1; echo {_CHECK_EXIT}$?", setup=plan.get("setup_command") or "")
    out = str(r.get("after_ready") or "")
    if _CHECK_EXIT not in out:
        return str(r.get("detail") or "it did not get ready")
    body, _, code = out.rpartition(_CHECK_EXIT)
    return int(code.strip()) if code.strip().lstrip("-").isdigit() else 1, body, str(r.get("log") or "")


def run_check(ws: Path, req: dict, later: set[str] | None = None, plan: dict | None = None) -> dict:
    """The requirement's check, judged by its criteria (domain/checks.py): those in `later` are not held. plan: the
    project's plan; a check that talks to the app over HTTP is run with the plan's app started.
    {exit, passed, output, criteria, summary}. A check that breaks the rules of a check (project/checkrules.py: it
    starts the app itself, it is written for a framework the project does not have, ...) is not run: its result
    says why in `void`, and whoever asked treats the requirement as one without a check. The recipe manager's REQ-4
    check could not pass; three QA rounds sent tickets back over it."""
    cmd = criteria_checks.command(req["check"]["command"])
    plan = plan or {}
    found = [why] if (why := checkrules.hollow(cmd, ws)) else checkrules.flaws(
        req, cmd, checkrules.sources(ws, cmd), plan, checkrules.stacks(ws), later=later)
    if found:
        return {"exit": -1, "passed": False, "void": found, "output": VOID.format(why=checkrules.note(found)),
                "criteria": {"passed": False, "by": "exit", "criteria": {}, "later": []},
                "summary": "not run: the check says nothing about the code as it is"}
    can_start = bool(((plan.get("run") or {}).get("start") or "").strip())
    served: tuple[int, str, str] | str | None = None
    if can_start and checkrules.needs_app(checkrules.sources(ws, cmd), plan):
        served = _with_app(ws, cmd, plan)
    if not isinstance(served, tuple):
        code, out = run_shell(cmd, ws, config.COMMAND_TIMEOUT)
        if served is None and code != 0 and can_start and _NO_APP.search(out):
            served = _with_app(ws, cmd, plan)
    note, app = NO_APP.format(why=served) if isinstance(served, str) else "", ""
    if isinstance(served, tuple):
        (code, out, log), note = served, WITH_APP
        app = app_said(log) if code != 0 else ""
    if code != 0 and "has no table" not in app and (hint := no_table(out)):
        # A check that imports the app (a test client) has the app's errors in its own output, and no log: the
        # recipe manager's REQ-10 check failed on "no such table: recipes" for a ticket whose file was a view; its
        # workers and the supervisor went after the status code of another route, six runs long.
        app = "\n".join(x for x in (app, f"What the check's output says about the app:\n{hint}") if x)
    ids = criteria.ids(req)
    v = criteria_checks.verdict(out, code, ids, set(ids) - later if later and set(ids) & later else None)
    return {"exit": code, "passed": v["passed"], "criteria": v, "summary": criteria_checks.summary(v), "app": app,
            "output": "\n".join(x for x in (note, phases.digest(out, 4000), app) if x)}


def _static(pid: str, p: dict, tests: dict) -> dict:
    """STATIC: structure rules + quality goals (deterministic)."""
    runner.step(pid, "static_analysis", f"Iteration {p['iteration']}: structure and quality analysis")
    analysis = quality.analyze(store.workspace(pid), store.lsdir(pid), p, tests=tests,
                               make_baseline=existing_code(p))
    (store.project_dir(pid) / "quality.json").write_text(json.dumps(analysis))
    for key in ("structure", "quality"):
        if analysis[key]["passed"] is not None:
            store.emit(pid, "gate", f"{key}: {'PASS' if analysis[key]['passed'] else 'FAIL'} "
                                    f"({analysis[key]['new']} new findings, gate {analysis[key]['gate']})",
                       gate=key, passed=analysis[key]["passed"])
    return analysis


def _run_app(pid: str, stop_ev, p: dict, g: dict, smoke_blocks: bool, prod_note: str = "") -> dict:
    """RUN: start -> ready -> smoke -> stop, with a screenshot when the app has a UI. It runs in a prod
    sandbox made for this run (the project's base + prod playbooks) and removed after it, so prod.yml is exercised
    as on a clean deploy; in the dev one while there is none.
    The plan's setup command runs there first: setup ran in the dev sandbox, which the prod one does not share."""
    runner.check(stop_ev)
    runner.step(pid, "run_app", f"Iteration {p['iteration']}: start → ready → smoke → stop")
    with sandbox.fresh_prod(store.workspace(pid)):
        run, shot = screenshots.run_app(pid, store.workspace(pid), p["plan"].get("run"), g["RUN_READY_TIMEOUT"],
                                        g["RUN_SMOKE_TIMEOUT"], setup=p["plan"].get("setup_command") or "")
    note = run.pop("screenshot_note", "")
    if prod_note and not run.get("passed"):
        run["detail"] = f"{run['detail']}; {prod_note}"
    if not smoke_blocks:
        run = smoke_not_blocking(run)
    store.emit(pid, "gate", phases.summary("run", run).split("\n")[0], gate="run", passed=run["passed"],
               **({"screenshot": shot} if shot else {}), **({"screenshot_note": note} if note else {}))
    return run


def req_code(ws: Path, p: dict, rid: str, whole: str) -> str:
    """The state of the code of requirement `rid`: the files its tickets changed (merging another feature's work
    leaves it as it is), `whole` (the whole tree's) when no ticket of it has changed a file."""
    tids = {t["id"] for f in p["plan"].get("features") or [] for t in tickets.owners(p, f["id"], rid)}
    paths = ticketwork.files(ws, tids)
    return treeguard.code_state(ws, paths) if paths and whole else whole


def _judge(pid: str, stop_ev, p: dict, req: dict, check: dict | None, round_info: str,
           code: str = "", broken: bool = False) -> dict:
    """REVIEW: the verdict on one requirement, saved on it (with its QA report). `code`: the state of the code it is
    about (treeguard.code_state). broken: the app's tests or its start failed this round."""
    cmd = (req.get("check") or {}).get("command")
    verdict = None
    streak = (req.get("fail_streak", 0) + 1) if (check and not check["passed"]) else 0
    if check and not check["passed"] and streak < 2:
        # Deterministic failure: the test output is the feedback. No need to spend a review.
        passed = False
    elif req.get("passed_review") and check and check["passed"] and _reviewed(req, check) and (
            not (req.get("check") or {}).get("early") or (code and (req.get("result") or {}).get("code") == code)):
        # (a check that passed before its tickets were built says little: its verdict holds for the code it saw)
        # Reviewed before and the check still passes: no regression, keep the verdict.
        passed = True
        verdict = (req.get("result") or {}).get("verdict")
    elif req.get("passed_review") and check is None and code and (req.get("result") or {}).get("code") == code:
        # No check, so the reviewer's opinion is all there is: asked twice about the same code it may answer
        # differently, and finished tickets would go back for nothing. It is asked again once the code changes.
        passed = True
        verdict = (req.get("result") or {}).get("verdict")
        store.emit(pid, "verdict", f"{req['id']} review PASS: kept, the code has not changed since it passed",
                   req=req["id"], passed=True)
    elif (open_c := clarify.open_for(p, "story", req["id"])) is not None and not _moot(open_c, code, broken):
        # NEEDS REVIEW is waiting for the user's answer: no point in reviewing again.
        passed = False
        verdict = {"passed": False, "outcome": "NEEDS_REVIEW", "evidence": f"waiting for {open_c['id']}",
                   "missing": open_c["question"], "fix_instructions": "", "check_is_wrong": False,
                   "repro_steps": []}
    else:
        # Also reached when a check keeps failing: the reviewer then judges whether the CHECK is wrong.
        check_txt = (f"command: {cmd}\nexit {check['exit']}"
                     + (f"\n{check['summary']}" if check.get("summary") else "")
                     + f"\n{check['output'][-2500:]}") if check else ""
        if streak >= 2:
            check_txt += (f"\n\nNOTE: this check has failed {streak} verification rounds in a row despite fixes. "
                          f"Read the check script itself critically: if it cannot pass for a correct "
                          f"implementation, set check_is_wrong=true.")
        verdict = Reviewer(pid, req, check_txt, round_info, should_stop=stop_ev.is_set,
                           meter=runner.meter(p)).verdict()
        runner.check(stop_ev)
        passed = bool(verdict["passed"]) and (check is None or check["passed"])
        unjudged = verdict.get("no_verdict") and check is not None and not check["passed"]
        verdict = _settle_question(pid, req, verdict, code, broken, bool(unjudged))
        store.emit(pid, "verdict", f"{req['id']} review {'PASS' if verdict['passed'] else 'FAIL'}: "
                                   f"{verdict['evidence'][:400]}", req=req["id"], passed=passed)
    result = {"passed": passed, "check": check, "verdict": verdict, "iteration": p["iteration"],
              "outcome": outcome(passed, check, verdict), "code": code}
    if result["outcome"] != "NEEDS_REVIEW":
        _withdraw_question(pid, req["id"])
    report.qa_report(pid, req, result)
    acceptance.set_req(pid, req["id"], result=result, fail_streak=streak,
                       passed_review=bool(passed and verdict and verdict.get("passed")))
    return result


def _reviewed(req: dict, check: dict) -> bool:
    """The review that passed held every criterion this check holds now: a criterion a feature took on since (it
    was a later one's before) is reviewed, not taken as passed."""
    now = set((check.get("criteria") or {}).get("criteria") or {})
    before = ((req.get("result") or {}).get("check") or {}).get("criteria") or {}
    if not now or before.get("by") != "criteria":
        return True
    return now <= set(before.get("criteria") or {})


def smoke_not_blocking(run: dict) -> dict:
    """During features the app must start and get ready; the smoke test exercises the main feature path, which only
    exists once the features are done. A failing smoke is reported to QA but does not block the feature; the
    hardening loop enforces it."""
    if run.get("stage") != "smoke" or run.get("passed"):
        return run
    return {**run, "passed": True, "smoke_failed": True,
            "detail": f"{run['detail']} (not blocking during features: the smoke test needs later features)"}


def outcome(passed: bool, check: dict | None, verdict: dict | None) -> str:
    if passed:
        return "PASS"
    if (verdict or {}).get("outcome") == "NEEDS_REVIEW" and (check is None or check["passed"]):
        return "NEEDS_REVIEW"
    return "FAIL"


def _moot(c: dict, code: str, broken: bool = False) -> bool:
    """QA's open question on a story was asked about other code, or the app's tests or its start fail (the workers'
    to fix, not the user's to answer): QA looks again instead of waiting for the user."""
    return c["by"].startswith("reviewer:") and (broken or (bool(code) and c.get("code") != code))


def _withdraw_question(pid: str, rid: str) -> None:
    """The story has a verdict other than NEEDS REVIEW (a pass, a failing check, a FAIL): QA's open question on it no
    longer waits for the user."""
    open_c = clarify.open_for(store.load(pid), "story", rid)
    if open_c and open_c["by"].startswith("reviewer:"):
        store.mutate(pid, lambda p: clarify.withdraw(p, open_c["id"], "QA judged the story again"))
        store.emit(pid, "clarification", f"{open_c['id']} {rid} withdrawn: QA judged the story again")


def _settle_question(pid: str, req: dict, verdict: dict, code: str, broken: bool, unjudged: bool) -> dict:
    """What QA's verdict means for the user. NEEDS REVIEW while the app's tests or its start fail is the workers' to
    fix (a FAIL), not a question for the user; otherwise it is asked (a failing check says enough). Returns the
    verdict."""
    if verdict.get("outcome") == "NEEDS_REVIEW" and broken:
        fix = verdict.get("fix_instructions") or verdict.get("missing") or verdict.get("evidence") or ""
        verdict = {**verdict, "outcome": "FAIL", "fix_instructions": "The app's tests or its start fail, so QA "
                   f"could not verify this story: make them pass first.\n{fix}".strip()}
    elif verdict.get("outcome") == "NEEDS_REVIEW" and not unjudged:
        escalate(pid, req, verdict, code)
    return verdict


def escalate(pid: str, req: dict, verdict: dict, code: str = "") -> None:
    """QA could not verify a story: ask the user (once per open question), noting the code it was about."""
    def ask(p: dict) -> dict:
        c = clarify.ask(p, "story", req["id"], verdict.get("missing") or verdict.get("evidence") or "QA needs more "
                        "information to verify this story", f"reviewer:{req['id']}")
        if code:
            c["code"] = code
        return c
    c = store.mutate(pid, ask)
    store.emit(pid, "clarification", f"{c['id']} {req['id']} NEEDS REVIEW: {c['question'][:300]}")


def slim(x: dict) -> dict:
    """Gate result without the long findings list (that stays in data/projects/<id>/quality.json)."""
    return {k: v for k, v in x.items() if k != "findings"}


def slim_tests(t: dict) -> dict:
    return {**t, "output": (t.get("output") or "")[-3000:]}


def failing_gates(gates: dict, g: dict) -> list[str]:
    """Project-level gates that keep the project from being done. Tests and run always block when they ran and
    failed; structure and quality only with gate=block."""
    out = []
    for k in ("tests", "run"):
        r = gates.get(k)
        if r and not r.get("skipped") and r.get("passed") is False:
            out.append(k)
    for k, key in (("structure", "STRUCTURE_GATE"), ("quality", "QUALITY_GATE")):
        r = gates.get(k) or {}
        if guidance.blocking(g, key) and r.get("passed") is False:
            out.append(k)
    return out
