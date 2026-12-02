"""The requirements loop.

  requirements ──► plan + contract ──► acceptance checks (independent verifier, locked)
        ▲                                         │
        │                                         ▼
   user edits ◄── needs_attention ◄── verify every requirement ◄── build / fix
                                          │   (checks + reviewer)        ▲
                                          └──── failures fed back ───────┘
"""
import json
import threading
import traceback

from . import config, llm, store
from .agent import run_agent
from .tools import PROTECTED, ToolBox, run_shell

_threads: dict[str, threading.Thread] = {}
_stops: dict[str, threading.Event] = {}


# --------------------------------------------------------------------------- run control
def is_running(pid: str) -> bool:
    t = _threads.get(pid)
    return bool(t and t.is_alive())


def stop(pid: str):
    if pid in _stops:
        _stops[pid].set()


def _launch(pid: str, target, *args):
    if is_running(pid):
        raise RuntimeError("a job is already running for this project")
    ev = threading.Event()
    _stops[pid] = ev

    def wrapper():
        try:
            target(pid, ev, *args)
        except _Stopped:
            store.update(pid, status="stopped", phase_detail="stopped by user")
            store.emit(pid, "phase", "Stopped by user")
        except Exception as e:  # noqa: BLE001
            store.update(pid, status="error", phase_detail=str(e))
            store.emit(pid, "error", f"{e}\n{traceback.format_exc()[-2000:]}")

    t = threading.Thread(target=wrapper, daemon=True)
    _threads[pid] = t
    t.start()


class _Stopped(Exception):
    pass


def _phase(pid, status, detail):
    store.update(pid, status=status, phase_detail=detail)
    store.emit(pid, "phase", detail, status=status)


def _req_brief(r: dict) -> str:
    crit = "\n".join(f"    - {c}" for c in r.get("acceptance_criteria", []))
    return f"{r['id']} [{r.get('priority', 'must')}] {r['title']}\n  {r.get('description', '')}\n  Acceptance criteria:\n{crit}"


def _all_reqs(p) -> str:
    return "\n\n".join(_req_brief(r) for r in p["requirements"])


def _meter(p) -> dict:
    return {"iteration": p.get("iteration", 0)}


def _notes(p) -> str:
    if not p.get("notes"):
        return ""
    return "\n\nGuidance from the user (always follow):\n" + "\n".join(f"- {n}" for n in p["notes"])


# --------------------------------------------------------------------------- 1. requirements
REQ_SYSTEM = """You are a meticulous requirements engineer. Turn the user's idea into a complete, testable
requirements specification. Each requirement must be atomic, unambiguous and verifiable.

Rules:
- Cover functional behaviour, inputs/outputs, error handling, edge cases, and how the software is run.
- Acceptance criteria must be concrete and observable (commands, outputs, files, HTTP responses, exit codes).
- verification = "automated" when a script/test can check it, "review" only when it truly needs judgement
  (e.g. code quality, documentation clarity).
- priority is one of must | should | could.
- List open questions where the idea is ambiguous; still make a sensible assumption in the requirements
  and state it.

Reply with ONLY JSON:
{"requirements":[{"id":"REQ-1","title":"...","description":"...","acceptance_criteria":["..."],
  "verification":"automated","priority":"must"}],
 "questions":["..."]}"""


def _validate_reqs(d):
    assert isinstance(d, dict) and isinstance(d.get("requirements"), list) and d["requirements"], \
        "need a non-empty 'requirements' list"
    for i, r in enumerate(d["requirements"], 1):
        r["acceptance_criteria"] = normalize_criteria(r.get("acceptance_criteria"))
        assert r.get("title") and r.get("acceptance_criteria"), f"requirement {i} needs title and acceptance_criteria"
        r["id"] = f"REQ-{i}"
        r.setdefault("description", "")
        r["verification"] = "review" if r.get("verification") == "review" else "automated"
        r["priority"] = r.get("priority") if r.get("priority") in ("must", "should", "could") else "must"


def draft_requirements(pid: str):
    _launch(pid, _draft_requirements)


