"""Workers: the base agent (app/agents/base.py) with the skill `implement`, for tickets, plan tasks and fixes.

A worker tests and runs its work with the same phases the verify loop uses. What blocks it, it solves in the same run
with the skill for it: a missing package (environment), a wrong check (disputed-check, the verifier answers at once), a
wrong command of the plan. It is never sent away with a refusal that does not name what it can do next.
app/loop/build.py commits each run.
"""
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

from ..core import config, guidance, store
from ..project import clarify, mockups, notes, plan_commands, ticket_failures, ticket_thread, tickets
from ..workspace import deps, phases, plancheck, quality, sandbox, structure, testfiles, ticketwork
from . import devops, task_tools
from .base import ToolAgent
from .briefs import all_reqs, commands, file_tree, req_brief, user_notes
from .tools import CHECK_NAMED, ToolBox

# What every worker has from the start. The rest comes with the skills it loads (Builder.grants).
TOOLS = ("list_files", "read_file", "write_file", "edit_file", "replace_lines", "search", "run_command", "run_tests",
         "run_app",
         "allow_rewrite", "ask_clarification", "finish")
DISPUTES = 2  # per requirement and run
# How the finish gate (app/loop/finish_gate.py) marks a failing check of a requirement that passed before the ticket.
REGRESSION = "(passed before this ticket: a regression)"
FAILING_CHECK = re.compile(r"\b(REQ-\d+(?:\.\d+)?) check: FAIL")
NOT_DISPUTABLE = ("error: {rid}'s locked check is not failing (the last checks: {failing}). Only a locked acceptance "
                  "check (.loopsmith/acceptance/) that fails can be disputed. The project's own tests are not locked: "
                  "make the failing one pass, or update it with edit_file if it pins something your ticket "
                  "deliberately changes, and say so in your report.")
REGRESSED = re.compile(r"\b(REQ-\d+) check: FAIL[^\n]*" + re.escape(REGRESSION))
# Said when the same regression fails again: TKT-60 made REQ-6 require a login, REQ-1's locked check calls the API
# without one, and its worker edited back and forth for three runs instead of saying the two contradict.
CONTRADICTION = (
    "\n\n{reqs} passed before this ticket and fails again: what your ticket changed breaks it. Either undo that "
    "change (undo_changes) and do your task another way, or, when your task and that check cannot both hold (your "
    "task asks for X, the check asserts the opposite), it is a contradiction: do not edit around it. {how}")
SETTLE = "Dispute that check now (dispute_check) with both sides as evidence:\n"
ASK = ("Call ask_clarification now with both sides and the assumption you go on with, then finish and name it in "
       "open_issues.")


NOT_WRITTEN = ("\nNOT WRITTEN: {files}. The plan names {it} as a file of this project and nobody wrote it yet: write "
               "it (write_file). It is no package: keep it out of the dependency file.")


def missing_hint(output: str, ws: Path, plan: dict | None = None) -> str:
    """What to do about modules the output could not import, '' when none: a package goes into the dependency file, a
    file of the plan nobody wrote is written."""
    files = phases.unwritten(output, ws, plan)
    own = NOT_WRITTEN.format(files=", ".join(files), it="it" if len(files) == 1 else "each") if files else ""
    missing = phases.missing_modules(output, ws, plan)
    if not missing:
        return own
    return own + (
        f"\nNOT INSTALLED: {', '.join(missing)}. Add it to the project's dependency file (requirements.txt, "
        "pyproject.toml, package.json): Loopsmith installs that file in every sandbox before the tests. "
        + ("Installing it by hand is lost with the sandbox; an OS package or tool goes into the playbooks (skill "
           "`environment`)." if devops.on() else "Then run the tests again."))


def playbooks_hint(pid: str, tid: str) -> str:
    """Said when a run fails on a sandbox whose playbooks failed, and ticket `tid` changed them: TKT-11's worker run had
    rewritten base.yml (a package Debian does not have), its own code was done, and it kept rewriting the playbook
    instead of putting it back. '' when the ticket changed no playbook."""
    if not tid:
        return ""
    ws = store.workspace(pid)
    mine = [ln for ln in ticketwork.changed(ws, ticketwork.start(ws, tid)) if re.match(r"^[AM] ansible/\w+\.yml\b", ln)]
    if not mine:
        return ""
    paths = ", ".join(ln.split(" ", 2)[1] for ln in mine)
    return (f"\nThe sandbox's playbooks failed, and this ticket changed them: {paths}. The feature branch's playbooks "
            f"work: put them back with undo_changes (paths: {paths}) unless the ticket needs that change. A package "
            f"the code imports goes into the dependency file (requirements.txt, package.json), not into a playbook.")


