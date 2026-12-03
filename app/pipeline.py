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
import time
import traceback

from . import (branches, changes, clarify, config, discovery, environment, github, guidance, lifecycle, llm,
               mockups, notes, phases, quality, screenshots, sprints, stories, store, structure, tickets)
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
            store.update(pid, orch=None)
            store.update(pid, status="stopped", phase_detail="stopped by user")
            store.emit(pid, "phase", "Stopped by user")
        except Exception as e:  # noqa: BLE001
            store.update(pid, status="error", phase_detail=str(e), orch=None)
            store.emit(pid, "error", f"{e}\n{traceback.format_exc()[-2000:]}")

    def run():
        wrapper()
        if store.load(pid).get("orch"):
            store.update(pid, orch=None)  # not running: the UI shows the status instead

    t = threading.Thread(target=run, daemon=True)
    _threads[pid] = t
    t.start()


class _Stopped(Exception):
    pass


STEPS = ("thinker", "realist", "architect", "sprint_planning", "write_tests", "setup", "unit_tests", "acceptance_tests",
         "static_analysis", "run_app", "review", "worker", "fixer", "dispute", "merge")


def _step(pid, step: str, detail: str) -> None:
    """The orchestrator's current step (what the UI shows as its state) and the human-readable detail."""
    store.update(pid, orch={"step": step, "detail": detail, "since": round(time.time(), 1)}, phase_detail=detail)


def _phase(pid, status, detail):
    store.update(pid, status=status, phase_detail=detail)
    store.emit(pid, "phase", detail, status=status)


def _req_brief(r: dict) -> str:
    crit = "\n".join(f"    - {c}" for c in r.get("acceptance_criteria", []))
    extra = "\n".join(x for x in (stories.requirement_lines(r), clarify.story_lines(r)) if x)
    tag = r.get("priority", "must") + (", non-functional" if r.get("kind") == "non_functional" else "")
    return (f"{r['id']} [{tag}] {r['title']}\n  {r.get('description', '')}\n"
            f"{extra + chr(10) if extra else ''}  Acceptance criteria:\n{crit}")


def _all_stories(p) -> str:
    return "\n\n".join(stories.brief(s) for s in p.get("stories") or [])


def _all_reqs(p) -> str:
    return "\n\n".join(_req_brief(r) for r in p["requirements"])


def _meter(p) -> dict:
    return {"iteration": p.get("iteration", 0)}


def _notes(p) -> str:
    if not p.get("notes"):
        return ""
    return "\n\nGuidance from the user (always follow):\n" + "\n".join(f"- {n}" for n in p["notes"])


# --------------------------------------------------------------------------- 1. requirements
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
    """Thinker (product concept, when missing) + Realist (user stories)."""
    _launch(pid, discovery.draft)


def refine_requirements(pid: str):
    """Realist again over the current concept and stories."""
    def run(pid, stop_ev):
        _phase(pid, "requirements", "Realist: refining the user stories")
        _step(pid, "realist", "Realist: refining the user stories")
        reqs = discovery.realize(pid)
        store.update(pid, status="draft", phase_detail=f"{len(reqs)} user stories refined.")
    _launch(pid, run)


def _fresh_req(r):
    return {**{k: r[k] for k in ("id", "title", "description", "acceptance_criteria", "verification", "priority")},
            "kind": stories.kind(r.get("kind")), "check": None, "result": None, "passed_review": False, "fail_streak": 0}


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
    out, changed = [], []
    for i, r in enumerate(reqs, 1):
        r = dict(r)
        r["acceptance_criteria"] = normalize_criteria(r.get("acceptance_criteria"))
        r.setdefault("id", f"REQ-{i}")
        if not r["id"]:
            r["id"] = f"REQ-{i}"
        prev = old.get(r["id"])
        same = prev and all((prev.get(k) or None) == (r.get(k) or None)  # missing and empty count as the same
                            for k in ("title", "description", "acceptance_criteria", "verification"))
        if same:  # the check stays valid; priority and kind may still change
            r = {**prev, **{k: r[k] for k in ("priority", "kind") if k in r}}
        else:
            r = _fresh_req({**{"description": "", "verification": "automated", "priority": "must"}, **r})
            changed.append(r["id"])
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
    stories.evaluate(p, config.STORY_SCORING, config.STORY_MIN_CLARITY)
    if changed and lifecycle.STAGES.index(lifecycle.stage(p)) > lifecycle.STAGES.index("requirements"):
        lifecycle.set_stage(p, "requirements", f"requirements changed: {', '.join(changed)}", "user")
    store.save(p)
    return p


def set_stories(pid: str, items: list[dict]) -> dict:
    """User edits of the user stories (the planning layer; no acceptance test hangs on a story)."""
    p = store.load(pid)
    old = {s["id"]: s for s in p.get("stories") or []}
    out: list[dict] = []
    seen: set[str] = set()
    for st in items:
        st = {k: v for k, v in dict(st).items() if k not in stories.DERIVED}
        if not st.get("id") or st["id"] in seen:
            st["id"] = stories.next_id([*out, *old.values()], "US")
        seen.add(st["id"])
        out.append(st)
    keys = ("story", "requirements")  # what the plan depends on
    changed = [s["id"] for s in out
               if s["id"] not in old or any(s.get(k) != old[s["id"]].get(k) for k in keys)]
    p["stories"] = out
    stories.evaluate(p, config.STORY_SCORING, config.STORY_MIN_CLARITY)
    if changed and lifecycle.STAGES.index(lifecycle.stage(p)) > lifecycle.STAGES.index("requirements"):
        lifecycle.set_stage(p, "requirements", f"user stories changed: {', '.join(changed)}", "user")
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

Tasks are small, ordered steps (as many as the work needs). Each task lists the requirement ids it serves.
setup_command installs all dependencies (including test frameworks, coverage and dev tools) idempotently; it is
re-run before every verification round.