def _draft_requirements(pid, stop_ev):
    p = store.load(pid)
    _phase(pid, "requirements", "Drafting requirements")
    user = f"Project name: {p['name']}\n\nIdea:\n{p['description']}"
    if p.get("answers"):
        user += f"\n\nAnswers to earlier questions / extra details:\n{p['answers']}"
    if p.get("requirements"):
        user += "\n\nPrevious draft (improve it, keep what is good):\n" + _all_reqs(p)
    user += store.knowledge_context(pid)
    data = llm.ask_json(REQ_SYSTEM, user, _validate_reqs, meter={"pid": pid, "role": "requirements"})
    reqs = [_fresh_req(r) for r in data["requirements"]]
    store.update(pid, requirements=reqs, questions=data.get("questions", []), status="draft",
                 phase_detail="Requirements drafted. Review, edit, then start the build.")
    store.emit(pid, "phase", f"Drafted {len(reqs)} requirements", status="draft")


def _fresh_req(r):
    return {**{k: r[k] for k in ("id", "title", "description", "acceptance_criteria", "verification", "priority")},
            "check": None, "result": None, "passed_review": False, "fail_streak": 0}


def normalize_criteria(v) -> list[str]:
    """Models sometimes send criteria as one bulleted text block; store one criterion per entry."""
    import re
    items = v if isinstance(v, list) else [v or ""]
    out = []
    for item in items:
        for line in str(item).splitlines():
            line = re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s+", "", line).strip()
            if line:
                out.append(line)
    return out


def set_requirements(pid: str, reqs: list[dict]) -> dict:
    """User edits. Changed requirements lose their check and verdict so they get re-verified."""
    p = store.load(pid)
    old = {r["id"]: r for r in p["requirements"]}
    out = []
    for i, r in enumerate(reqs, 1):
        r = dict(r)
        r["acceptance_criteria"] = normalize_criteria(r.get("acceptance_criteria"))
        r.setdefault("id", f"REQ-{i}")
        if not r["id"]:
            r["id"] = f"REQ-{i}"
        prev = old.get(r["id"])
        same = prev and all(prev.get(k) == r.get(k) for k in ("title", "description", "acceptance_criteria", "verification"))
        if same:
            r = {**prev, "priority": r.get("priority", prev.get("priority"))}
        else:
            r = _fresh_req({**{"description": "", "verification": "automated", "priority": "must"}, **r})
        out.append(r)
    # ensure unique ids
    seen = set()
    n = len(out)
    for r in out:
        while r["id"] in seen:
            n += 1
            r["id"] = f"REQ-{n}"
        seen.add(r["id"])
    p["requirements"] = out
    store.save(p)
    return p


# --------------------------------------------------------------------------- 2. plan
PLAN_SYSTEM = """You are a pragmatic software architect. Produce an implementation plan for the requirements.

The plan has a CONTRACT: the exact file layout, entry points, public functions/classes/CLI commands/HTTP
endpoints with signatures, data formats, and how to run the software. Independent testers will write
acceptance tests against this contract BEFORE the code exists, so it must be precise.

The code runs inside a Linux container (Debian, python3, node/npm, git, build-essential available; you can
install more packages with pip/npm/apt-get in setup_command). Choose a stack that fits the requirements
(prefer what the user asked for).

Tasks are small, ordered steps (5-12 tasks). Each task lists the requirement ids it serves.
setup_command installs all dependencies (including test frameworks) idempotently; it is re-run before every
verification round.

Reply with ONLY JSON:
{"stack":"...","setup_command":"...","contract":"...multi-line contract...",
 "tasks":[{"id":"T1","title":"...","details":"...","requirements":["REQ-1"]}]}"""


def _validate_plan(d):
    assert isinstance(d, dict), "must be an object"
    assert d.get("contract") and d.get("tasks"), "need 'contract' and 'tasks'"
    for i, t in enumerate(d["tasks"], 1):
        assert t.get("title"), f"task {i} needs a title"
        t["id"] = f"T{i}"
        t.setdefault("details", "")
        t.setdefault("requirements", [])
        t["done"] = False
    d.setdefault("stack", "")
    d.setdefault("setup_command", "")


