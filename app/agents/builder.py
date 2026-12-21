"""Workers: the base agent (app/agents/base.py) with the skill `implement`, for tickets, plan tasks and fixes.

A worker tests and runs its work with the same phases the verify loop uses. What blocks it, it solves in the same run
with the skill for it: a missing package (environment), a wrong check (disputed-check, the verifier answers at once),
a wrong command of the plan, a ticket that is too big (split-ticket). It is never sent away with a refusal that does
not name what it can do next. app/loop/build.py commits each run.
"""
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

from ..core import config, guidance, store
from ..project import clarify, feature_plan, mockups, notes, plan_commands, tickets
from ..project.stories import lines
from ..workspace import deps, phases, plancheck, quality, sandbox, structure, testfiles, ticketwork
from ..domain import criteria, leaves
from . import context as leaf
from . import devops, task_tools
from .base import ToolAgent
from .briefs import all_reqs, commands, file_tree, req_brief, user_notes
from .tools import CHECK_NAMED, PLAYBOOK_FILES, ToolBox, digest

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


def missing_hint(output: str, ws: Path) -> str:
    """What to do about packages the output says are not installed, '' when none are."""
    missing = phases.missing_modules(output, ws)
    if not missing:
        return ""
    return (f"\nNOT INSTALLED: {', '.join(missing)}. Add it to the project's dependency file (requirements.txt, "
            "pyproject.toml, package.json): Loopsmith installs that file in every sandbox before the tests. "
            + ("Installing it by hand is lost with the sandbox; an OS package or tool goes into the playbooks (skill "
               "`environment`)." if devops.on() else "Then run the tests again."))