def playbooks_failed(shown: str) -> bool:
    return "playbooks" in shown and "failed" in shown


def phase_tool_hooks(pid: str, tid: str = "") -> dict:
    """run_tests / run_app / run_quality for agents: the same phases the verify loop runs. tid: the ticket the run
    works on, for what its own changes broke."""
    def run_tests(target: str = ""):
        p = store.load(pid)
        quality.write_configs(store.lsdir(pid), guidance.effective(p))
        r = phases.run_tests(store.workspace(pid), p.get("plan"), target=target, timeout=config.COMMAND_TIMEOUT)
        return phases.summary("tests", r) if r["skipped"] or r["passed"] else \
            f"tests: FAIL (`{r['command']}` exit {r['exit']})\n{r['output'][-config.TOOL_OUTPUT_LIMIT:]}" \
            + missing_hint(r["output"], store.workspace(pid), p.get("plan"))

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
        r = phases.smoke_not_blocking(r)  # as the gates count it: a tool that says FAIL where the gate passes sent
        if r["skipped"] or not r["passed"]:  # an 8B on a skeleton after a start command for a command line program
            shown = phases.summary("run", r)
            first = playbooks_hint(pid, tid).strip() if playbooks_failed(shown) else ""
            return (f"FIRST: {first}\n\n" if first else "") + shown + setup_hint(r)
        if r.get("smoke_failed"):
            return phases.summary("run", r) + SMOKE_LATER
        return f"run: PASS: {r['detail']}\nsmoke output:\n{r['output'][-2000:]}"

    def run_quality():
        p = store.load(pid)
        res = quality.analyze(store.workspace(pid), store.lsdir(pid), p,
                              tests=None, make_baseline=False)
        return quality.summary(res, 40) + "\n(coverage is measured in verification rounds, not here)"

    return {"run_tests": run_tests, "run_app": run_app, "run_quality": run_quality}


SMOKE_LATER = ("\nThe run commands are right and this does not fail your ticket: the smoke command tries what the "
               "stories build. Do not change the commands and do not write that code here: go on with your task.")
SETUP_FAILED = ("\nThis is the plan's setup command, not your code. Files in .loopsmith/ only show the plan: load the "
                "skill `run-commands` and correct it with set_run_commands(setup=...).")
OWN_FILE = ("\nThe setup command is not what is wrong: it installs this project, and the installer cannot read the "
            "project's {file}. That file is code of the project: read it (read_file) and correct what the output "
            "above names (write_file, edit_file), then run_app again. A project that needs no installation needs no "
            "such file: then take the install of the project out of the setup with set_run_commands(setup=...).")


def setup_hint(run: dict) -> str:
    """What to do when a run failed at the plan's setup command, or the app answered 404 where the plan's ready check
    probes; '' otherwise."""
    if run.get("passed") is not False:
        return ""
    if run.get("stage") != "setup":
        return ready_hint(run)
    file = plancheck.unreadable(f"{run.get('log', '')}\n{run.get('output', '')}")
    return OWN_FILE.format(file=file) if file else SETUP_FAILED


_PROBED = re.compile(r"https?://[^\s/`'\"]+(/[^\s`'\"]*)")


def ready_hint(run: dict) -> str:
    """TKT-15 moved /health to /api/v1/health, as one line of the contract had it, and the ready check (curl
    /health, another line of the same contract) saw 404s until it gave up: say so, with both ways out."""
    m = _PROBED.search(str(run.get("detail") or ""))
    if not m:
        return ""
    path = m.group(1)
    if not re.search(rf'"(?:GET|HEAD) {re.escape(path)}(?:\?\S*)? HTTP/[\d.]+" 404', str(run.get("log") or "")):
        return ""
    return (f"\nThe app runs, but answers 404 on {path}, the path the plan's ready check probes. Serve {path} (a path "
            f"the contract names may exist beside it), or, when the plan's command is the wrong one, correct it with "
            f"set_run_commands (skill `run-commands`).")