def _make_plan(pid, stop_ev):
    p = store.load(pid)
    _phase(pid, "planning", "Planning architecture and contract")
    user = (f"Project: {p['name']}\n\n{p['description']}\n\nRequirements:\n{_all_reqs(p)}{_notes(p)}"
            f"{store.knowledge_context(pid)}")
    tree = ToolBox(store.workspace(pid), "reviewer", ["list_files"]).t_list_files(".", 3)
    user += f"\n\nExisting files in the repository (build on them if present):\n{tree}"
    plan = llm.ask_json(PLAN_SYSTEM, user, _validate_plan, meter={"pid": pid, "role": "planning"})
    store.update(pid, plan=plan, plan_reqs=[r["id"] for r in p["requirements"]])
    store.emit(pid, "plan", f"Plan: {plan['stack']} — {len(plan['tasks'])} tasks")
    store.git_commit(pid, "plan + contract")


# --------------------------------------------------------------------------- 3. acceptance checks
VERIFIER_SYSTEM = f"""You are an independent QA engineer. You write ACCEPTANCE TESTS that decide whether a
requirement is truly met. The builder cannot change your files, and cannot game them.

You NEVER write implementation code. The implementation usually does NOT exist yet (src/ may be empty): that is
expected, a separate builder agent writes it later to make your tests pass. Do not create, stub or fix it, and do
not look for it beyond reading what already exists. Your tests are SUPPOSED to fail right now.

Rules:
- Put all files under `{PROTECTED}/acceptance/`. You cannot write anywhere else.
- Test the observable behaviour from the acceptance criteria, through the public contract (CLI, API,
  functions, files). Do not test implementation details that the contract does not fix.
- Cover every acceptance criterion, including edge and error cases. No trivial or always-passing tests.
- Write the tests in the PROJECT'S OWN language and test framework from the plan/guidance (e.g. a JavaScript
  project gets `node --test` tests, a Python project gets pytest). Never switch languages just to test.
- The check command runs from the workspace root and must exit 0 only when ALL criteria pass. Use one
  test file per requirement, e.g. `node --test {PROTECTED}/acceptance/req_3.test.mjs` or
  `python3 -m pytest -q {PROTECTED}/acceptance/test_req_3.py`.
- Make sure the test file itself is valid: run it once. A failure because the implementation is missing
  (module not found, ImportError, missing file) is CORRECT at this stage. A syntax error in your test is not.
- Steps: write the test file under {PROTECTED}/acceptance/ -> run it once -> register_check -> finish."""


def _write_check(pid, stop_ev, req, extra=""):
    p = store.load(pid)
    ws = store.workspace(pid)
    registered = {}

    def register_check(req_id, command, description=""):
        if req_id != req["id"]:
            return f"error: you are working on {req['id']} only"
        registered.update(command=command, description=description)
        return f"check registered for {req_id}: {command}"

    tb = ToolBox(ws, "verifier", ["list_files", "read_file", "write_file", "edit_file", "search", "run_command",
                                  "register_check", "finish"], hooks={"register_check": register_check})
    task = (f"Project: {p['name']}\nStack: {p['plan']['stack']}\nSetup command: {p['plan']['setup_command']}\n\n"
            f"CONTRACT:\n{p['plan']['contract']}\n\nWrite the acceptance check for this requirement:\n\n"
            f"{_req_brief(req)}{extra}{store.knowledge_context(pid)}{_notes(p)}\n\n"
            f"REMINDER: write ONLY the test under {PROTECTED}/acceptance/ (never implementation code; it is expected "
            f"to be missing), run it once, register_check for {req['id']}, then finish.")
    res = run_agent(pid, f"verifier:{req['id']}", VERIFIER_SYSTEM, task, tb,
                    should_stop=stop_ev.is_set, meter=_meter(p))
    if stop_ev.is_set():
        raise _Stopped()
    if not registered:
        store.emit(pid, "warn", f"{req['id']}: verifier registered no check ({res['result'][:200]}); "
                                f"it will be judged by review only")
        return None
    return registered


