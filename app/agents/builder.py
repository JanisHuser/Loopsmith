"""The Builder: a senior engineer who implements tasks and tickets, and what QA sent back on them.

Workers (a ticket) are builder runs; so are the fix runs of the build mode without features. The builder can test,
run and quality-check its work with the same phases the verify loop uses, dispute an acceptance check it believes
is wrong, and ask the user for clarification. app/loop/build.py commits each run and handles the disputes.
"""
import re
from collections.abc import Callable

from ..core import config, guidance, store
from ..project import clarify, mockups, notes, tickets
from ..workspace import phases, quality, sandbox, structure, testfiles
from ..workspace.shell import PROTECTED
from . import task_tools
from .briefs import all_reqs, commands, file_tree, req_brief, user_notes
from .runtime import run_agent
from .tools import EDIT_MAX_CHANGED, ToolBox

SYSTEM = f"""You are a senior software engineer working autonomously in a project workspace.

Work method (follow strictly):
1. Look before you change: list_files / read_file the relevant code.
2. Make small, complete changes. Write real, working code: no placeholders, TODOs, or stubs (only the
   architecture (F0) may leave clearly marked "not implemented yet" stubs for later features).
   You only UPDATE and INSERT code: existing code is the base you build on. Change existing files with edit_file,
   touching only the lines your ticket needs; create new files with write_file. Never write an existing file again
   as a whole, never rewrite or restructure a module, the project layout or the solution, and never replace code
   with a shorter stub, not even in an architecture or setup ticket. run_command is no way around this: existing
   code it deletes or rewrites is put back. Code outside your ticket stays as it is.
   Keep the change small: the smallest diff that does the ticket. One edit_file per place you change, a few
   lines each. For code that was there before your run, an edit that changes more than {EDIT_MAX_CHANGED}
   lines or most of a file is refused, and so are edits that together replace most of a file. Files you made
   yourself you may rework freely. No refactoring, renaming, reformatting or reordering of code your ticket does
   not need.
3. Follow the CONTRACT exactly (names, paths, signatures, commands). Acceptance tests depend on it.
4. TEST and RUN are separate steps:
   - TEST: run_tests runs the project's own unit tests; run the relevant acceptance check command with
     run_command. Read failures carefully, fix the root cause, re-run. Do not claim success without seeing it pass.
   - RUN: run_app starts the app in the background, waits until it is ready, runs the smoke command and always
     stops it. Use it after changes a user would notice. Never start servers with run_command.
   - QUALITY: run_quality checks structure rules, lint, types, complexity and the other quality goals.
5. `{PROTECTED}/` holds locked acceptance tests: read them to understand expectations, never try to edit
   them or special-case them. If a check truly contradicts the requirement, call dispute_check.
   Unit tests are yours to keep right, never to weaken: when two test files test the same code but expect
   different interfaces (one left by an earlier ticket), keep the one that matches the contract, adapt it with
   small edits, and remove the other with remove_duplicate_test. Never remove a test because it fails.
   `{PROTECTED}/` is mounted READ-ONLY wherever code runs: the app and its tests must never write there (no data,
   caches, logs or uploads). Keep runtime data in the app's own data directory, outside `{PROTECTED}/`.
6. Keep a README.md with how to install, run and test the project.
7. Missing information: never silently guess on something that matters. Call ask_clarification, with the
   assumption you continue on, or without one when you cannot go on (then finish). Do not change approved
   requirements, and do not touch unrelated functionality.
   Working on a ticket: read it with read_task and its thread with read_comments before you start (the thread
   holds remarks from the user and teammates, earlier reports and what QA found). Answer the remarks addressed to
   you with write_comment (what you did about it, or why not), and leave a comment for whoever works on the ticket
   after you. Your finish report is posted to the thread as your comment. When you are asked for a status update,
   write a short one to the ticket with write_comment right away. QA checks the ticket as soon as you finish;
   when it fails, the ticket comes back to you with QA's findings as comments.
8. When done, call finish with your report: summary, tests_run, test_results, known_limitations, open_issues.
   On a ticket, finish first runs the checks QA runs on it (its acceptance checks, those of the requirements
   that passed before, the unit tests, the app's run where the ticket owes it). When one fails, finish is
   refused with its output: fix it and call finish again.
   The summary becomes the body of your commit message: start with one short line saying what you changed, then
   a few lines on how. Compiling is not done: done means the relevant tests and checks pass."""

TOOLS = ["list_files", "read_file", "write_file", "edit_file", "search", "run_command", "run_tests", "run_app",
         "set_run_commands", "run_quality", "dispute_check", "remove_duplicate_test", "ask_clarification", "finish"]