def playbooks_hint(pid: str, tid: str) -> str:
    """Said when a run fails on a sandbox whose playbooks failed, and ticket `tid` changed them: TKT-11's leaf run had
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
            shown = phases.summary("run", r)
            first = playbooks_hint(pid, tid).strip() if playbooks_failed(shown) else ""
            return (f"FIRST: {first}\n\n" if first else "") + shown + setup_hint(r)
        return f"run: PASS: {r['detail']}\nsmoke output:\n{r['output'][-2000:]}"

    def run_quality():
        p = store.load(pid)
        res = quality.analyze(store.workspace(pid), store.lsdir(pid), p,
                              tests=None, make_baseline=False)
        return quality.summary(res, 40) + "\n(coverage is measured in verification rounds, not here)"

    return {"run_tests": run_tests, "run_app": run_app, "run_quality": run_quality}


SETUP_FAILED = ("\nThis is the plan's setup command, not your code. Files in .loopsmith/ only show the plan: load the "
                "skill `run-commands` and correct it with set_run_commands(setup=...).")


def setup_hint(run: dict) -> str:
    """What to do when a run failed at the plan's setup command, or the app answered 404 where the plan's ready check
    probes; '' otherwise."""
    if run.get("passed") is not False:
        return ""
    return SETUP_FAILED if run.get("stage") == "setup" else ready_hint(run)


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
DIAGNOSED = {"environment": "environment", "too_big": "split-ticket", "code": "debugging", "tests": "debugging",
             "plan": "run-commands"}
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


def context(p: dict, focus: list[str] | None = None, later: set[str] | None = None) -> str:
    """Full text for the requirements this task serves; one-line titles for the rest (they are still verified).
    later: criteria a later feature delivers, marked as such (feature_plan.later_criteria)."""
    wanted = set(focus or [])
    if wanted:
        full = "\n\n".join(req_brief({**r, "later_criteria": sorted(later or ())}) for r in p["requirements"]
                           if r["id"] in wanted)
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


def leaf_context(p: dict, t: dict, ws: Path, later: set[str]) -> tuple[str, set[str]]:
    """context() for a spec'd leaf: the project's basics with the leaf's part of the contract, and its bundle
    (app/agents/context.py) in place of the requirements and the file tree. Also the files it gave in full."""
    head = basics(p, leaf.contract(t))
    own = {criteria.requirement(c) for c in t.get("criteria") or []}
    rest = f"\n\n{check_commands(p, own)}{knowledge(p)}"
    text, shown = leaf.bundle(p, t, ws, later, leaf.BUDGET - leaf.tokens(head + rest))
    return f"{head}{text}{rest}", shown


# A small model split a ticket twenty seconds after reading it, before writing a line: three junk follow-up tickets.
SPLIT_TOO_EARLY = ("error: too early to split: nobody has written a file for {tid} yet, so nothing shows that it is "
                   "too big. Build it now: write its first \"Done when\" test with write_file, then the code that test "
                   "needs (write_file, edit_file), and call run_tests. split_ticket is for work that turned out to be "
                   "more than one run can do")


# After the 8B leaves failed on TKT-44, TKT-46 and TKT-57 they split them into eleven follow-ups from their own to-do
# lists ("Re-run tests and verify", "Ensure PostgreSQL is running"), each a full ticket for the builder model.
# 13 of the 71 runs of the recipe manager's 8B leaf model answered a failing test by rewriting requirements.txt, up to
# 34 times in one run, with packages and versions that do not exist (jose==1.0.0, fastapi==0.21.0, rate-limiter):
# after that the install failed too. The failures were in the ticket's own files (a test file that did not parse, a
# module of the project that was not there yet).
ENV_NOT_HERE = ("error: not for this run: {what} is the project's packages and sandboxes, which this run does not "
                "change. A failing test is almost always in your ticket's own files: the lines that start with `E` in "
                "the latest test result give the file and the line. `No module named ...` for a module of this "
                "project (src..., app...) means that file is missing or misspelled: create it with write_file or "
                "correct the import. Only when a package from outside the project is missing: say which one in one "
                "sentence with write_comment, then call finish. The next run on this ticket installs it")
# Of the 176 run_quality calls of the recipe manager's runs, 162 were a leaf model's: one run called it 13 times in
# three minutes, each answered with the whole project's findings (1116 lint errors, a file the layout wants and the
# project never had), and ended without a change to its ticket's files.
QUALITY_NOT_HERE = ("error: not for this run: the quality and structure checks cover the whole project and are "
                    "judged for the feature, not for this ticket. Nothing in them refuses your finish. What your "
                    "finish is held to is listed in your task: make your \"Done when\" tests pass (edit_file, then "
                    "run_tests), then call finish.")
SPLIT_NOT_HERE = ("error: this run cannot split {tid}: whether a ticket is too big is decided by the next run on it, "
                  "on the stronger model. Do one piece now: make one of its \"Done when\" tests pass with small "
                  "edits (edit_file, then run_tests). When you get no further, call finish and say in the summary "
                  "what works and what is still open: the next run continues from your changes and your report")


class Builder(ToolAgent):
    """A worker. role: "builder:TKT-3", "fixer:REQ-1"; ref: what it works on, ("ticket", id) or ("story", id).
    finish_gate() -> (passed, refusal or what passed) runs when it calls finish; run_checks() -> (passed, what ran)
    runs the same checks without finishing, and checks lists them for its task.
    dispute(requirement, reason) -> the verifier's answer.
    design: in a project designed as stubs, {"dispute_signature": ..., "dispute_test": ...}, each (stub, reason) ->
    the answer of the designer or the Verifier. Such a worker keeps the design and does not split its ticket: the
    stubs are the pieces of the work."""
    name = "builder"
    skills = ("implement",)
    tools = TOOLS
    access, guard, job = "builder", True, "work"
    options: ClassVar = {"lean": True, "last_call": True}  # at the step limit the work is reported and checked

    def __init__(self, pid: str, role: str = "builder", instruction: str = "", focus: list[str] | None = None,
                 ref: tuple[str, str] | None = None, *, finish_gate: Callable[[], tuple[bool, str]] | None = None,
                 dispute: Callable[[str, str], str] | None = None,
                 run_checks: Callable[[], tuple[bool, str]] | None = None, checks: str = "",
                 standing: Callable[[], str] | None = None, by_hand: Callable[[str], str] | None = None,
                 design: dict[str, Callable[[str, str], str]] | None = None, **kw):
        super().__init__(pid, **kw)
        self.by_hand = by_hand  # an acceptance check typed into the shell, run as the gate runs it
        self.standing = standing  # where a leaf's own tests stand before its first step (loop/finish_gate.standing)
        self.role, self.instruction, self.focus, self.ref = role, instruction, focus, ref
        self.design = design or {}
        self.tid = ref[1] if ref is not None and ref[0] == "ticket" else ""
        self.clock = task_tools.StatusClock(config.WORKER_STATUS_MINUTES) if self.tid else None
        self.finish_gate, self.dispute, self.checks, self.gate_listing = finish_gate, dispute, run_checks, checks
        self.disputes: Counter[str] = Counter()
        self.last_failure: set[str] = set()  # what the finish gate refused last
        self.last_regressed: set[str] = set()  # the regressions the checks showed last (finish or run_checks)
        self.failing_checks: set[str] | None = None  # the locked checks failing last (None: none run yet)
        if self.tid and leaf.is_leaf(tickets.get(self.project, self.tid)):
            self.max_steps = leaf.LEAF_STEPS  # a leaf that needs more is too big: split_ticket

    # ---- its prompt and tools
    def first_skills(self) -> list[str]:
        return [n for n in start_skills(self.project, self.role, self.ref)
                if n in self.skills or n in self.toolbox.offered]

    def task(self) -> str:
        gate = (f"\n\n=== WHAT YOUR FINISH CHECKS (run_checks runs it now) ===\n{self.gate_listing}"
                if self.gate_listing else "")
        p = self.project
        t = tickets.get(p, self.tid) if self.tid else None
        feature = next((x for x in (p.get("plan") or {}).get("features") or [] if t and x["id"] == t["feature"]), None)
        later = feature_plan.later_criteria(p["plan"], feature) if feature else set()
        if t is not None and leaf.is_leaf(t):
            text, shown = leaf_context(p, t, self.workspace(), later)
            self.toolbox.known = self.known(shown)
            self.toolbox.known_as = f"{t['id']} bundle"
            return f"{text}{self.designed()}{gate}{self.stands()}\n\n=== YOUR TASK ===\n{self.instruction}"
        return f"{context(p, self.focus, later)}{self.designed()}{gate}\n\n=== YOUR TASK ===\n{self.instruction}"

    def stands(self) -> str:
        """The section of a leaf's task that says where its own tests stand now; '' when the loop gave no way to
        run them, or running them failed (the worker then runs them itself, as before)."""
        if self.standing is None:
            return ""
        try:
            said = self.standing()
        except Exception as e:  # a sandbox that is not there yet, a command that cannot run: no reason not to build
            store.emit(self.pid, "warn", f"{self.tid}: its tests could not be run before the worker's first step "
                                         f"({str(e)[:200]})", role=self.role)
            return ""
        return f"\n\n{said}" if said else ""

    def known(self, files: set[str]) -> dict[str, str]:
        """The files its bundle gave in full, by digest: read_file says so instead of repeating one unchanged."""
        ws = self.workspace()
        return {rel: digest((ws / rel).read_text(errors="replace")) for rel in files if (ws / rel).is_file()}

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
        if self.role.startswith("leaf:"):  # the environment is not a leaf model's to change (ENV_NOT_HERE), and
            out.pop("write_playbook", None)  # the project's quality not its to judge (QUALITY_NOT_HERE)
            out.pop("run_quality", None)
        if self.dispute is not None:
            out["dispute_check"] = self.dispute_check
        # a leaf's run cannot split: not offered, not refused 70 times (the next run on the ticket decides that);
        # nor can a worker in a designed project: the stubs are the pieces
        if self.tid and not self.role.startswith("leaf:") and not self.design:
            out["split_ticket"] = self.split_ticket
        return {**out, **{name: self.dispute_stub(name) for name in self.design}}

    def make_toolbox(self, **limits) -> ToolBox:
        tb = super().make_toolbox(path_check=path_checker(self.pid), **limits)
        tb.on_rewrite = self.note_rewrite
        if self.tid:
            tb.ticket, tb.ticket_start = self.tid, ticketwork.start(self.workspace(), self.tid)
        tb.remind = self.clock.reminder(self.tid) if self.clock is not None else None
        tb.finish_gate = self.check_finish if self.finish_gate is not None else None
        tb.max_refusals = int(config.FINISH_MAX_REFUSALS)
        tb.after = self.after_result
        if self.tid and self.role.startswith("leaf:"):
            tb.withheld["split_ticket"] = SPLIT_NOT_HERE.format(tid=self.tid)
        t = (tickets.get(store.load(self.pid), self.tid) or {}) if self.tid else {}
        tb.done_by = leaves.tests_by_file(t) if leaves.is_spec(t) else {}  # where QA runs them: they stay there
        if self.tid and self.role.startswith("leaf:"):
            tb.own = leaves.footprint(t) if leaves.is_spec(t) else None  # the rest it edits, it does not rewrite
        if self.role.startswith("leaf:"):
            tb.withheld["write_playbook"] = tb.withheld["environment"] = ENV_NOT_HERE.format(what="the environment")
            tb.withheld["run_quality"] = tb.withheld["quality"] = QUALITY_NOT_HERE
            tb.locked = {f: ENV_NOT_HERE.format(what=f) for f in sorted(devops.DEP_FILES | PLAYBOOK_FILES)}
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

    def split_ticket(self, keep, rest) -> str:
        t = tickets.get(store.load(self.pid), self.tid) or {}
        if self.role.startswith("leaf:"):  # not offered to it (grants), and refused all the same
            return SPLIT_NOT_HERE.format(tid=self.tid)
        if not self.toolbox.changes and not (t.get("failures") or t.get("attempts") or t.get("reopens")):
            return SPLIT_TOO_EARLY.format(tid=self.tid)
        try:
            made = store.mutate(self.pid, lambda p: tickets.split(p, self.tid, lines(keep), lines(rest), self.role))
        except ValueError as e:
            return f"error: {e}"
        ids = ", ".join(t["id"] for t in made)
        store.emit(self.pid, "info", f"{self.tid} split by its worker: the rest is in {ids}", role=self.role)
        return f"{self.tid} now covers only what you keep; follow-up tickets: {ids}. Finish your part."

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
            store.mutate(self.pid, lambda p: tickets.comment(p, self.tid, self.role, text))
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
        keys = set() if passed else set(tickets.failure_keys(text))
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


CONTRADICTED = "it is a contradiction: do not edit around it"  # in CONTRADICTION, which check_finish adds


def is_contradiction(refusal: str) -> bool:
    """Whether a refused finish ended on a suspected contradiction (check_finish named the way out): a regression
    that failed again, which the worker neither undid nor settled. Its ticket goes to the user, not to a stronger
    model (app/domain/ladder.py)."""
    return CONTRADICTED in (refusal or "")