def _ensure_checks(pid, stop_ev):
    p = store.load(pid)
    todo = [r for r in p["requirements"] if r["verification"] == "automated" and not r.get("check")]
    if not todo:
        return
    _phase(pid, "testing", f"Writing locked acceptance checks for {len(todo)} requirement(s)")
    setup = p["plan"].get("setup_command")
    if setup:
        code, out = run_shell(setup, store.workspace(pid), 900)
        store.emit(pid, "setup", f"setup exit {code}\n{out[-1500:]}")
    for req in todo:
        store.update(pid, phase_detail=f"Writing acceptance check for {req['id']}")
        chk = _write_check(pid, stop_ev, req)
        _set_req(pid, req["id"], check=chk or {"command": "", "description": "no automated check"})
    store.git_commit(pid, "acceptance checks")


def _set_req(pid, rid, **fields):
    p = store.load(pid)
    for r in p["requirements"]:
        if r["id"] == rid:
            r.update(fields)
    store.save(p)


# --------------------------------------------------------------------------- 4. build / fix
BUILDER_SYSTEM = f"""You are a senior software engineer working autonomously in a project workspace.

Work method (follow strictly):
1. Look before you change: list_files / read_file the relevant code.
2. Make small, complete changes. Write real, working code: no placeholders, TODOs, or stubs.
3. Follow the CONTRACT exactly (names, paths, signatures, commands). Acceptance tests depend on it.
4. Run the code and the relevant acceptance check command after every meaningful change. Read failures
   carefully, fix the root cause, re-run. Do not claim success without seeing it pass.
5. `{PROTECTED}/` holds locked acceptance tests: read them to understand expectations, never try to edit
   them or special-case them. If a check truly contradicts the requirement, call dispute_check.
6. Keep a README.md with how to install, run and test the project.
7. When done, call finish with a short summary of what changed and the check results you saw."""


def _builder_toolbox(pid):
    disputes = []

    def dispute_check(req_id, reason):
        disputes.append({"req_id": req_id, "reason": reason})
        return "dispute recorded; an independent verifier will review the check after your turn. Continue."

    tb = ToolBox(store.workspace(pid), "builder",
                 ["list_files", "read_file", "write_file", "edit_file", "search", "run_command", "dispute_check",
                  "finish"], hooks={"dispute_check": dispute_check})
    return tb, disputes


def _checks_summary(p):
    lines = [f"- {r['id']}: `{r['check']['command']}`" for r in p["requirements"] if (r.get("check") or {}).get("command")]
    return "\n".join(lines) or "(none)"


def _builder_context(p, focus: list[str] | None = None):
    """Full text for the requirements this task serves; one-line titles for the rest (they are still verified)."""
    tree = ToolBox(store.workspace(p["id"]), "reviewer", ["list_files"]).t_list_files(".", 2)
    focus = set(focus or [])
    if focus:
        full = "\n\n".join(_req_brief(r) for r in p["requirements"] if r["id"] in focus)
        others = "\n".join(f"- {r['id']}: {r['title']}" for r in p["requirements"] if r["id"] not in focus)
        reqs = f"REQUIREMENTS FOR THIS TASK:\n{full}\n\nOTHER REQUIREMENTS (do not break them):\n{others or '-'}"
    else:
        reqs = f"ALL REQUIREMENTS:\n{_all_reqs(p)}"
    checks = [f"- {r['id']}: `{r['check']['command']}`" for r in p["requirements"]
              if (r.get("check") or {}).get("command") and (not focus or r["id"] in focus)]
    return (f"Project: {p['name']}\n{p['description']}\n\nStack: {p['plan']['stack']}\n"
            f"Setup command: {p['plan']['setup_command']}\n\nCONTRACT:\n{p['plan']['contract']}\n\n"
            f"{reqs}\n\nACCEPTANCE CHECK COMMANDS:\n{chr(10).join(checks) or '(none for this task)'}\n\n"
            f"CURRENT FILES:\n{tree}{store.knowledge_context(p['id'])}{_notes(p)}")