def run_commands_hook(pid: str, role: str, run_app):
    """set_run_commands: a worker corrects the plan's commands (the Architect guessed them before the code existed).
    plan_commands.refuse keeps every gate on; a setup or test command is tried out before it is saved."""
    def trial(plan: dict, given: dict[str, str]) -> str:
        ws = store.workspace(pid)
        if "setup" in given and (err := plancheck.setup_error(ws, given["setup"])):
            return f"the new setup command fails too, so it was not saved:\n{err}"
        if "test" not in given:
            return ""
        if not plancheck.test_error(ws, plan) and plan_commands.of(plan)["test"]:
            return "the test command works: make the tests pass (skill `debugging`), or keep it and change the others"
        err = plancheck.test_error(ws, plan_commands.changed(plan, given))
        return f"the new test command was not saved:\n{err}" if err else ""

    def set_run_commands(reason: str, setup: str | None = None, test: str | None = None, start: str | None = None,
                         ready: str | None = None, smoke: str | None = None) -> str:
        asked = zip(plan_commands.KEYS, (setup, test, start, ready, smoke), strict=True)
        given = {k: str(v).strip() for k, v in asked if v is not None}
        if not str(reason).strip():
            return "error: say why the current command is wrong (reason)"
        if not given:
            return f"error: give the command(s) to change: {', '.join(plan_commands.KEYS)}"
        plan = store.load(pid).get("plan") or {}
        old = plan_commands.of(plan)
        given = {k: v for k, v in given.items() if v != old[k]}
        if not given:
            return "the run commands are unchanged\n\n" + run_app()
        if err := plan_commands.refuse(old, given) or trial(plan, given):
            return f"error: {err}"
        store.mutate(pid, lambda p: p.update(plan=plan_commands.changed(p["plan"], given)))
        done = plan_commands.diff(old, given)
        store.emit(pid, "info", f"{role} changed the run commands ({done}): {reason}")
        return f"run commands changed ({done})\n\n" + run_app()

    return set_run_commands


# The skill a ticket's worker starts with, next to `implement`: by the supervisor's diagnosis, by the gate the ticket
# or fix is about, else debugging once QA sent the ticket back twice.
DIAGNOSED = {"environment": "environment", "code": "debugging", "tests": "debugging",
             "plan": "run-commands"}
GATES = {"run": "run-commands", "quality": "quality", "structure": "quality", "tests": "debugging"}


def start_skills(p: dict, ref: tuple[str, str] | None) -> list[str]:
    t = tickets.get(p, ref[1]) if ref is not None and ref[0] == "ticket" else None
    found = []
    if t is not None:
        m = re.match(r"Diagnosis \((\w+)\)", ticket_thread.latest_diagnosis(t))
        found.append(DIAGNOSED.get(m.group(1), "") if m else "")
        found.append(GATES.get(str(t.get("key") or "").removeprefix("gate:"), ""))
        if t.get("reopens", 0) >= 2 and not any(found):
            found.append("debugging")
    designed = ["designed-code"] if (p.get("stub_plan") or {}).get("stubs") else []  # offered with its disputes
    return ["implement", *designed, *dict.fromkeys(x for x in found if x)]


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


def context(p: dict, focus: list[str] | None = None) -> str:
    """Full text for the requirements this task serves; one-line titles for the rest (they are still verified)."""
    wanted = set(focus or [])
    if wanted:
        full = "\n\n".join(req_brief(r) for r in p["requirements"] if r["id"] in wanted)
        others = "\n".join(f"- {r['id']}: {r['title']}" for r in p["requirements"] if r["id"] not in wanted)
        reqs = f"REQUIREMENTS FOR THIS TASK:\n{full}\n\nOTHER REQUIREMENTS (do not break them):\n{others or '-'}"
    else:
        reqs = f"ALL REQUIREMENTS:\n{all_reqs(p)}"
    return (f"{basics(p, p['plan']['contract'])}{reqs}\n\n{check_commands(p, wanted)}\n\n"
            f"CURRENT FILES:\n{file_tree(p['id'])}{knowledge(p)}")