def phase_tool_hooks(pid: str) -> dict:
    """run_tests / run_app / run_quality for agents: the same phases the verify loop runs."""
    def run_tests(target: str = ""):
        p = store.load(pid)
        quality.write_configs(store.lsdir(pid), guidance.effective(p))
        r = phases.run_tests(store.workspace(pid), p.get("plan"), target=target, timeout=config.COMMAND_TIMEOUT)
        return phases.summary("tests", r) if r["skipped"] or r["passed"] else \
            f"tests: FAIL (`{r['command']}` exit {r['exit']})\n{r['output'][-config.TOOL_OUTPUT_LIMIT:]}"

    def run_app():
        """Where and how the run gate runs it (app/loop/verify.py): a fresh prod sandbox, the plan's setup first. In the
        agent's own (dev) sandbox the app could start on what someone installed there by hand, and still fail the
        gate."""
        p = store.load(pid)
        g = guidance.effective(p)
        plan = p.get("plan") or {}
        with sandbox.fresh_prod(store.workspace(pid), "run_app"):
            r = phases.run_app(store.workspace(pid), plan.get("run"), g["RUN_READY_TIMEOUT"], g["RUN_SMOKE_TIMEOUT"],
                               setup=plan.get("setup_command") or "")
        if r["skipped"] or not r["passed"]:
            return phases.summary("run", r)
        return f"run: PASS: {r['detail']}\nsmoke output:\n{r['output'][-2000:]}"

    def run_quality():
        p = store.load(pid)
        res = quality.analyze(store.workspace(pid), store.lsdir(pid), p,
                              tests=None, make_baseline=False)
        return quality.summary(res, 40) + "\n(coverage is measured in verification rounds, not here)"

    return {"run_tests": run_tests, "run_app": run_app, "run_quality": run_quality}


RUN_KEYS = ("start", "ready", "smoke")
NO_OP = re.compile(r"^\s*(true|:|exit\s+0|echo\b[^;&|]*|sleep\s+\S+)\s*;?\s*$")


def run_commands_hook(pid: str, role: str, run_app):
    """set_run_commands: a worker corrects the plan's run commands (the Architect may have guessed a probe the app
    does not serve). It cannot drop a command or swap it for a no-op, so the run gate cannot be switched off."""
    def set_run_commands(reason: str, start: str | None = None, ready: str | None = None,
                         smoke: str | None = None) -> str:
        given = {k: str(v).strip() for k, v in zip(RUN_KEYS, (start, ready, smoke), strict=True) if v is not None}
        if not str(reason).strip():
            return "error: say why the current command is wrong (reason)"
        if not given:
            return "error: give the command(s) to change: start, ready and/or smoke"
        p = store.load(pid)
        old = {k: str(((p.get("plan") or {}).get("run") or {}).get(k) or "") for k in RUN_KEYS}
        for k, v in given.items():
            if old[k] and not v:
                return f"error: the {k} command cannot be removed, only corrected"
            if v and NO_OP.match(v):
                return f"error: `{v}` checks nothing; give a {k} command that exercises the app"
        new = {**old, **given}
        if new == old:
            return "the run commands are unchanged\n\n" + run_app()
        p["plan"]["run"] = new
        store.save(p)
        changed = ", ".join(f"{k}: `{old[k]}` -> `{new[k]}`" for k in given if new[k] != old[k])
        store.emit(pid, "info", f"{role} changed the run commands ({changed}): {reason}")
        return f"run commands changed ({changed})\n\n" + run_app()

    return set_run_commands


def remove_duplicate_test_hook(pid: str, role: str, ref: tuple[str, str] | None):
    """remove_duplicate_test: delete one of two unit test files that test the same code (app/workspace/testfiles.py).
    The removal is posted to the ticket, so QA sees it."""
    def remove_duplicate_test(path: str, duplicate_of: str, reason: str) -> str:
        ws = store.workspace(pid).resolve()
        files = {}
        for key, rel in (("path", path), ("duplicate_of", duplicate_of)):
            full = (ws / str(rel or "")).resolve()
            if ws not in full.parents or not full.is_file():
                return f"error: {key} {rel!r} is no file in the workspace"
            files[key] = (str(full.relative_to(ws)), full)
        (gone, full), (kept, other) = files["path"], files["duplicate_of"]
        if gone == kept:
            return "error: path and duplicate_of are the same file"
        if not (testfiles.is_test_file(gone) and testfiles.is_test_file(kept)):
            return "error: only a unit test file can be removed, as a duplicate of another unit test file"
        if not str(reason).strip():
            return "error: say how the two files contradict (reason)"
        shared = testfiles.shared_subject(full.read_text(errors="replace"), other.read_text(errors="replace"))
        if not shared:
            return (f"error: {gone} and {kept} import no project module in common, so they do not test the same "
                    f"code. Fix the code or the test instead.")
        full.unlink()
        note = f"Removed {gone}: a duplicate of {kept} (both test {', '.join(sorted(shared))}). {reason}"
        if ref is not None and ref[0] == "ticket":
            store.mutate(pid, lambda p: tickets.comment(p, ref[1], role, note))
        store.emit(pid, "info", note, role=role)
        return f"removed {gone}; {kept} stays. Run run_tests to see where the suite stands now."
    return remove_duplicate_test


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