def _run_builder(pid, stop_ev, role, instruction, focus: list[str] | None = None):
    p = store.load(pid)
    tb, disputes = _builder_toolbox(pid)
    task = f"{_builder_context(p, focus)}\n\n=== YOUR TASK ===\n{instruction}"
    res = run_agent(pid, role, BUILDER_SYSTEM, task, tb, should_stop=stop_ev.is_set, meter=_meter(p), lean=True)
    if stop_ev.is_set():
        raise _Stopped()
    store.emit(pid, "summary", res["result"][:3000], role=role)
    store.git_commit(pid, f"{role}: {res['result'][:60]}")
    if disputes:
        _resolve_disputes(pid, stop_ev, disputes)
    return res


def _initial_build(pid, stop_ev):
    p = store.load(pid)
    for t in p["plan"]["tasks"]:
        if t.get("done"):
            continue
        _phase(pid, "building", f"Building {t['id']}: {t['title']}")
        _run_builder(pid, stop_ev, f"builder:{t['id']}",
                     f"{t['id']}: {t['title']}\n{t['details']}\nServes: {', '.join(t['requirements'])}",
                     focus=t["requirements"])
        p = store.load(pid)
        for tt in p["plan"]["tasks"]:
            if tt["id"] == t["id"]:
                tt["done"] = True
        store.save(p)
    store.update(pid, built=True)


def _resolve_disputes(pid, stop_ev, disputes):
    p = store.load(pid)
    reqs = {r["id"]: r for r in p["requirements"]}
    for d in disputes:
        req = reqs.get(d["req_id"])
        if not req:
            continue
        store.emit(pid, "dispute", f"{req['id']}: check disputed: {d['reason']}")
        extra = (f"\n\nThe builder disputes the existing check ({(req.get('check') or {}).get('command')}):\n"
                 f"\"{d['reason']}\"\n\nRe-read the requirement and contract. If the check is wrong, fix it and "
                 f"register it again. If the check is right, do NOT weaken it: call finish explaining why, so the "
                 f"builder can fix the code instead.")
        chk = _write_check(pid, stop_ev, req, extra)
        if chk and chk != req.get("check"):
            _set_req(pid, req["id"], check=chk, fail_streak=0, passed_review=False)
            store.emit(pid, "dispute", f"{req['id']}: check revised by verifier")
    store.git_commit(pid, "dispute review")


# --------------------------------------------------------------------------- 5. verify
REVIEWER_SYSTEM = """You are a strict, independent reviewer. Decide whether ONE requirement is fully met by
the code in the workspace. You are read-only.

- Read the relevant code and run it / its tests yourself where useful.
- Every acceptance criterion must be satisfied for a pass. Missing edge cases, stubs, hard-coded outputs
  that only satisfy the tests, or behaviour that contradicts the requirement are failures.
- If it fails, give the builder precise, actionable fix instructions (file, function, what to change).
- If the automated check looks invalid (tests something the requirement does not ask for), say so with
  check_is_wrong=true.
- Finish by calling submit_verdict."""


def _review(pid, stop_ev, req, check_out):
    p = store.load(pid)
    tb = ToolBox(store.workspace(pid), "reviewer",
                 ["list_files", "read_file", "search", "run_command", "submit_verdict"])
    task = (f"Project: {p['name']}\nCONTRACT:\n{p['plan']['contract']}\n\nREQUIREMENT UNDER REVIEW:\n"
            f"{_req_brief(req)}\n\nAutomated check result:\n{check_out or '(no automated check)'}"
            f"{store.knowledge_context(pid)}{_notes(p)}")
    res = run_agent(pid, f"reviewer:{req['id']}", REVIEWER_SYSTEM, task, tb,
                    should_stop=stop_ev.is_set, terminal="submit_verdict", max_steps=30, meter=_meter(p))
    if stop_ev.is_set():
        raise _Stopped()
    if res["tool"] == "submit_verdict":
        return json.loads(res["result"])
    return {"passed": False, "evidence": f"reviewer did not reach a verdict: {res['result'][:300]}",
            "fix_instructions": "", "check_is_wrong": False}