def basics(p: dict, contract_text: str) -> str:
    """What every worker needs of the project: what it is, its stack, commands and contract."""
    return (f"Project: {p['name']}\n{p['description']}\n\nStack: {p['plan']['stack']}\n"
            f"Setup command: {p['plan']['setup_command']}\n{commands(p['plan'])}\n\n"
            f"CONTRACT:\n{contract_text}\n\n")


def check_commands(p: dict, wanted: set[str]) -> str:
    """The acceptance check commands of the requirements `wanted` (empty: all of them)."""
    checks = [f"- {r['id']}: `{r['check']['command']}`" for r in p["requirements"]
              if (r.get("check") or {}).get("command") and (not wanted or r["id"] in wanted)]
    return f"ACCEPTANCE CHECK COMMANDS:\n{chr(10).join(checks) or '(none for this task)'}"


def knowledge(p: dict) -> str:
    """The project's notes, mockups, the user's guidance and the development guidance for a builder."""
    return f"{notes.context(p['id'])}{mockups.context(p['id'])}{user_notes(p)}{guidance.prompt(p, 'builder')}"


class Builder(ToolAgent):
    """A worker. role: "builder:TKT-3"; ref: what it works on, ("ticket", id) or ("story", id).
    finish_gate() -> (passed, refusal or what passed) runs when it calls finish; run_checks() -> (passed, what ran)
    runs the same checks without finishing, and checks lists them for its task.
    dispute(requirement, reason) -> the verifier's answer.
    design: in a project designed as stubs, {"dispute_signature": ..., "dispute_test": ...}, each (stub, reason) ->
    the answer of the designer or the Verifier. Such a worker keeps the design."""
    name = "builder"
    skills = ("implement",)
    tools = TOOLS
    access, guard, job = "builder", True, "work"
    options: ClassVar = {"lean": True, "last_call": True}  # at the step limit the work is reported and checked

    def __init__(self, pid: str, role: str = "builder", instruction: str = "", focus: list[str] | None = None,
                 ref: tuple[str, str] | None = None, *, finish_gate: Callable[[], tuple[bool, str]] | None = None,
                 dispute: Callable[[str, str], str] | None = None,
                 run_checks: Callable[[], tuple[bool, str]] | None = None, checks: str = "",
                 by_hand: Callable[[str], str] | None = None,
                 design: dict[str, Callable[[str, str], str]] | None = None,
                 write_gate: Callable[[str, str], str] | None = None, **kw):
        super().__init__(pid, **kw)
        self.write_gate = write_gate  # what this ticket may not write: (path, text) -> "" or the refusal
        self.by_hand = by_hand  # an acceptance check typed into the shell, run as the gate runs it
        self.role, self.instruction, self.focus, self.ref = role, instruction, focus, ref
        self.design = design or {}
        self.tid = ref[1] if ref is not None and ref[0] == "ticket" else ""
        self.clock = task_tools.StatusClock(config.WORKER_STATUS_MINUTES) if self.tid else None
        self.finish_gate, self.dispute, self.checks, self.gate_listing = finish_gate, dispute, run_checks, checks
        self.disputes: Counter[str] = Counter()
        self.last_failure: set[str] = set()  # what the finish gate refused last
        self.last_regressed: set[str] = set()  # the regressions the checks showed last (finish or run_checks)
        self.failing_checks: set[str] | None = None  # the locked checks failing last (None: none run yet)

    # ---- its prompt and tools
    def first_skills(self) -> list[str]:
        return [n for n in start_skills(self.project, self.ref)
                if n in self.skills or n in self.toolbox.offered]

    def task(self) -> str:
        gate = (f"\n\n=== WHAT YOUR FINISH CHECKS (run_checks runs it now) ===\n{self.gate_listing}"
                if self.gate_listing else "")
        p = self.project
        return f"{context(p, self.focus)}{self.designed()}{gate}\n\n=== YOUR TASK ===\n{self.instruction}"

    def designed(self) -> str:
        """The stubs of the design, for a worker that has to keep them; '' in a project without a design."""
        found = (self.project.get("stub_plan") or {}).get("stubs") or {}
        if not self.design or not found:
            return ""
        return ("\n\nTHE DESIGN (stubs; their signatures are fixed):\n"
                + "\n\n".join(f"# {name} ({s['state']})\n{s['signature']}" for name, s in sorted(found.items())))

    def tool_names(self) -> list[str]:
        return [*self.tools[:-1], *(["undo_changes", *task_tools.NAMES] if self.tid else []),
                *(["run_checks"] if self.checks is not None else []), self.tools[-1]]

    def hooks(self) -> dict[str, Callable[..., str]]:
        ticket = task_tools.hooks(self.pid, self.role, self.tid, self.clock) if self.tid else {}
        own: dict[str, Callable[..., str]] = {"run_checks": self.run_checks} if self.checks is not None else {}
        if self.by_hand is not None:
            own[CHECK_NAMED] = self.by_hand  # no tool: run_command asks it
        return {"ask_clarification": self.ask_clarification, **ticket, **own, **phase_tool_hooks(self.pid, self.tid)}

    def grants(self) -> dict[str, Callable[..., str]]:
        out = skill_tools(self.pid, self.role)
        if self.dispute is not None:
            out["dispute_check"] = self.dispute_check
        return {**out, **{name: self.dispute_stub(name) for name in self.design}}

    def make_toolbox(self, **limits) -> ToolBox:
        tb = super().make_toolbox(path_check=path_checker(self.pid), **limits)
        tb.on_rewrite, tb.write_gate = self.note_rewrite, self.write_gate
        if self.tid:
            tb.ticket, tb.ticket_start = self.tid, ticketwork.start(self.workspace(), self.tid)
        tb.remind = self.clock.reminder(self.tid) if self.clock is not None else None
        tb.finish_gate = self.check_finish if self.finish_gate is not None else None
        tb.max_refusals = int(config.FINISH_MAX_REFUSALS)
        tb.after = self.after_result
        return tb

    def build(self) -> tuple[dict, ToolBox]:
        """The agent result and its toolbox (report: the finish report, refused: what the gate still refused)."""
        return self.run(), self.toolbox

    # ---- its tools
    def ask_clarification(self, question, assumption="") -> str:
        if self.ref is None:
            return "noted, but there is no ticket or story to attach it to: state your assumption in finish"
        kind, xid = self.ref
        c = store.mutate(self.pid, lambda p: clarify.ask(p, kind, xid, str(question), self.role,
                                                         str(assumption or "")))
        store.emit(self.pid, "clarification", f"{c['id']} {xid}: {c['question']}"
                   + (f" (assuming: {c['assumption']})" if c["assumption"] else " (waiting for the user)"))
        return (f"{c['id']} recorded; continue on your assumption." if c["assumption"] else
                f"{c['id']} sent to the user; this {kind} waits for the answer. Call finish now.")

    def dispute_stub(self, tool: str) -> Callable[..., str]:
        def ask(reason, stub="") -> str:
            name = str(stub).strip()
            if not name:
                return "error: name the stub you dispute, as file:name (THE DESIGN in your task lists them)"
            if self.disputes[f"{tool}:{name}"] >= DISPUTES:
                return (f"error: {name} was reviewed {DISPUTES} times and stays as it is. Work with it as it is; if "
                        f"the requirement itself is unclear, call ask_clarification with the assumption you go on with")
            self.disputes[f"{tool}:{name}"] += 1
            return self.design[tool](name, str(reason))
        return ask

    def dispute_check(self, req_id, reason) -> str:
        rid = str(req_id).strip().upper()
        if self.dispute is None or self.disputes[rid] >= DISPUTES:
            return (f"error: the check of {rid} was reviewed {DISPUTES} times. Change the code so it passes; if the "
                    f"requirement itself is unclear, call ask_clarification with the assumption you go on with")
        if self.failing_checks is None and self.checks is not None:
            return f"error: call run_checks first: a check can be disputed once it fails, and {rid}'s has not run yet"
        if self.failing_checks is not None and rid not in self.failing_checks:
            failing = ", ".join(f"{r} check: FAIL" for r in sorted(self.failing_checks)) or "no locked check fails"
            return NOT_DISPUTABLE.format(rid=rid, failing=failing)
        self.disputes[rid] += 1
        return self.dispute(rid, str(reason))

    def note_rewrite(self, paths: list[str], reason: str) -> None:
        """It says it will rewrite or delete existing code: QA reads that on the ticket."""
        names = ", ".join(f"{x} (a unit test)" if testfiles.is_test_file(x) else x for x in paths)
        text = f"Rewrites or deletes existing code: {names}. Reason: {reason}"
        if self.tid:
            store.mutate(self.pid, lambda p: ticket_thread.comment(p, self.tid, self.role, text))
        store.emit(self.pid, "warn", text, role=self.role)

    def run_checks(self) -> str:
        """The finish gate's checks without finishing: what fails here is not a refused finish."""
        assert self.checks is not None
        passed, text = self.checks()
        self.failing_checks = set(FAILING_CHECK.findall(text))
        if passed:
            return f"{text}\n\nAll of it passes: call finish."
        return (f"{text}\n\nThis would refuse your finish (it did not count as a refused finish). Fix the code, "
                f"never the locked checks.{self.contradiction(text) or ''}")

    def contradiction(self, text: str) -> str:
        """The way out when a requirement that passed before the ticket fails twice in a row ('' otherwise): a
        contradiction between the ticket and that check is the verifier's or the user's to settle."""
        regressed = set(REGRESSED.findall(text))
        again, self.last_regressed = regressed & self.last_regressed, regressed
        if not again:
            return ""
        reqs = ", ".join(sorted(again))
        tb = self.toolbox
        if self.dispute is None or all(self.disputes[r] >= DISPUTES for r in again):
            return CONTRADICTION.format(reqs=reqs, how=ASK)
        skill = "disputed-check"
        how = SETTLE + (tb.t_use_skill(skill) if skill in tb.offered.keys() - tb.started - tb.loaded.keys()
                        else "use the skill `disputed-check` you loaded")
        return CONTRADICTION.format(reqs=reqs, how=how)

    def after_result(self, name: str, out: str) -> str:
        """What a tool's answer is given besides: the skill `mocks`, the first time a test of the run fails on a
        mock."""
        tb = self.toolbox
        if name not in ("run_tests", "run_checks", "run_command") or not MOCK_FAILURE.search(out):
            return ""
        if "mocks" not in tb.offered.keys() - tb.started - tb.loaded.keys():
            return ""
        return MOCKS + tb.t_use_skill("mocks")

    def check_finish(self) -> tuple[bool, str]:
        """The finish gate. A refusal that repeats a regression names the way out of a contradiction; one that
        repeats the last one's reason otherwise brings the skill `debugging`: small models rarely notice by
        themselves that they are going in circles."""
        assert self.finish_gate is not None
        passed, text = self.finish_gate()
        if missing := deps.undeclared(self.toolbox.root, self.toolbox.hand_installed):
            passed, text = False, f"{text}\n{deps.undeclared_note(missing)}"
        self.failing_checks = set(FAILING_CHECK.findall(text))
        keys = set() if passed else set(ticket_failures.failure_keys(text))
        again, self.last_failure = keys & self.last_failure, keys
        if way_out := self.contradiction("" if passed else text):
            return passed, text + way_out
        tb = self.toolbox
        if again and "debugging" in tb.offered.keys() - tb.started - tb.loaded.keys():
            text += (f"\n\nThis is the same failure as last time ({', '.join(sorted(again))}). Follow this now:\n"
                     + tb.t_use_skill("debugging"))
        return passed, text


# A failing test whose failure is the test's own mock. Four of the 30B's five latest runs that ended at the step
# limit were on one: a session mock whose chain was not the code's, a patch on the module that defines a function
# instead of the one that uses it, up to 17 `python -c` scripts with mocks of their own in one run.
MOCK_FAILURE = re.compile(r"Mock object has no attribute|object of type '(?:Magic|Async)?Mock'|<(?:Magic|Async)?Mock "
                          r"|Expected '\w+' to (?:have been|be) (?:called|awaited)|call not found"
                          r"|Expected: (?:not )?(?:called|mock\()|'(?:Magic|Async)?Mock' object (?:is not|has no)")
MOCKS = ("\n\nThis failure is in a Mock or a patch of the test, which is more often set up wrong than the code is. "
         "Follow this now:\n")