def toolbox(pid: str, role: str = "builder", ref: tuple[str, str] | None = None,
            finish_gate: Callable[[set[str]], tuple[bool, str]] | None = None) -> tuple[ToolBox, list[dict]]:
    """The builder's tools, and the list its dispute_check calls are collected in.
    ref: what a clarification is about, ('ticket', id) or ('story', id)."""
    disputes: list[dict] = []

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

    names = list(TOOLS)
    ticket_hooks = {}
    clock = None
    if ref is not None and ref[0] == "ticket":
        names[-1:-1] = task_tools.NAMES
        clock = task_tools.StatusClock(config.WORKER_STATUS_MINUTES)
        ticket_hooks = task_tools.hooks(pid, role, ref[1], clock)
    phases_hooks = phase_tool_hooks(pid)
    tb = ToolBox(store.workspace(pid), "builder", names,
                 hooks={"dispute_check": dispute_check, "ask_clarification": ask_clarification,
                        "remove_duplicate_test": remove_duplicate_test_hook(pid, role, ref),
                        **ticket_hooks, **phases_hooks,
                        "set_run_commands": run_commands_hook(pid, role, phases_hooks["run_app"])},
                 path_check=path_checker(pid), guard=True)
    tb.remind = clock.reminder(ref[1]) if clock is not None and ref is not None else None
    if finish_gate is not None:  # the checks it disputed are the Verifier's, not the gate's
        tb.finish_gate = lambda: finish_gate({d["req_id"] for d in disputes})
    return tb, disputes


def context(p: dict, focus: list[str] | None = None) -> str:
    """Full text for the requirements this task serves; one-line titles for the rest (they are still verified)."""
    wanted = set(focus or [])
    if wanted:
        full = "\n\n".join(req_brief(r) for r in p["requirements"] if r["id"] in wanted)
        others = "\n".join(f"- {r['id']}: {r['title']}" for r in p["requirements"] if r["id"] not in wanted)
        reqs = f"REQUIREMENTS FOR THIS TASK:\n{full}\n\nOTHER REQUIREMENTS (do not break them):\n{others or '-'}"
    else:
        reqs = f"ALL REQUIREMENTS:\n{all_reqs(p)}"
    checks = [f"- {r['id']}: `{r['check']['command']}`" for r in p["requirements"]
              if (r.get("check") or {}).get("command") and (not wanted or r["id"] in wanted)]
    return (f"Project: {p['name']}\n{p['description']}\n\nStack: {p['plan']['stack']}\n"
            f"Setup command: {p['plan']['setup_command']}\n{commands(p['plan'])}\n\n"
            f"CONTRACT:\n{p['plan']['contract']}\n\n"
            f"{reqs}\n\nACCEPTANCE CHECK COMMANDS:\n{chr(10).join(checks) or '(none for this task)'}\n\n"
            f"CURRENT FILES:\n{file_tree(p['id'])}{notes.context(p['id'])}{mockups.context(p['id'])}{user_notes(p)}"
            f"{guidance.prompt(p, 'builder')}")


def build(pid: str, role: str, instruction: str, focus: list[str] | None = None, ref: tuple[str, str] | None = None,
          should_stop=lambda: False, meter: dict | None = None,
          finish_gate: Callable[[set[str]], tuple[bool, str]] | None = None) -> tuple[dict, ToolBox, list[dict]]:
    """One builder run. Returns the agent result, its toolbox (tb.report holds the finish report) and the checks it
    disputed. finish_gate(disputed requirement ids) -> (passed, refusal or what passed) runs when it calls finish."""
    p = store.load(pid)
    tb, disputes = toolbox(pid, role, ref, finish_gate)
    task = f"{context(p, focus)}\n\n=== YOUR TASK ===\n{instruction}"
    res = run_agent(pid, role, SYSTEM, task, tb, should_stop=should_stop, meter=meter, lean=True, remind=tb.remind,
                    last_call=True)  # at the step limit the work is reported and checked, not thrown away
    return res, tb, disputes