def _verify(pid, stop_ev) -> list[dict]:
    p = store.load(pid)
    ws = store.workspace(pid)
    _phase(pid, "verifying", f"Iteration {p['iteration']}: verifying {len(p['requirements'])} requirements")
    setup = p["plan"].get("setup_command")
    if setup:
        code, out = run_shell(setup, ws, 900)
        store.emit(pid, "setup", f"setup exit {code}\n{out[-1500:]}")
    results = []
    for req in p["requirements"]:
        if stop_ev.is_set():
            raise _Stopped()
        store.update(pid, phase_detail=f"Iteration {p['iteration']}: verifying {req['id']}")
        cmd = (req.get("check") or {}).get("command")
        check = None
        if cmd:
            code, out = run_shell(cmd, ws, config.COMMAND_TIMEOUT)
            check = {"exit": code, "passed": code == 0, "output": out[-4000:]}
            store.emit(pid, "check", f"{req['id']} check {'PASS' if code == 0 else 'FAIL'} (exit {code})",
                       req=req["id"], passed=code == 0)
        verdict = None
        streak = (req.get("fail_streak", 0) + 1) if (check and not check["passed"]) else 0
        if check and not check["passed"] and streak < 2:
            # Deterministic failure: the test output is the feedback. No need to spend a review.
            passed = False
        elif req.get("passed_review") and check and check["passed"]:
            # Reviewed before and the check still passes: no regression, keep the verdict.
            passed = True
            verdict = (req.get("result") or {}).get("verdict")
        else:
            # Also reached when a check keeps failing: the reviewer then judges whether the CHECK is wrong.
            check_txt = f"command: {cmd}\nexit {check['exit']}\n{check['output'][-2500:]}" if check else ""
            if streak >= 2:
                check_txt += (f"\n\nNOTE: this check has failed {streak} verification rounds in a row despite fixes. "
                              f"Read the check script itself critically: if it cannot pass for a correct "
                              f"implementation, set check_is_wrong=true.")
            verdict = _review(pid, stop_ev, req, check_txt)
            passed = bool(verdict["passed"]) and (check is None or check["passed"])
            store.emit(pid, "verdict", f"{req['id']} review {'PASS' if verdict['passed'] else 'FAIL'}: "
                                       f"{verdict['evidence'][:400]}", req=req["id"], passed=passed)
        result = {"passed": passed, "check": check, "verdict": verdict, "iteration": p["iteration"]}
        _set_req(pid, req["id"], result=result, fail_streak=streak,
                 passed_review=bool(passed and verdict and verdict.get("passed")))
        results.append({"id": req["id"], **result})
    p = store.load(pid)
    p["history"].append({"iteration": p["iteration"], "passed": [r["id"] for r in results if r["passed"]],
                         "failed": [r["id"] for r in results if not r["passed"]]})
    store.save(p)
    _write_report(pid)
    return results


def _write_report(pid):
    from . import usage
    p = store.load(pid)
    u = usage.summary(pid)
    lines = [f"# Verification report — {p['name']}", "",
             f"Iteration {p['iteration']} · status **{p['status']}**", "",
             "| Req | Title | Check | Review | Result |", "|---|---|---|---|---|"]
    for r in p["requirements"]:
        res = r.get("result") or {}
        chk = res.get("check")
        v = res.get("verdict")
        chk_txt = "—" if not chk else ("pass" if chk["passed"] else f"fail (exit {chk['exit']})")
        lines.append(f"| {r['id']} | {r['title']} | {chk_txt} | "
                     f"{'—' if not v else ('pass' if v.get('passed') else 'fail')} | "
                     f"{'✅' if res.get('passed') else ('❌' if res else '⏳')} |")
    lines += ["", "## History", ""]
    lines += [f"- iteration {h['iteration']}: {len(h['passed'])} passed, failing: {', '.join(h['failed']) or 'none'}"
              for h in p["history"]]
    t = u["total"]

    def num(n):  # 533'848
        return f"{n:,}".replace(",", "'")

    lines += ["", "## Token usage", "",
              f"{t['calls']} LLM calls · {num(t['prompt'])} prompt + {num(t['completion'])} completion tokens · "
              f"{t['ms'] / 60000:.1f} min · est. cost {t['cost']['total']} {u['currency']}", ""]
    (store.lsdir(pid) / "REPORT.md").write_text("\n".join(lines) + "\n")