Testing and running are SEPARATE:
- test.command runs the project's own unit/integration tests from the workspace root (e.g. `python3 -m pytest -q
  tests`, `npm test`). Not the acceptance tests: those are written separately.
- run.start starts the app in the background-able foreground form (e.g. `uvicorn app.main:app --port 8000`); leave
  it empty for a library or CLI. run.ready is a command that exits 0 once the app is ready (e.g. `curl -sf
  localhost:8000/health`). run.smoke exercises the main path once (for a CLI: run it directly).
- structure.preset names the layout preset you follow; structure.layout lists every file and directory (ending
  in /) the project will have, including tests, README and config files. It is checked against the structure
  rules before the plan is accepted.

Reply with ONLY JSON:
{"stack":"...","setup_command":"...",
 "test":{"command":"..."},
 "run":{"start":"...","ready":"...","smoke":"..."},
 "structure":{"preset":"...","layout":["README.md","src/pkg/","src/pkg/core.py","tests/unit/test_core.py"]},
 "contract":"...multi-line contract...",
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
    d["test"] = {"command": str((d.get("test") or {}).get("command") or "")}
    run = d.get("run") or {}
    d["run"] = {k: str(run.get(k) or "") for k in ("start", "ready", "smoke")}
    st = d.get("structure") or {}
    d["structure"] = {"preset": str(st.get("preset") or ""),
                      "layout": [str(x) for x in (st.get("layout") or []) if isinstance(x, (str, int))]}


def _make_plan(pid, stop_ev):
    p = store.load(pid)
    _phase(pid, "planning", "Planning architecture and contract")
    _step(pid, "architect", "Architect: planning architecture, contract and sprints")
    user = (f"Project: {p['name']}\n\n{p['description']}\n\nUser stories:\n{_all_stories(p) or '(none)'}"
            f"\n\nRequirements:\n{_all_reqs(p)}{_notes(p)}"
            f"{notes.context(pid)}{mockups.context(pid)}{guidance.prompt(p, 'planner')}")
    tree = ToolBox(store.workspace(pid), "reviewer", ["list_files"]).t_list_files(".", 3)
    user += f"\n\nExisting files in the repository (build on them if present):\n{tree}"
    if p.get("plan_feedback"):
        user += f"\n\nTHE USER REJECTED THE PREVIOUS ARCHITECTURE. Their feedback (follow it):\n{p['plan_feedback']}"
    in_sprints = config.BUILD_MODE == "sprints"
    system = PLAN_SYSTEM + (sprints.PLAN_PROMPT if in_sprints else "")
    plan, feedback = None, ""
    for attempt in range(3):
        plan = llm.ask_json(system, user + feedback, _validate_plan, meter={"pid": pid, "role": "planning"})
        violations = _plan_violations(p, plan)
        if not violations:
            break
        store.emit(pid, "warn", f"Plan breaks {len(violations)} structure rule(s)"
                                f"{'; asking the planner again' if attempt < 2 else '; continuing anyway'}:\n"
                                f"{structure.format_findings(violations, 15)}")
        feedback = (f"\n\nYOUR PREVIOUS PLAN BROKE THESE STRUCTURE RULES. Produce the whole plan again and fix the "
                    f"layout and contract:\n{structure.format_findings(violations, 40)}")
    if in_sprints:
        sprints.normalize(plan, [r["id"] for r in p["requirements"]], p.get("stories") or [])
    else:
        plan.pop("sprints", None)
    p = store.load(pid)
    p.update(plan=plan, plan_reqs=[r["id"] for r in p["requirements"]], plan_feedback="")
    lifecycle.set_stage(p, "planning", f"architect planned {len(plan['tasks'])} tasks", "planner")
    store.save(p)
    store.emit(pid, "plan", f"Plan: {plan['stack']} — {len(plan['tasks'])} tasks"
               + (f" in {len(plan['sprints'])} sprints:\n{sprints.summary(plan)}" if in_sprints else ""))
    store.git_commit(pid, "plan + contract")


def _plan_violations(p, plan) -> list[dict]:
    """Structure rules the planned layout breaks. Gate 'off' = no check; layout missing = nothing to check."""
    g = guidance.effective(p)
    if not guidance.gate_active(g, "STRUCTURE_GATE") or not plan["structure"]["layout"]:
        return []
    return structure.validate_layout(plan["structure"]["layout"], guidance.rules({**p, "plan": plan}, g))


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
            f"{_req_brief(req)}{extra}{notes.context(pid)}{_notes(p)}\n\n"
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


def _ensure_checks(pid, stop_ev, only: set[str] | None = None):
    """Write the missing acceptance checks (only for the requirements in `only`, when given)."""
    p = store.load(pid)
    todo = [r for r in p["requirements"] if r["verification"] == "automated" and not r.get("check")
            and (only is None or r["id"] in only)]
    if not todo:
        return
    _phase(pid, "testing", f"Writing locked acceptance checks for {len(todo)} requirement(s)")
    setup = p["plan"].get("setup_command")
    if setup:
        _step(pid, "setup", f"Setup: `{setup[:80]}`")
        code, out = run_shell(setup, store.workspace(pid), 900)
        store.emit(pid, "setup", f"setup exit {code}\n{out[-1500:]}")
    for req in todo:
        _step(pid, "write_tests", f"QA: writing the acceptance test for {req['id']}")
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
2. Make small, complete changes. Write real, working code: no placeholders, TODOs, or stubs (only an
   architecture sprint may leave clearly marked "not implemented yet" stubs for features of later sprints).
3. Follow the CONTRACT exactly (names, paths, signatures, commands). Acceptance tests depend on it.
4. TEST and RUN are separate steps:
   - TEST: run_tests runs the project's own unit tests; run the relevant acceptance check command with
     run_command. Read failures carefully, fix the root cause, re-run. Do not claim success without seeing it pass.
   - RUN: run_app starts the app in the background, waits until it is ready, runs the smoke command and always
     stops it. Use it after changes a user would notice. Never start servers with run_command.
   - QUALITY: run_quality checks structure rules, lint, types, complexity and the other quality goals.
5. `{PROTECTED}/` holds locked acceptance tests: read them to understand expectations, never try to edit
   them or special-case them. If a check truly contradicts the requirement, call dispute_check.
6. Keep a README.md with how to install, run and test the project.
7. Missing information: never silently guess on something that matters. Call ask_clarification, with the
   assumption you continue on, or without one when you cannot go on (then finish). Do not change approved
   requirements, and do not touch unrelated functionality.
   Your ticket may carry COMMENTS from the user or teammates: answer the ones addressed to you with comment_ticket
   (what you did about it, or why not), and leave a comment for whoever works on the ticket after you.
8. When done, call finish with your report: summary, tests_run, test_results, known_limitations, open_issues.
   Compiling is not done: done means the relevant tests and checks pass."""


def _builder_toolbox(pid, role: str = "builder", ref: tuple[str, str] | None = None):
    """ref: what a clarification is about, ('ticket', id) or ('story', id)."""
    disputes = []

    def dispute_check(req_id, reason):
        disputes.append({"req_id": req_id, "reason": reason})
        return "dispute recorded; an independent verifier will review the check after your turn. Continue."

    def ask_clarification(question, assumption=""):
        if ref is None:
            return "noted, but there is no ticket or story to attach it to: state your assumption in finish"
        p = store.load(pid)
        c = clarify.ask(p, ref[0], ref[1], str(question), role, str(assumption or ""))
        store.save(p)
        store.emit(pid, "clarification", f"{c['id']} {ref[1]}: {c['question']}"
                   + (f" (assuming: {c['assumption']})" if c["assumption"] else " (waiting for the user)"))
        return (f"{c['id']} recorded; continue on your assumption." if c["assumption"] else
                f"{c['id']} sent to the user; this {ref[0]} waits for the answer. Call finish now.")

    def comment_ticket(text):
        if ref is None or ref[0] != "ticket":
            return "there is no ticket to comment on: put it in your finish report"
        p = store.load(pid)
        c = tickets.comment(p, ref[1], role, str(text))
        store.save(p)
        store.emit(pid, "comment", f"{ref[1]} · {role}: {c['text'][:300]}")
        return f"comment {c['id']} added to {ref[1]}"

    names = ["list_files", "read_file", "write_file", "edit_file", "search", "run_command", "run_tests",
             "run_app", "run_quality", "dispute_check", "ask_clarification", "finish"]
    if ref is not None and ref[0] == "ticket":
        names.insert(-1, "comment_ticket")
    tb = ToolBox(store.workspace(pid), "builder", names,
                 hooks={"dispute_check": dispute_check, "ask_clarification": ask_clarification,
                        "comment_ticket": comment_ticket, **phase_tool_hooks(pid)}, path_check=path_checker(pid))
    return tb, disputes


def phase_tool_hooks(pid: str) -> dict:
    """run_tests / run_app / run_quality for agents: the same phases the verify loop runs."""
    def run_tests(target: str = ""):
        p = store.load(pid)
        quality.write_configs(store.lsdir(pid), guidance.effective(p))
        r = phases.run_tests(store.workspace(pid), p.get("plan"), target=target, timeout=config.COMMAND_TIMEOUT)
        return phases.summary("tests", r) if r["skipped"] or r["passed"] else \
            f"tests: FAIL (`{r['command']}` exit {r['exit']})\n{r['output'][-config.TOOL_OUTPUT_LIMIT:]}"

    def run_app():
        p = store.load(pid)
        g = guidance.effective(p)
        r = phases.run_app(store.workspace(pid), (p.get("plan") or {}).get("run"), g["RUN_READY_TIMEOUT"],
                           g["RUN_SMOKE_TIMEOUT"])
        if r["skipped"] or not r["passed"]:
            return phases.summary("run", r)
        return f"run: PASS: {r['detail']}\nsmoke output:\n{r['output'][-2000:]}"

    def run_quality():
        p = store.load(pid)
        res = quality.analyze(store.workspace(pid), store.lsdir(pid), p,
                              tests=None, make_baseline=False)
        return quality.summary(res, 40) + "\n(coverage is measured in verification rounds, not here)"

    return {"run_tests": run_tests, "run_app": run_app, "run_quality": run_quality}


def path_checker(pid: str):
    """Warn (not block) when the builder writes a file that breaks a structure rule."""
    def check(rel: str) -> str:
        p = store.load(pid)
        g = guidance.effective(p)
        if not guidance.gate_active(g, "STRUCTURE_GATE"):
            return ""
        hits = structure.check_path(rel, guidance.rules(p, g))
        return ("\nWARNING: this path breaks the structure rules:\n" + structure.format_findings(hits)) if hits else ""
    return check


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
            f"Setup command: {p['plan']['setup_command']}\n{_commands(p['plan'])}\n\nCONTRACT:\n{p['plan']['contract']}\n\n"
            f"{reqs}\n\nACCEPTANCE CHECK COMMANDS:\n{chr(10).join(checks) or '(none for this task)'}\n\n"
            f"CURRENT FILES:\n{tree}{notes.context(p['id'])}{mockups.context(p['id'])}{_notes(p)}"
            f"{guidance.prompt(p, 'builder')}")


def _commands(plan: dict) -> str:
    t, r = plan.get("test") or {}, plan.get("run") or {}
    return (f"Unit test command (run_tests): {t.get('command') or '(none yet)'}\n"
            f"Run (run_app): start `{r.get('start') or '-'}` · ready `{r.get('ready') or '-'}` · "
            f"smoke `{r.get('smoke') or '-'}`")


def _run_builder(pid, stop_ev, role, instruction, focus: list[str] | None = None, squash: bool | None = None,
                 ref: tuple[str, str] | None = None):
    """One builder agent run, committed. squash: fold everything the agent committed into that one commit
    (default: for fix agents). The result carries the worker's report, with the files the commit changed."""
    lines = instruction.splitlines() or [""]
    ticket = next((ln[ln.index("TICKET ") + 7:] for ln in lines if "TICKET " in ln), "")  # "TKT-3 (bug): title"
    _step(pid, "fixer" if role.startswith("fixer:") else "worker",
          f"{'Fixer' if role.startswith('fixer:') else 'Worker'}: "
          f"{ticket[:140] if ticket else role.split(':', 1)[-1] + ': ' + lines[0][:120]}")
    p = store.load(pid)
    if ref is None and focus and len(focus) == 1:
        ref = ("story", focus[0])
    tb, disputes = _builder_toolbox(pid, role, ref)
    task = f"{_builder_context(p, focus)}\n\n=== YOUR TASK ===\n{instruction}"
    base = branches.head(store.workspace(pid))
    res = run_agent(pid, role, BUILDER_SYSTEM, task, tb, should_stop=stop_ev.is_set, meter=_meter(p), lean=True)
    if stop_ev.is_set():
        raise _Stopped()
    store.emit(pid, "summary", res["result"][:3000], role=role)
    if role.startswith("fixer:") if squash is None else squash:  # exactly one commit for this piece of work
        branches.squash_since(store.workspace(pid), base)
    store.git_commit(pid, f"{role}: {res['result'][:60]}")
    res["report"] = {**(tb.report or {"summary": res["result"][:2000]}),
                     "files_changed": [x for x in branches.changed_files(store.workspace(pid), base)
                                       if not x.startswith(PROTECTED + "/")]}  # not Loopsmith's bookkeeping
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
        _step(pid, "dispute", f"QA: reviewing the disputed acceptance test of {req['id']}")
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
- The test, run and static-analysis results of this round are given to you. A requirement whose behaviour is
  only reachable through the running app fails when the run phase failed.
- Structure and quality goals are gated separately. Mention clear violations of the guidance policies in your
  evidence, but judge pass/fail on the requirement.
- Outcomes: PASS = every acceptance criterion holds and no blocking issue remains. FAIL = a criterion is not met
  or a critical defect exists: give repro_steps and fix_instructions. NEEDS REVIEW (needs_review=true) = you cannot
  conclusively verify it for lack of information or environment: say what is missing. Never guess a PASS.
- You never modify the implementation; you report.
- Finish by calling submit_verdict."""


def _review(pid, stop_ev, req, check_out, round_info=""):
    p = store.load(pid)
    hooks = phase_tool_hooks(pid)
    tb = ToolBox(store.workspace(pid), "reviewer",
                 ["list_files", "read_file", "search", "run_command", "run_tests", "run_app", "submit_verdict"],
                 {k: hooks[k] for k in ("run_tests", "run_app")})
    task = (f"Project: {p['name']}\nCONTRACT:\n{p['plan']['contract']}\n\nREQUIREMENT UNDER REVIEW:\n"
            f"{_req_brief(req)}\n\nAutomated check result:\n{check_out or '(no automated check)'}"
            f"\n\nTHIS ROUND (test / run / static analysis):\n{round_info or '(not available)'}"
            f"{notes.context(pid)}{_notes(p)}{guidance.prompt(p, 'reviewer')}")
    res = run_agent(pid, f"reviewer:{req['id']}", REVIEWER_SYSTEM, task, tb,
                    should_stop=stop_ev.is_set, terminal="submit_verdict", max_steps=30, meter=_meter(p))
    if stop_ev.is_set():
        raise _Stopped()
    if res["tool"] == "submit_verdict":
        return json.loads(res["result"])
    return {"passed": False, "evidence": f"reviewer did not reach a verdict: {res['result'][:300]}",
            "fix_instructions": "", "check_is_wrong": False, "outcome": "FAIL", "missing": "", "repro_steps": []}


def _verify(pid, stop_ev, scope: set[str] | None = None, smoke_blocks: bool = True,
            label: str = "") -> tuple[list[dict], dict]:
    """One verification round, in separate phases:
         setup -> TEST (acceptance checks + unit tests) -> STATIC (structure + quality) -> RUN -> REVIEW
    `scope` limits the round to those requirements (a sprint); the gates always cover the whole project.
    Returns (per-requirement results, project-level gates)."""
    p = store.load(pid)
    reqs = [r for r in p["requirements"] if scope is None or r["id"] in scope]
    ws = store.workspace(pid)
    g = guidance.effective(p)
    _phase(pid, "verifying", f"Iteration {p['iteration']}: verifying {len(reqs)} requirements")
    setup = p["plan"].get("setup_command")
    if setup:
        _step(pid, "setup", f"Setup: `{setup[:80]}`")
        code, out = run_shell(setup, ws, 900)
        store.emit(pid, "setup", f"setup exit {code}\n{out[-1500:]}")
    quality.write_configs(store.lsdir(pid), g)

    # ---- TEST: locked acceptance checks, then the project's own unit tests (+ coverage)
    checks: dict[str, dict] = {}
    for req in reqs:
        if stop_ev.is_set():
            raise _Stopped()
        cmd = (req.get("check") or {}).get("command")
        if cmd:
            _step(pid, "acceptance_tests", f"Iteration {p['iteration']}: acceptance test of {req['id']}")
            code, out = run_shell(cmd, ws, config.COMMAND_TIMEOUT)
            checks[req["id"]] = {"exit": code, "passed": code == 0, "output": out[-4000:]}
            store.emit(pid, "check", f"{req['id']} check {'PASS' if code == 0 else 'FAIL'} (exit {code})",
                       req=req["id"], passed=code == 0)
    _step(pid, "unit_tests", f"Iteration {p['iteration']}: unit tests and coverage")
    tests = phases.run_tests(ws, p["plan"], timeout=900, coverage=True)
    store.emit(pid, "gate", phases.summary("tests", tests).split("\n")[0], gate="tests", passed=tests["passed"])

    # ---- STATIC: structure rules + quality goals (deterministic)
    if stop_ev.is_set():
        raise _Stopped()
    _step(pid, "static_analysis", f"Iteration {p['iteration']}: structure and quality analysis")
    analysis = quality.analyze(ws, store.lsdir(pid), p, tests=tests,
                               make_baseline=(p.get("repo") or {}).get("mode") == "clone")
    (store.project_dir(pid) / "quality.json").write_text(json.dumps(analysis))
    for key in ("structure", "quality"):
        if analysis[key]["passed"] is not None:
            store.emit(pid, "gate", f"{key}: {'PASS' if analysis[key]['passed'] else 'FAIL'} "
                                    f"({analysis[key]['new']} new findings, gate {analysis[key]['gate']})",
                       gate=key, passed=analysis[key]["passed"])

    # ---- RUN: start -> ready -> smoke -> stop
    run = None
    if g["RUN_IN_VERIFY"]:
        if stop_ev.is_set():
            raise _Stopped()
        _step(pid, "run_app", f"Iteration {p['iteration']}: start → ready → smoke → stop")
        run, shot = screenshots.run_app(pid, ws, p["plan"].get("run"), g["RUN_READY_TIMEOUT"],
                                        g["RUN_SMOKE_TIMEOUT"])
        note = run.pop("screenshot_note", "")
        if not smoke_blocks:
            run = smoke_not_blocking(run)
        store.emit(pid, "gate", phases.summary("run", run).split("\n")[0], gate="run", passed=run["passed"],
                   **({"screenshot": shot} if shot else {}), **({"screenshot_note": note} if note else {}))

    gates = {"tests": _slim_tests(tests), "run": run, "structure": _slim(analysis["structure"]),
             "quality": _slim(analysis["quality"]), "iteration": p["iteration"]}
    round_info = "\n".join([phases.summary("tests", tests), phases.summary("run", run) if run else "run: off",
                            quality.summary(analysis, 15)])

    # ---- REVIEW: per requirement
    results = []
    for req in reqs:
        if stop_ev.is_set():
            raise _Stopped()
        _step(pid, "review", f"Iteration {p['iteration']}: QA reviewing {req['id']}")
        cmd = (req.get("check") or {}).get("command")
        check = checks.get(req["id"])
        verdict = None
        streak = (req.get("fail_streak", 0) + 1) if (check and not check["passed"]) else 0
        if check and not check["passed"] and streak < 2:
            # Deterministic failure: the test output is the feedback. No need to spend a review.
            passed = False
        elif req.get("passed_review") and check and check["passed"]:
            # Reviewed before and the check still passes: no regression, keep the verdict.
            passed = True
            verdict = (req.get("result") or {}).get("verdict")
        elif (open_c := clarify.open_for(p, "story", req["id"])) is not None:
            # NEEDS REVIEW is waiting for the user's answer: no point in reviewing again.
            passed = False
            verdict = {"passed": False, "outcome": "NEEDS_REVIEW", "evidence": f"waiting for {open_c['id']}",
                       "missing": open_c["question"], "fix_instructions": "", "check_is_wrong": False,
                       "repro_steps": []}
        else:
            # Also reached when a check keeps failing: the reviewer then judges whether the CHECK is wrong.
            check_txt = f"command: {cmd}\nexit {check['exit']}\n{check['output'][-2500:]}" if check else ""
            if streak >= 2:
                check_txt += (f"\n\nNOTE: this check has failed {streak} verification rounds in a row despite fixes. "
                              f"Read the check script itself critically: if it cannot pass for a correct "
                              f"implementation, set check_is_wrong=true.")
            verdict = _review(pid, stop_ev, req, check_txt, round_info)
            passed = bool(verdict["passed"]) and (check is None or check["passed"])
            if verdict.get("outcome") == "NEEDS_REVIEW":
                _escalate(pid, req, verdict)
            store.emit(pid, "verdict", f"{req['id']} review {'PASS' if verdict['passed'] else 'FAIL'}: "
                                       f"{verdict['evidence'][:400]}", req=req["id"], passed=passed)
        result = {"passed": passed, "check": check, "verdict": verdict, "iteration": p["iteration"],
                  "outcome": _outcome(passed, check, verdict)}
        _qa_report(pid, req, result)
        _set_req(pid, req["id"], result=result, fail_streak=streak,
                 passed_review=bool(passed and verdict and verdict.get("passed")))
        results.append({"id": req["id"], **result})
    p = store.load(pid)
    p["gates"] = gates
    p["history"].append({"iteration": p["iteration"], "label": label or f"it {p['iteration']}",
                         "passed": [r["id"] for r in results if r["passed"]],
                         "failed": [r["id"] for r in results if not r["passed"]],
                         "gates": {k: (gates[k] or {}).get("passed") for k in GATES}})
    store.save(p)
    _write_report(pid)
    return results, gates


GATES = ("tests", "run", "structure", "quality")


def smoke_not_blocking(run: dict) -> dict:
    """During sprints the app must start and get ready; the smoke test exercises the main feature path, which only
    exists once the feature sprints are done. A failing smoke is reported to QA but does not block the sprint; the
    hardening loop enforces it."""
    if run.get("stage") != "smoke" or run.get("passed"):
        return run
    return {**run, "passed": True, "smoke_failed": True,
            "detail": f"{run['detail']} (not blocking during sprints: the smoke test needs later features)"}


def _outcome(passed: bool, check: dict | None, verdict: dict | None) -> str:
    if passed:
        return "PASS"
    if (verdict or {}).get("outcome") == "NEEDS_REVIEW" and (check is None or check["passed"]):
        return "NEEDS_REVIEW"
    return "FAIL"


def _escalate(pid, req, verdict) -> None:
    """QA could not verify a story: ask the user (once per open question)."""
    p = store.load(pid)
    c = clarify.ask(p, "story", req["id"], verdict.get("missing") or verdict.get("evidence") or "QA needs more "
                    "information to verify this story", f"reviewer:{req['id']}")
    store.save(p)
    store.emit(pid, "clarification", f"{c['id']} {req['id']} NEEDS REVIEW: {c['question'][:300]}")


def _qa_report(pid, req, result) -> None:
    """Per-story QA report, versioned in .loopsmith/qa/<id>.md."""
    chk, v = result.get("check"), result.get("verdict") or {}
    lines = [f"# QA report {req['id']}: {req['title']}", "", f"Outcome: **{result['outcome']}** "
             f"(iteration {result['iteration']})", ""]
    if chk:
        lines += ["## Acceptance check", "", f"`{(req.get('check') or {}).get('command', '')}` -> exit {chk['exit']}",
                  "", "```", chk["output"][-2000:], "```", ""]
    if v:
        lines += ["## Review", "", v.get("evidence", "")]
        if v.get("repro_steps"):
            lines += ["", "Steps to reproduce:", *[f"{i}. {s}" for i, s in enumerate(v["repro_steps"], 1)]]
        if v.get("fix_instructions"):
            lines += ["", f"Fix: {v['fix_instructions']}"]
        if v.get("missing"):
            lines += ["", f"Missing to verify: {v['missing']}"]
    d = store.lsdir(pid) / "qa"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{req['id']}.md").write_text("\n".join(lines) + "\n")


def _slim(x: dict) -> dict:
    """Gate result without the long findings list (that stays in data/projects/<id>/quality.json)."""
    return {k: v for k, v in x.items() if k != "findings"}


def _slim_tests(t: dict) -> dict:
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


def _gate_instruction(kind: str, gates: dict, stalled: bool, p: dict) -> str:
    head = {"tests": "The project's own unit tests FAIL verification (the test gate).",
            "run": "The app FAILS verification in the run phase (start -> ready -> smoke).",
            "structure": "The project FAILS verification on the structure gate: the layout breaks structure rules.",
            "quality": "The project FAILS verification on the quality gate: these quality goals are not met."}[kind]
    if kind in ("tests", "run"):
        body = phases.summary(kind, gates[kind])
        tail = ("Fix the code (not the tests), then call run_tests until they pass." if kind == "tests" else
                "Find out why with run_app and the log, fix it, then call run_app until it passes. If the plan's "
                "run commands themselves are wrong, say so in finish.")
    else:
        try:
            analysis = json.loads((store.project_dir(p["id"]) / "quality.json").read_text())
        except (OSError, json.JSONDecodeError):
            analysis = None
        body = quality.summary(analysis, 40)
        tail = ("Fix the findings at their root: split long functions and files, remove duplication, fix types and "
                "lint, move files to where the structure rules want them. Never add suppression comments. Run "
                "`ruff format` / `prettier --write` for format findings. Keep all tests passing; call run_quality "
                "and run_tests before you finish.")
    parts = [head, "", body, "", tail]
    if stalled:
        parts += ["", "WARNING: previous attempts did not improve the results. Step back and find the root cause."]
    return "\n".join(parts)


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
    if (p.get("plan") or {}).get("sprints"):
        lines += ["", "## Sprints", "", *[f"- {x}" for x in sprints.summary(p["plan"]).splitlines()]]
    gates = p.get("gates") or {}
    lines += ["", "## Gates", "", "| Gate | Result | Detail |", "|---|---|---|"]
    for k in GATES:
        r = gates.get(k)
        if not r:
            lines.append(f"| {k} | — | not run |")
            continue
        res = "skipped" if r.get("skipped") or r.get("passed") is None else ("✅ pass" if r["passed"] else "❌ fail")
        detail = {"tests": lambda: (r.get("output", "") if r.get("skipped") else f"`{r.get('command', '')}`")
                  + (f" · coverage {r['coverage']}%" if r.get("coverage") is not None else ""),
                  "run": lambda: r.get("detail", ""),
                  "structure": lambda: f"gate {r.get('gate')} · {r.get('new', 0)} new / {r.get('total', 0)} violations",
                  "quality": lambda: f"gate {r.get('gate')} · {r.get('new', 0)} new / {r.get('total', 0)} findings"}[k]()
        lines.append(f"| {k} | {res} | {detail} |")
    goals = (gates.get("quality") or {}).get("goals") or []
    if goals:
        lines += ["", "### Quality goals", "", "| Goal | Target | Actual | |", "|---|---|---|---|"]
        lines += [f"| {x['label']} | {x['target']} | {'—' if x['actual'] is None else x['actual']} | "
                  f"{'skipped' if x['skipped'] else ('✅' if x['passed'] else '❌')} {x['note']} |" for x in goals]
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
def start_build(pid: str, allow_session: str | None = None):
    """Start the loop. `allow_session`: the chat session asking for it (app/implementation.py), whose own turn
    is still finishing and must not block the start."""
    from . import chat
    if set(chat._running) - {allow_session}:
        raise RuntimeError("a chat session is still answering; wait or stop it first")
    p = store.load(pid)
    if not p["requirements"]:
        raise RuntimeError("no requirements yet")
    open_ = discovery.incomplete(p)
    if open_:
        what = "; ".join(f"{r['id']}: {', '.join(r['missing'])}" for r in open_)
        if config.STORY_GATE == "block":
            raise RuntimeError(f"{len(open_)} user stor{'y is' if len(open_) == 1 else 'ies are'} not ready: {what}")
        store.emit(pid, "warn", f"Building with {len(open_)} incomplete user stories: {what}")
    budget = p["iteration"] + config.MAX_ITERATIONS
    store.update(pid, max_iterations=budget)
    try:  # an app started from the UI would hold the port the run gate needs
        from . import sandbox
        if sandbox.enabled():
            sandbox.app_stop(pid)
    except Exception:  # noqa: BLE001
        pass
    _launch(pid, _pipeline)


def answer_clarification(pid: str, cid: str, text: str) -> dict:
    p = store.load(pid)
    c = clarify.answer(p, cid, text)
    store.save(p)
    store.git_commit(pid, f"clarification {cid} answered")
    store.emit(pid, "clarification", f"{cid} answered: {text[:300]}")
    return store.load(pid)


def resolve_approval(pid: str, approve: bool, feedback: str = "") -> dict:
    """The user's decision on the pending approval. Approve resumes the loop; reject sends the project back."""
    if is_running(pid):
        raise RuntimeError("the loop is running")
    p = store.load(pid)
    req = lifecycle.decide(p, approve, feedback.strip())
    gate = req["gate"]
    note = req["feedback"]
    if gate == "acceptance":
        if approve:
            lifecycle.set_stage(p, "completed", "accepted by the user", "user")
            p.update(status="done", phase_detail="Accepted by you")
        else:
            p["notes"] = [*(p.get("notes") or []), f"Acceptance feedback: {note}"] if note else p.get("notes", [])
            p.update(status="needs_attention", phase_detail="Not accepted: your feedback is now guidance for the agents")
    elif approve:
        p["status"] = "draft"
    elif gate == "architecture":
        p.update(plan=None, built=False, plan_feedback=note, status="draft", phase_detail="Architecture rejected")
        for r in p["requirements"]:
            r.update(check=None, result=None, passed_review=False)
    else:  # concept / requirements / scope: back to discovery or requirements with the feedback
        p["answers"] = (p.get("answers", "") + f"\n\nFeedback on the {gate}: {note}").strip() if note else p.get("answers", "")
        p.update(status="draft", phase_detail=f"{gate.capitalize()} rejected: revise it, then run the loop")
    store.save(p)
    store.git_commit(pid, f"{gate} {'approved' if approve else 'rejected'}")
    store.emit(pid, "approval", f"{req['title']}: {'approved' if approve else 'rejected'}"
               + (f" ({note[:200]})" if note else ""), gate=gate)
    if approve and gate != "acceptance":
        start_build(pid)
    return store.load(pid)


def reconfigure_environment(pid: str):
    """Run the DevOps agent again (user request)."""
    if not environment.mode_on():
        raise RuntimeError("the DevOps agent is off (Settings → Sandbox), or sandboxes are off")
    if not (store.load(pid).get("plan")):
        raise RuntimeError("there is no plan yet: the DevOps agent sets up the sandbox for the plan")
    _launch(pid, lambda pid, ev: environment.configure(pid, ev, _meter(store.load(pid)), force=True))


def skip_sprint(pid: str, sid: str) -> dict:
    """The user gives up on a stuck sprint: carry it over and let the loop go on with the next one."""
    if is_running(pid):
        raise RuntimeError("stop the running job first")
    p = store.load(pid)
    sprint = next((s for s in (p.get("plan") or {}).get("sprints") or [] if s["id"] == sid), None)
    if sprint is None or sprint["status"] in ("done", "carried"):
        raise RuntimeError(f"{sid} is not an open sprint")
    sprints.carry_over(p, sid, "skipped by the user")
    store.save(p)
    store.git_commit(pid, f"sprint {sid} skipped")
    store.emit(pid, "sprint", f"Sprint {sid} skipped by you: the loop continues with the next sprint", sprint=sid)
    return store.load(pid)


def reopen_sprint(pid: str, sid: str) -> dict:
    """Undo a carry-over: the sprint becomes the active one again and its failed tickets go back to QA (bugs to
    READY), so the next run verifies and fixes it before any later sprint."""
    if is_running(pid):
        raise RuntimeError("stop the running job first")
    p = store.load(pid)
    plan_sprints = (p.get("plan") or {}).get("sprints") or []
    sprint = next((s for s in plan_sprints if s["id"] == sid), None)
    if sprint is None or sprint["status"] not in ("done", "carried"):
        raise RuntimeError(f"{sid} is not a finished sprint")
    for s in plan_sprints:
        if s["status"] == "active" and s["id"] != sid:
            s["status"] = "todo"  # a later sprint that had started waits again
    sprint.update(status="active", carried=[])
    for t in tickets.for_sprint(p, sid):
        if t["status"] == "failed":
            tickets.set_status(p, t["id"], "ready" if t["type"] == "bug" else "qa", "user", "sprint reopened")
    lifecycle.log(p, "decision", f"Sprint {sid} reopened: it is verified and fixed again before the next sprint",
                  "user")
    store.save(p)
    store.git_commit(pid, f"sprint {sid} reopened")
    store.emit(pid, "sprint", f"Sprint {sid} reopened by you", sprint=sid)
    return store.load(pid)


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


def _to_development(pid):
    """The loop works on development; anything committed on another branch first (plan, build, a stopped
    iteration or sprint) is merged into it."""
    store.git_commit(pid, "save before switching to development", push=False)
    branches.ensure_dev(store.workspace(pid))


def _checkpoint(pid, gate: str, summary: str) -> bool:
    """Stop the loop for a human approval when this approval point is on and not yet given. True = stopped."""
    p = store.load(pid)
    if not lifecycle.needs(p, gate):
        return False
    req = lifecycle.request(p, gate, summary)
    p.update(status="awaiting_approval", phase_detail=f"{req['title']}: waiting for you")
    store.save(p)
    store.git_commit(pid, f"approval requested: {gate}")
    store.emit(pid, "approval", f"{req['title']}: waiting for your decision", gate=gate)
    return True


def _scope_summary(p) -> str:
    known = set(p.get("plan_reqs") or []) | {r for s in (p.get("plan") or {}).get("sprints") or []
                                            for r in s["requirements"]}
    new = [r for r in p["requirements"] if r["id"] not in known]
    return "\n\n".join(_req_brief(r) for r in new)


def between_iterations(pid, stop_ev, where: str, only: set[str] | None = None) -> bool:
    """Iteration boundary: apply what the user queued while the loop ran (changes.py). New stories go into a sprint
    of their own; new or changed requirements get acceptance tests (only those in `only`, when given)."""
    if not changes.apply(pid, where):
        return False
    p = store.load(pid)
    if (p.get("plan") or {}).get("sprints"):
        sprints.assign_new(p["plan"], [r["id"] for r in p["requirements"]], p.get("stories") or [])
        store.save(p)
    _ensure_checks(pid, stop_ev, only=only)
    return True


def _pipeline(pid, stop_ev):
    between_iterations(pid, stop_ev, "at the start of the run")
    p = store.load(pid)
    if _checkpoint(pid, "concept", discovery.concept_text(p.get("concept")) or "(no concept written)"):
        return
    if _checkpoint(pid, "requirements", _all_reqs(p)):
        return
    if not p.get("plan"):
        _make_plan(pid, stop_ev)
    p = store.load(pid)
    if _checkpoint(pid, "architecture", f"Stack: {p['plan']['stack']}\n\n"
                   + (f"Sprints:\n{sprints.summary(p['plan'])}\n\n" if p["plan"].get("sprints") else "")
                   + f"CONTRACT:\n{p['plan']['contract']}"):
        return
    if p.get("plan_reqs") and _scope_summary(p) and _checkpoint(pid, "scope", _scope_summary(p)):
        return
    environment.configure(pid, stop_ev, _meter(store.load(pid)))  # DevOps: sandbox ready for the plan
    p = store.load(pid)
    lifecycle.set_stage(p, "implementation", "building", "orchestrator")
    store.save(p)
    if store.load(pid)["plan"].get("sprints"):
        _to_development(pid)
        if not sprints.run(pid, stop_ev):  # architecture sprint, then feature by feature; the loop below hardens
            return  # a sprint failed QA and waits for the user
    _ensure_checks(pid, stop_ev)
    if not store.load(pid).get("built"):
        _initial_build(pid, stop_ev)
    _to_development(pid)
    p = store.load(pid)
    lifecycle.set_stage(p, "qa", "verifying the whole project", "orchestrator")
    store.save(p)
    best = -1
    no_progress = 0
    while True:
        between_iterations(pid, stop_ev, f"before hardening iteration {store.load(pid)['iteration']}")
        results, gates = _verify(pid, stop_ev)
        p = store.load(pid)
        g = guidance.effective(p)
        n_pass = sum(r["passed"] for r in results)
        failing = [r for r in results if not r["passed"]]
        blocked = failing_gates(gates, g)
        store.emit(pid, "iteration", f"Iteration {p['iteration']}: {n_pass}/{len(results)} requirements met"
                                     + (f" · failing gates: {', '.join(blocked)}" if blocked else ""),
                   passed=n_pass, total=len(results), gates=blocked)
        if not failing and not blocked:
            store.git_commit(pid, f"all {len(results)} requirements verified")
            _phase(pid, "done", f"All {len(results)} requirements verified in iteration {p['iteration']}")
            _write_report(pid)
            store.git_commit(pid, "verification report")
            if not _checkpoint(pid, "acceptance", (store.lsdir(pid) / "REPORT.md").read_text()):
                p = store.load(pid)
                lifecycle.set_stage(p, "completed", "all user stories verified", "orchestrator")
                store.save(p)
            return
        score = n_pass + sum(1 for k in GATES if k not in blocked)
        if score > best:
            best, no_progress = score, 0
        else:
            no_progress += 1
        if p["iteration"] >= (p.get("max_iterations") or config.MAX_ITERATIONS):
            what = [f"{len(failing)} requirement(s)"] if failing else []
            what += [f"gate(s) {', '.join(blocked)}"] if blocked else []
            _phase(pid, "needs_attention",
                   f"{' and '.join(what)} still failing after {p['iteration']} iterations. "
                   f"Edit requirements, adjust guidance, or continue the loop.")
            _write_report(pid)
            store.git_commit(pid, "verification report")
            return

        # Feed back on a fresh iteration branch; its merge into development is what the next round verifies.
        p = store.update(pid, iteration=p["iteration"] + 1)
        _fix_iteration(pid, stop_ev, p["iteration"], failing, blocked, gates, no_progress >= 1)


def fix_items(p, failing, blocked, gates, stalled) -> list[dict]:
    """The fix work of one iteration: one item per failing requirement, then the gates to fix. Functional gates
    are fixed together with requirements; structure/quality only once everything functional passes, so small
    models are not handed both at once."""
    reqs = {r["id"]: r for r in p["requirements"]}
    failing = [r for r in failing if r.get("outcome") != "NEEDS_REVIEW"]
    items = [{"key": r["id"], "role": f"fixer:{r['id']}", "label": f"fixing {r['id']}", "focus": [r["id"]],
              "requirements": [r["id"]], "instruction": _fix_instruction(reqs[r["id"]], r, stalled)} for r in failing]
    functional = [k for k in blocked if k in ("tests", "run")]
    cosmetic = [k for k in blocked if k in ("structure", "quality")]
    for kind in functional + (cosmetic if not failing and not functional else []):
        items.append({"key": f"gate:{kind}", "role": f"fixer:{kind}", "label": f"fixing the {kind} gate",
                      "focus": None, "requirements": [], "instruction": _gate_instruction(kind, gates, stalled, p)})
    return items


def _fix_iteration(pid, stop_ev, n, failing, blocked, gates, stalled, on_item=None):
    """Run the fix agents for iteration n on branch iteration-<n>, then merge it into development.
    on_item(item, "start") may return text put before the item's instruction and may set item["ref"] (the ticket
    the fix works on); on_item(item, "done", result) follows with the fix agent's result (its report included)."""
    ws = store.workspace(pid)
    store.git_commit(pid, f"verification results before iteration {n}")  # keeps it out of the first fix commit
    branches.start_iteration(ws, n)
    store.emit(pid, "info", f"Iteration {n}: fixing on branch {branches.iteration_branch(n)}")
    # Invalid checks go to the verifier, everything else to the builder.
    for r in failing:
        v = r.get("verdict") or {}
        if v.get("check_is_wrong"):
            _resolve_disputes(pid, stop_ev, [{"req_id": r["id"], "reason": "Reviewer: " + v.get("evidence", "")}])
    for item in fix_items(store.load(pid), failing, blocked, gates, stalled):
        _phase(pid, "building", f"Iteration {n}: {item['label']}")
        head = (on_item(item, "start") or "") if on_item else ""
        res = _run_builder(pid, stop_ev, item["role"], head + item["instruction"], focus=item["focus"],
                           ref=item.get("ref"))
        if on_item:
            on_item(item, "done", res)
    store.git_commit(pid, f"iteration {n}: bookkeeping", push=False)
    branches.finish_iteration(ws, n)
    store.emit(pid, "info", f"Iteration {n}: merged {branches.iteration_branch(n)} into {branches.DEV_BRANCH}")
    _push_branches(pid, [branches.iteration_branch(n), branches.DEV_BRANCH])


def _push_branches(pid, names):
    repo = store.load(pid).get("repo") or {}
    if not (repo.get("url") and repo.get("auto_push")):
        return
    for name in names:
        code, out = github.git(store.workspace(pid), "push", "-u", "origin", f"refs/heads/{name}:refs/heads/{name}")
        if code != 0:
            store.emit(pid, "warn", f"git push of {name} failed: {out[-400:]}")
