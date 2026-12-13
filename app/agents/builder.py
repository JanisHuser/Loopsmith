"""Workers: the base agent (app/agents/base.py) with the skill `implement`, for tickets, plan tasks and fixes.

A worker tests and runs its work with the same phases the verify loop uses. What blocks it, it solves in the same run
with the skill for it: a missing package (environment), a wrong check (disputed-check, the verifier answers at once),
a wrong run command, a ticket that is too big (split-ticket). It is never sent away with a refusal that does not name
what it can do next. app/loop/build.py commits each run.
"""
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from ..core import config, guidance, store
from ..project import clarify, mockups, notes, tickets
from ..project.stories import lines
from ..workspace import phases, quality, sandbox, structure, testfiles
from . import base, devops, task_tools
from .briefs import all_reqs, commands, file_tree, req_brief, user_notes
from .runtime import run_agent
from .tools import ToolBox

# What every worker has from the start. The rest comes with the skills it loads (GRANTS: base.equip).
TOOLS = ["list_files", "read_file", "write_file", "edit_file", "search", "run_command", "run_tests", "run_app",
         "allow_rewrite", "ask_clarification", "finish"]
DISPUTES = 2  # per requirement and run


def missing_hint(output: str, ws: Path) -> str:
    """What to do about packages the output says are not installed, '' when none are."""
    missing = phases.missing_modules(output, ws)
    if not missing:
        return ""
    return (f"\nNOT INSTALLED: {', '.join(missing)}. " + (
        "Load the skill `environment` and add it to the playbooks; installing it by hand is lost with the sandbox."
        if devops.on() else "Add it to the project's dependency file and install it with the setup command."))


def phase_tool_hooks(pid: str) -> dict:
    """run_tests / run_app / run_quality for agents: the same phases the verify loop runs."""
    def run_tests(target: str = ""):
        p = store.load(pid)
        quality.write_configs(store.lsdir(pid), guidance.effective(p))
        r = phases.run_tests(store.workspace(pid), p.get("plan"), target=target, timeout=config.COMMAND_TIMEOUT)
        return phases.summary("tests", r) if r["skipped"] or r["passed"] else \
            f"tests: FAIL (`{r['command']}` exit {r['exit']})\n{r['output'][-config.TOOL_OUTPUT_LIMIT:]}" \
            + missing_hint(r["output"], store.workspace(pid))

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


def rewrite_note(pid: str, role: str, ref: tuple[str, str] | None) -> Callable[[list[str], str], None]:
    """What happens when the worker says it will rewrite or delete existing code: QA reads it on the ticket."""
    def note(paths: list[str], reason: str) -> None:
        names = ", ".join(f"{x} (a unit test)" if testfiles.is_test_file(x) else x for x in paths)
        text = f"Rewrites or deletes existing code: {names}. Reason: {reason}"
        if ref is not None and ref[0] == "ticket":
            store.mutate(pid, lambda p: tickets.comment(p, ref[1], role, text))
        store.emit(pid, "warn", text, role=role)
    return note


def split_hook(pid: str, role: str, tid: str) -> Callable[..., str]:
    def split_ticket(keep, rest) -> str:
        try:
            made = store.mutate(pid, lambda p: tickets.split(p, tid, lines(keep), lines(rest), role))
        except ValueError as e:
            return f"error: {e}"
        ids = ", ".join(t["id"] for t in made)
        store.emit(pid, "info", f"{tid} split by its worker: the rest is in {ids}", role=role)
        return f"{tid} now covers only what you keep; follow-up tickets: {ids}. Finish your part."
    return split_ticket


def dispute_hook(settle: Callable[[str, str], str]) -> Callable[..., str]:
    asked: Counter[str] = Counter()

    def dispute_check(req_id, reason) -> str:
        rid = str(req_id).strip().upper()
        if asked[rid] >= DISPUTES:
            return (f"error: the check of {rid} was reviewed {DISPUTES} times. Change the code so it passes; if the "
                    f"requirement itself is unclear, call ask_clarification with the assumption you go on with")
        asked[rid] += 1
        return settle(rid, str(reason))
    return dispute_check


# The skill a ticket's worker starts with, next to `implement`: by the supervisor's diagnosis, by the gate the ticket
# or fix is about, else debugging once QA sent the ticket back twice.
DIAGNOSED = {"environment": "environment", "too_big": "split-ticket", "code": "debugging", "tests": "debugging"}
GATES = {"run": "run-commands", "quality": "quality", "structure": "quality", "tests": "debugging"}