def _fix_instruction(req, r, stalled):
    parts = [f"Requirement {req['id']} FAILS verification. Make it pass without breaking other requirements.",
             "", _req_brief(req)]
    chk = r.get("check")
    if chk:
        parts += ["", f"Acceptance check `{req['check']['command']}` exit {chk['exit']}. Output (tail):",
                  chk["output"][-3000:]]
    v = r.get("verdict")
    if v:
        parts += ["", f"Reviewer evidence: {v.get('evidence', '')}", f"Reviewer fix instructions: {v.get('fix_instructions', '')}"]
    if stalled:
        parts += ["", "WARNING: previous fix attempts did not improve the results. Step back: re-read the "
                      "requirement, the check and the code from scratch, find the real root cause, and consider a "
                      "different approach instead of patching symptoms."]
    parts += ["", f"Re-run `{req['check']['command']}` to confirm it passes before you finish."
              if (req.get("check") or {}).get("command") else ""]
    return "\n".join(parts)


# --------------------------------------------------------------------------- the loop
def start_build(pid: str):
    from . import chat
    if chat._running:
        raise RuntimeError("a chat session is still answering; wait or stop it first")
    p = store.load(pid)
    if not p["requirements"]:
        raise RuntimeError("no requirements yet")
    budget = p["iteration"] + config.MAX_ITERATIONS
    store.update(pid, max_iterations=budget)
    _launch(pid, _pipeline)


def replan(pid: str):
    if is_running(pid):
        raise RuntimeError("stop the running job first")
    p = store.load(pid)
    p["plan"] = None
    p["built"] = False
    for r in p["requirements"]:
        r["check"] = None
        r["result"] = None
        r["passed_review"] = False
    store.save(p)


def _pipeline(pid, stop_ev):
    p = store.load(pid)
    if not p.get("plan"):
        _make_plan(pid, stop_ev)
    _ensure_checks(pid, stop_ev)
    if not store.load(pid).get("built"):
        _initial_build(pid, stop_ev)

    best = -1
    no_progress = 0
    while True:
        results = _verify(pid, stop_ev)
        p = store.load(pid)
        n_pass = sum(r["passed"] for r in results)
        failing = [r for r in results if not r["passed"]]
        store.emit(pid, "iteration", f"Iteration {p['iteration']}: {n_pass}/{len(results)} requirements met",
                   passed=n_pass, total=len(results))
        if not failing:
            store.git_commit(pid, f"all {len(results)} requirements verified")
            _phase(pid, "done", f"All {len(results)} requirements verified in iteration {p['iteration']}")
            _write_report(pid)
            store.git_commit(pid, "verification report")
            return
        if n_pass > best:
            best, no_progress = n_pass, 0
        else:
            no_progress += 1
        if p["iteration"] >= (p.get("max_iterations") or config.MAX_ITERATIONS):
            _phase(pid, "needs_attention",
                   f"{len(failing)} requirement(s) still failing after {p['iteration']} iterations. "
                   f"Edit requirements, add guidance, or continue the loop.")
            _write_report(pid)
            store.git_commit(pid, "verification report")
            return

        # Feed back: invalid checks go to the verifier, everything else to the builder.
        p = store.update(pid, iteration=p["iteration"] + 1)
        reqs = {r["id"]: r for r in p["requirements"]}
        for r in failing:
            v = r.get("verdict") or {}
            if v.get("check_is_wrong"):
                _resolve_disputes(pid, stop_ev, [{"req_id": r["id"], "reason": "Reviewer: " + v.get("evidence", "")}])
        p = store.load(pid)
        reqs = {r["id"]: r for r in p["requirements"]}
        for r in failing:
            _phase(pid, "building", f"Iteration {p['iteration']}: fixing {r['id']}")
            _run_builder(pid, stop_ev, f"fixer:{r['id']}", _fix_instruction(reqs[r["id"]], r, no_progress >= 1),
                         focus=[r["id"]])