def start_skills(p: dict, role: str, ref: tuple[str, str] | None) -> list[str]:
    t = tickets.get(p, ref[1]) if ref is not None and ref[0] == "ticket" else None
    kind, _, gate = role.partition(":")
    found = [GATES.get(gate, "")] if kind == "fixer" else []
    if t is not None:
        m = re.match(r"Diagnosis \((\w+)\)", tickets.latest_diagnosis(t))
        found.append(DIAGNOSED.get(m.group(1), "") if m else "")
        found.append(GATES.get(str(t.get("key") or "").removeprefix("gate:"), ""))
        if t.get("reopens", 0) >= 2 and not any(found):
            found.append("debugging")
    return ["implement", *dict.fromkeys(x for x in found if x)]


def _gate_hook(tb: ToolBox, gate: Callable[[], tuple[bool, str]], started: list[str]) -> Callable[[], tuple[bool, str]]:
    """The finish gate, and the skill `debugging` along with a refusal that repeats the last one's reason: small
    models rarely notice by themselves that they are going in circles."""
    last: set[str] = set()

    def run() -> tuple[bool, str]:
        passed, text = gate()
        keys = set() if passed else set(tickets.failure_keys(text))
        again = keys & last
        last.clear()
        last.update(keys)
        if again and "debugging" not in started and "debugging" not in tb.loaded and "debugging" in tb.offered:
            text += (f"\n\nThis is the same failure as last time ({', '.join(sorted(again))}). Follow this now:\n"
                     + tb.t_use_skill("debugging"))
        return passed, text
    return run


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


def skill_tools(pid: str, role: str) -> dict[str, Callable[..., str]]:
    """The tools that skills bring along for everyone who builds: workers and the build chat."""
    hooks = phase_tool_hooks(pid)
    out = {"run_quality": hooks["run_quality"], "set_run_commands": run_commands_hook(pid, role, hooks["run_app"])}
    if devops.on():
        out["write_playbook"] = devops.write_playbook_hook(store.workspace(pid))
    return out


def toolbox(pid: str, role: str = "builder", ref: tuple[str, str] | None = None,
            finish_gate: Callable[[], tuple[bool, str]] | None = None,
            dispute: Callable[[str, str], str] | None = None) -> ToolBox:
    """A worker's tools, and the skills it may load.
    ref: what it works on, ('ticket', id) or ('story', id). dispute(requirement, reason) -> the verifier's answer."""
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

    phases_hooks = phase_tool_hooks(pid)
    grants = skill_tools(pid, role)
    if dispute is not None:
        grants["dispute_check"] = dispute_hook(dispute)
    names = list(TOOLS)
    ticket_hooks = {}
    clock = None
    if ref is not None and ref[0] == "ticket":
        names[-1:-1] = task_tools.NAMES
        clock = task_tools.StatusClock(config.WORKER_STATUS_MINUTES)
        ticket_hooks = task_tools.hooks(pid, role, ref[1], clock)
        grants["split_ticket"] = split_hook(pid, role, ref[1])
    tb = ToolBox(store.workspace(pid), "builder", names,
                 hooks={"ask_clarification": ask_clarification, **ticket_hooks, **phases_hooks, **grants},
                 path_check=path_checker(pid), guard=True)
    base.equip(tb, pid, "work", grants)
    tb.on_rewrite = rewrite_note(pid, role, ref)
    tb.remind = clock.reminder(ref[1]) if clock is not None and ref is not None else None
    if finish_gate is not None:
        tb.finish_gate = _gate_hook(tb, finish_gate, start_skills(store.load(pid), role, ref))
    return tb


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
          finish_gate: Callable[[], tuple[bool, str]] | None = None,
          dispute: Callable[[str, str], str] | None = None) -> tuple[dict, ToolBox]:
    """One worker run. Returns the agent result and its toolbox (tb.report holds the finish report).
    finish_gate() -> (passed, refusal or what passed) runs when it calls finish."""
    p = store.load(pid)
    tb = toolbox(pid, role, ref, finish_gate, dispute)
    skills = start_skills(p, role, ref)
    for name in skills[1:]:  # their tools are there from the start: adding them later costs a prompt reload
        if name in tb.offered:
            tb.t_use_skill(name)
    system = base.system(pid, [n for n in skills if n == "implement" or n in tb.offered], tb)
    task = f"{context(p, focus)}\n\n=== YOUR TASK ===\n{instruction}"
    res = run_agent(pid, role, system, task, tb, should_stop=should_stop, meter=meter, lean=True, remind=tb.remind,
                    last_call=True)  # at the step limit the work is reported and checked, not thrown away
    return res, tb
