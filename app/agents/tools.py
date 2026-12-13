"""Sandboxed file/shell tools the agents use. Everything is confined to the project workspace."""
import difflib
import json
import re
from collections.abc import Callable
from pathlib import Path

from ..core import config
from ..workspace import longrun, structure, treeguard
from ..workspace.shell import IGNORE_DIRS, PROTECTED, run_shell
from ..project.skills import Skill
from ..project.stories import lines



# List parameters are plain text on purpose: local models (qwen3-coder via Ollama) often emit broken XML for
# array arguments, which the server cannot parse. Handlers accept real lists too (see stories.lines() / stories.ids()).
def _lines(description: str = "") -> dict:
    return {"type": "string", "description": f"{description + ' ' if description else ''}(one item per line)"}


def _ids(description: str) -> dict:
    return {"type": "string", "description": f"{description} (comma-separated, e.g. REQ-1, REQ-2)"}


def _fn(name, description, props, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": props, "required": required}}}


DIAGNOSIS_CATEGORIES = ("code", "tests", "environment", "requirement", "too_big", "needs_user")

DEFS = {
    "list_files": _fn("list_files", "List files in the workspace (recursive tree).",
                      {"path": {"type": "string", "description": "Directory, default '.'"},
                       "depth": {"type": "integer", "description": "Max depth, default 3"}}, []),
    "read_file": _fn("read_file", "Read a text file with line numbers.",
                     {"path": {"type": "string"},
                      "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"]),
    "write_file": _fn("write_file", "Create a file with its full content. Change existing files with edit_file: "
                      "replacing most of an existing file needs allow_rewrite first.",
                      {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    "edit_file": _fn("edit_file", "Update or insert code: replace an exact, unique snippet in a file (to insert, "
                     "repeat an anchor line in `new` with the added code). Read the file first. Keep each edit small "
                     "and focused.",
                     {"path": {"type": "string"}, "old": {"type": "string", "description": "Exact text to replace"},
                      "new": {"type": "string"}}, ["path", "old", "new"]),
    "search": _fn("search", "Regex search across workspace files. Returns file:line: text.",
                  {"pattern": {"type": "string"}, "path": {"type": "string"}}, ["pattern"]),
    "run_command": _fn("run_command",
                       "Run a shell command in the workspace root (bash). Use it to install deps, build, and run "
                       "tests. Never start long-running servers in the foreground (they are stopped after a few "
                       "seconds): use run_app, or start and query in one bounded command: "
                       "`timeout 30 bash -c '<server> & sleep 3; curl -s localhost:PORT/'`. "
                       "GUI apps show on a virtual desktop the user can watch (DISPLAY is set); "
                       "`browser <url>` opens a page there.",
                       {"command": {"type": "string"},
                        "timeout": {"type": "integer", "description": f"Seconds, default {config.COMMAND_TIMEOUT}"}},
                       ["command"]),
    "run_tests": _fn("run_tests",
                     "TEST: run the project's own unit/integration test suite (the plan's test command). Does not "
                     "start the app. Returns pass/fail and the failures.",
                     {"target": {"type": "string",
                                 "description": "Optional: a test file or filter to run instead of the whole suite "
                                                "(it replaces the test paths of the command)"}}, []),
    "run_app": _fn("run_app",
                   "RUN: exactly as the run gate does, in the run gate's sandbox (base + prod playbooks, not your "
                   "own): the plan's setup command, then start the app in the background, wait until it is ready, "
                   "run the smoke command and always stop it. Returns where it failed (setup/start/ready/smoke) plus "
                   "the app log. Separate from testing.",
                   {}, []),
    "set_run_commands": _fn("set_run_commands",
                            "Correct the plan's run commands (what run_app and the run gate use) when they are "
                            "wrong for the app, e.g. the ready probe asks for a URL the app does not serve, or the "
                            "port does not match. Give only the commands to change. Not for hiding a broken app: a "
                            "command cannot be removed or replaced by a no-op. Runs run_app right away.",
                            {"reason": {"type": "string", "description": "why the current command is wrong"},
                             "start": {"type": "string"}, "ready": {"type": "string"}, "smoke": {"type": "string"}},
                            ["reason"]),
    "run_quality": _fn("run_quality",
                       "Static analysis against the quality goals and structure rules: lint, format, types, "
                       "complexity, function/file length, duplication, security, secrets, suppressions.", {}, []),
    "finish": _fn("finish", "Call when your task is complete (or you are blocked). Summarise what you did; "
                            "workers also report tests, results, limitations and open issues.",
                  {"summary": {"type": "string", "description": "what changed and how it works"},
                   "tests_run": _lines("commands you ran"),
                   "test_results": {"type": "string", "description": "what they showed (pass/fail counts)"},
                   "known_limitations": _lines(), "open_issues": _lines()},
                  ["summary"]),
    "ask_clarification": _fn("ask_clarification",
                             "Report missing information instead of guessing. With an assumption you continue on it "
                             "and the user can correct it later; without one your ticket waits for the user's answer "
                             "(then call finish).",
                             {"question": {"type": "string"},
                              "assumption": {"type": "string",
                                             "description": "what you assume meanwhile; omit when you cannot go on"}},
                             ["question"]),
    "use_skill": _fn("use_skill",
                     "Load a skill from the MORE SKILLS list: its instructions, and the tools it brings along.",
                     {"name": {"type": "string"}}, ["name"]),
    "allow_rewrite": _fn("allow_rewrite",
                         "Say that existing code has to go, before you delete a file or replace most of it (with "
                         "write_file, edit_file or run_command). Not needed for new files, moves and small edits. QA "
                         "reads the reason. Never to drop a test because it fails.",
                         {"paths": _lines("the files you will rewrite or delete"),
                          "reason": {"type": "string", "description": "why the code cannot stay"}},
                         ["paths", "reason"]),
    "split_ticket": _fn("split_ticket",
                        "Keep a part of your ticket and hand the rest to follow-up tickets.",
                        {"keep": _lines("what this ticket now covers: its 'done when' notes"),
                         "rest": _lines("the follow-up tickets in build order, each 'Title: what to do'")},
                        ["keep", "rest"]),
    "submit_diagnosis": _fn(
        "submit_diagnosis",
        "Your diagnosis of why the ticket keeps failing. It is posted to the ticket and the next worker follows it.",
        {"cause": {"type": "string", "description": "the root cause, concretely (files, functions, tests)"},
         "category": {"type": "string", "enum": ["code", "tests", "environment", "requirement", "too_big",
                                                 "needs_user"],
                      "description": "code: the implementation is wrong; tests: unit tests contradict each other or "
                                     "the contract; environment: a package or tool is missing; requirement: the "
                                     "ticket asks for something that contradicts the contract; too_big: the ticket "
                                     "cannot be done in one run; needs_user: only the user can decide"},
         "plan": {"type": "string", "description": "numbered steps for the next worker: what to change where, and "
                                                   "what to leave alone"},
         "evidence": {"type": "string", "description": "what you ran or read that shows it"},
         "question": {"type": "string", "description": "needs_user only: the question the user must answer"}},
        ["cause", "category", "plan"]),
    "dispute_check": _fn("dispute_check",
                         "Use ONLY if an acceptance check is itself wrong (contradicts the requirement or contract). "
                         "An independent verifier reviews it right away and answers: revised, or upheld "
                         "with the reason. You cannot edit checks yourself.",
                         {"req_id": {"type": "string"}, "reason": {"type": "string"}}, ["req_id", "reason"]),
    "register_check": _fn("register_check",
                          "Register the shell command that verifies a requirement. Exit code 0 means PASS. "
                          "Registering again for the same req_id replaces the previous check.",
                          {"req_id": {"type": "string"},
                           "command": {"type": "string", "description": "Run from the workspace root"},
                           "description": {"type": "string"}}, ["req_id", "command"]),
    "create_ticket": _fn("create_ticket",
                         "Add a ticket to this feature's backlog. Returns its id (use it in depends_on or parent "
                         "of later tickets).",
                         {"title": {"type": "string"},
                          "type": {"type": "string", "enum": ["story", "task", "chore"]},
                          "description": {"type": "string",
                                          "description": "What to build and where: files, functions, contract parts"},
                          "acceptance": _lines("Done when ... (observable outcomes)"),
                          "story": {"type": "string",
                                    "description": "REQUIRED: the id of the user story of this feature it belongs to "
                                                   "(US-n); a sub-task may leave it empty to take its parent's"},
                          "requirements": _ids("Requirement ids this ticket serves"),
                          "depends_on": _ids("REQUIRED when this ticket needs another ticket's work: the ids of its "
                                             "DIRECT prerequisites only (they must be done before it starts)"),
                          "parent": {"type": "string",
                                     "description": "Ticket id this one is a sub-task of (any type, any depth)"}},
                         ["title", "type", "description"]),
    "read_task": _fn("read_task",
                     "Read a ticket: title, description, done-when criteria, user stories, where it sits in the tree "
                     "and its sub-tasks. Without an id it reads your own ticket.",
                     {"ticket": {"type": "string", "description": "Ticket id (TKT-n); empty for your own ticket"}}, []),
    "read_comments": _fn("read_comments",
                         "Read a ticket's comment thread, oldest first: remarks from the user and teammates, earlier "
                         "workers' finish reports and what QA found. Without an id it reads your own ticket's thread.",
                         {"ticket": {"type": "string", "description": "Ticket id (TKT-n); empty for your own ticket"}},
                         []),
    "write_comment": _fn("write_comment",
                         "Write a comment on your ticket's thread: answer a question or remark from the user or a "
                         "teammate, or leave a note for whoever works on the ticket next.",
                         {"text": {"type": "string"}}, ["text"]),
    "write_env_script": _fn("write_env_script",
                            "Save the idempotent bash script that installs everything this project needs in the "
                            "sandbox. It is re-run whenever the sandbox is recreated.",
                            {"content": {"type": "string", "description": "the whole script"}}, ["content"]),
    "save_analysis": _fn("save_analysis",
                         "Save your analysis of the codebase (markdown, every section). Every later agent reads it.",
                         {"content": {"type": "string", "description": "the whole analysis"}}, ["content"]),
    "list_tickets": _fn("list_tickets", "List the tickets of this feature with their status.", {}, []),
    "submit_verdict": _fn("submit_verdict",
                          "Submit your verdict: PASS (passed=true), FAIL (passed=false), or NEEDS REVIEW "
                          "(needs_review=true) when you cannot verify it for lack of information or environment.",
                          {"passed": {"type": "boolean"},
                           "needs_review": {"type": "boolean"},
                           "missing": {"type": "string", "description": "NEEDS REVIEW: what you would need to know"},
                           "repro_steps": _lines("FAIL: steps that reproduce the defect"),
                           "evidence": {"type": "string", "description": "Concrete evidence: files, lines, outputs"},
                           "fix_instructions": {"type": "string",
                                                "description": "If failed: precise instructions for the builder"},
                           "check_is_wrong": {"type": "boolean",
                                              "description": "True if the automated check itself is invalid"}},
                          ["passed", "evidence"]),
}

# The mockup agent's tools (handlers in designer.tool_hooks: they write only under docs/mockups/).
DEFS.update({
    "list_mockups": _fn("list_mockups", "List the project's UI mockups with their open markups.", {}, []),
    "read_mockup": _fn("read_mockup", "Read a mockup: its HTML and the user's open markups (numbered).",
                       {"name": {"type": "string"}}, ["name"]),
    "save_mockup": _fn(
        "save_mockup",
        "Create or replace a UI mockup: ONE self-contained HTML document (inline <style>, no scripts, no external "
        "files; use realistic sample content). Saved to docs/mockups/<name>.html.",
        {"name": {"type": "string", "description": "short kebab-case name, e.g. login-screen"},
         "html": {"type": "string", "description": "the complete HTML document"},
         "title": {"type": "string", "description": "human title of the screen"},
         "stories": _ids("User story ids the screen serves"),
         "resolved": _ids("Numbers of the markups this version addresses (e.g. 1, 3)")},
        ["name", "html"]),
})

DEFS.update({
    "list_requirements": _fn("list_requirements", "Show the current requirements specification.", {}, []),
    "upsert_requirement": _fn(
        "upsert_requirement",
        "Create a requirement (a verifiable fact; omit id) or update one (give its id; fields you omit stay "
        "unchanged). User stories are written with upsert_story. "
        "acceptance_criteria: one concrete, observable criterion per line.",
        {"id": {"type": "string", "description": "e.g. REQ-3; omit to create"},
         "title": {"type": "string"}, "description": {"type": "string"},
         "acceptance_criteria": _lines("concrete, observable criteria"),
         "verification": {"type": "string", "enum": ["automated", "review"]},
         "priority": {"type": "string", "enum": ["must", "should", "could"]},
         "kind": {"type": "string", "enum": ["functional", "non_functional"]}},
        []),
    "delete_requirement": _fn("delete_requirement", "Delete a requirement by id.",
                              {"id": {"type": "string"}}, ["id"]),
    "upsert_story": _fn("upsert_story",
                        "Create a user story (omit id) or update one (give its id; fields you omit stay unchanged). "
                        "acceptance_criteria creates a linked requirement holding them.",
                        {"id": {"type": "string", "description": "e.g. US-2; omit to create"},
                         "title": {"type": "string"}, "as_a": {"type": "string"}, "i_want": {"type": "string"},
                         "so_that": {"type": "string"},
                         "requirements": _ids("Existing requirement ids this story delivers"),
                         "acceptance_criteria": _lines("for a new requirement linked to this story"),
                         "edge_cases": _lines()},
                        []),
    "hand_over_to_realist": _fn("hand_over_to_realist",
                                "Hand the product concept to the Realist, who turns it into scored user stories. "
                                "Call it only after the user agreed that discovery is done.",
                                {"note": {"type": "string",
                                          "description": "what the user agreed, e.g. open questions they accept"}},
                                []),
    "resolve_concern": _fn("resolve_concern",
                           "Mark one of the Realist's concerns as resolved: it is removed and the resolution is added "
                           "to the concept's decisions. Call it only with the user's decision.",
                           {"number": {"type": "integer", "description": "the concern's number (from 1)"},
                            "resolution": {"type": "string", "description": "what the user decided"}},
                           ["number", "resolution"]),
    "raise_concern": _fn("raise_concern",
                         "Add a concern: a risky, unrealistic, ambiguous or conflicting part of the stories, "
                         "requirements or concept that the user must decide on.",
                         {"concern": {"type": "string", "description": "the concern, in one or two sentences"}},
                         ["concern"]),
    "rescore_stories": _fn("rescore_stories",
                           "Run the Realist over the whole concept again: it rewrites and rescores every user story "
                           "and requirement and replaces the concerns. Call it only when the user agreed.",
                           {"note": {"type": "string", "description": "what the user agreed, briefly"}},
                           []),
    "start_implementation": _fn("start_implementation",
                                "Start building: the build loop runs in the background and posts its progress to a "
                                "new Implementation chat. Call it only when the user asked to start.",
                                {"note": {"type": "string", "description": "what the user asked for, briefly"}},
                                []),
    "update_concept": _fn("update_concept",
                          "Update the product concept. Fields you give replace the current value; omit the rest.",
                          {"problem": {"type": "string"},
                           **{k: _lines() for k in ("goals", "functionality", "constraints", "open_questions",
                                                    "decisions")}},
                          []),
    "ask_user": _fn("ask_user",
                    "Ask the user questions as a card with inputs. Ends your turn: the chat waits until the user "
                    "answers, and their answers come back as their next message. One question per line, the input "
                    "kind in brackets: [one: A | B | C] radio buttons, [many: A | B | C] checkboxes, [text] a free "
                    "answer. Choice questions also accept a free 'other' answer.",
                    {"questions": {"type": "string", "description":
                                   "e.g.\nFloats or integers only? [one: Integers only | Floats too]\n"
                                   "Which other operations? [many: Multiply | Divide | Power]\n"
                                   "What should the command be called? [text]"},
                     "intro": {"type": "string", "description": "optional one-line lead-in shown above the card"}},
                    ["questions"]),
    "mark_no_input_needed": _fn("mark_no_input_needed",
                                "Mark that this turn leaves the user nothing to answer or decide, so the chat "
                                "stops showing 'Waiting for you'. Call it on your own whenever no question is open.",
                                {"reason": {"type": "string", "description": "why nothing is open, briefly"}}, []),
    "mark_input_needed": _fn("mark_input_needed",
                             "Undo mark_no_input_needed: the user needs to answer or decide something after all.",
                             {"question": {"type": "string", "description": "what the user needs to answer"}}, []),
    "save_knowledge": _fn("save_knowledge",
                          "Save a project note to docs/notes/<name>.md (decisions, conventions, domain facts, "
                          "glossary, constraints). All future agents read it. Same name overwrites.",
                          {"name": {"type": "string", "description": "short file name, e.g. 'auth-decision'"},
                           "content": {"type": "string", "description": "markdown"}}, ["name", "content"]),
})

TERMINAL = {"finish", "submit_verdict", "submit_diagnosis", "ask_user"}


def _str_list(v) -> list[str]:
    return lines(v)


# Workers build on existing code. A change that takes away most of a file that was there when the run started is nearly
# always real code replaced by a stub (it happened when agents treated a cloned repo as a new project), so it is
# refused until the agent says why (allow_rewrite). The same rule for write_file, edit_file and shell commands; small
# files and the run's own new ones are free.
REWRITE_MIN_LINES = 10
REWRITE_SHARE = 0.5  # the most of an existing file's words that may go without a reason
REWRITE_HINT = ("If the code really has to go, call allow_rewrite with the path and the reason, then do it again. "
                "Otherwise keep it and change only what your task needs.")


# Reviewers never change the repository's state; the files a command changed are put back (ToolBox guard).
_GIT_WRITE = re.compile(r"\bgit(\s+-[cC]\s+\S+|\s+--?\S+)*\s+(commit|reset|checkout|switch|restore|stash|merge|rebase|"
                        r"clean|add|apply|am|cherry-pick|revert|pull|push)\b")
_FILE_WRITE = re.compile(r"(\brm\b|\bmv\b|\btee\b|\bsed\s+(-\S+\s+)*-\w*i)")
_HARMLESS_REDIRECT = re.compile(r"\d*>&\d|(\d|&)?>>?\s*/dev/null\b")


def _read_only_error(command: str, guarded: bool) -> str:
    """An error when a read-only agent's command changes something, judged by its text, else "". guarded: its file
    changes are put back, so only git's own state needs protection here."""
    if _GIT_WRITE.search(command) or (not guarded and (_FILE_WRITE.search(command)
                                                       or ">" in _HARMLESS_REDIRECT.sub("", command))):
        return "error: reviewer may only run read-only commands (tests, builds, inspection)"
    return ""


def _loose_match(text: str, old: str) -> str:
    """The file's text that `old` matches when trailing whitespace is ignored on every line; '' unless exactly one."""
    want = [ln.rstrip() for ln in old.strip("\n").splitlines()]
    if not want:
        return ""
    have = text.splitlines()
    hits = [i for i in range(len(have) - len(want) + 1)
            if [ln.rstrip() for ln in have[i:i + len(want)]] == want]
    return "\n".join(have[hits[0]:hits[0] + len(want)]) if len(hits) == 1 else ""


CLOSEST_LINES = 40


def _closest(text: str, old: str) -> str:
    """The part of the file most like `old`, numbered, so the agent can copy the snippet without reading the file
    again."""
    want = [ln.strip() for ln in old.strip("\n").splitlines()]
    have = text.splitlines()
    first = next((ln for ln in want if ln), "")
    if not first or not have:
        return " Re-read the file and copy the snippet exactly."
    stripped = [ln.strip() for ln in have]
    near = set(difflib.get_close_matches(first, stripped, n=5, cutoff=0.5))
    starts = [i for i, ln in enumerate(stripped) if ln in near][:20]
    if not starts:
        return " Re-read the file and copy the snippet exactly."
    target = "\n".join(want)

    def score(i: int) -> float:
        return difflib.SequenceMatcher(None, target, "\n".join(stripped[i:i + len(want)])).ratio()
    best = max(starts, key=score)
    lo = max(0, best - 2)
    hi = min(len(have), best + len(want) + 2, lo + CLOSEST_LINES)
    snippet = "\n".join(f"{i + 1:5}| {have[i]}" for i in range(lo, hi))
    return (f" The closest part of the file is lines {lo + 1}-{hi} (as it is now):\n{snippet}\n"
            f"Copy `old` from these lines exactly (without the line numbers).")


def _truncate(s: str, limit: int | None = None) -> str:
    limit = limit or config.TOOL_OUTPUT_LIMIT
    if len(s) <= limit:
        return s
    half = limit // 2
    return s[:half] + f"\n... [{len(s) - limit} chars truncated] ...\n" + s[-half:]


class ToolBox:
    """mode: 'builder' (cannot touch .loopsmith), 'verifier' (writes only in .loopsmith), 'reviewer' (read-only).
    guard: the agent has the workspace to itself, so what its shell commands change is checked and put back where it
    may not change it (app/workspace/treeguard.py): everything for a reviewer, rewritten or deleted code for a builder.
    writable: when given, the only files (workspace-relative) it may write, whatever the mode (the merge agent)."""

    def __init__(self, root: Path, mode: str, names: list[str], hooks: dict | None = None, path_check=None,
                 writable: set[str] | None = None, guard: bool = False):
        self.root = root.resolve()
        self.writable = writable
        self.mode = mode
        self.names = names
        self.hooks = hooks or {}
        self.path_check = path_check  # (rel_path) -> warning text or "", e.g. structure rules
        self.report: dict = {}  # structured finish report of the last run
        self.remind: Callable[[], str | None] | None = None  # runtime.loop's remind (a worker's status clock)
        self.guard = guard
        self.offered: dict[str, Skill] = {}  # the skills this run may load (base.ToolAgent)
        self.grants: set[str] = set()  # the tools those may bring along
        self.started: set[str] = set()  # the skills in its system prompt (start_with)
        self.loaded: dict[str, Skill] = {}  # the ones it loaded on the way
        self.rewrites: dict[str, str] = {}  # existing files it may rewrite or delete -> the reason (allow_rewrite)
        self.on_rewrite: Callable[[list[str], str], None] | None = None
        self._start: str | None = None  # builder: the workspace when the run first changed it (treeguard.snapshot)
        self._moved: dict[str, str] = {}  # existing code the run moved: new path -> the path it had
        self._originals: dict[str, str | None] = {}  # rel path -> its text at the start of the run, None: not there
        # builder on a ticket: QA's deterministic checks, run when it calls finish -> (passed, refusal or what passed)
        self.finish_gate: Callable[[], tuple[bool, str]] | None = None
        self.refused = ""  # the gate's last refusal of finish (what still failed)

    @property
    def schemas(self):
        return [DEFS[n] for n in self.names]

    def _path(self, p: str) -> Path:
        full = (self.root / (p or ".")).resolve()
        if full != self.root and self.root not in full.parents:
            raise PermissionError(f"path escapes workspace: {p}")
        return full

    def _rel(self, full: Path) -> str:
        return str(full.relative_to(self.root)) or "."

    def _check_write(self, full: Path):
        rel = self._rel(full).replace("\\", "/")
        if self.writable is not None:
            if rel not in self.writable:
                raise PermissionError(f"not allowed: {rel}. You may only write: {', '.join(sorted(self.writable))}")
            return
        in_protected = rel == PROTECTED or rel.startswith(PROTECTED + "/")
        if self.mode == "builder" and in_protected:
            raise PermissionError(f"{rel} is a locked acceptance file. If a check is wrong, use dispute_check.")
        if self.mode == "verifier" and not rel.startswith(PROTECTED + "/acceptance/"):
            raise PermissionError(
                f"not allowed: {rel}. You write ONLY acceptance tests, never implementation code. The implementation "
                f"is SUPPOSED to be missing now; the builder creates it later to make your tests pass. Write your "
                f"test under {PROTECTED}/acceptance/, run it once (failing is expected), then call register_check.")
        if self.mode == "reviewer":
            raise PermissionError("reviewer is read-only")

    def _snapshot(self) -> str:
        """The workspace now ('' without guard). A builder's first one is the start of its run."""
        tree = treeguard.snapshot(self.root) if self.guard else ""
        if self._start is None:
            self._start = tree
        return tree

    def _original(self, rel: str, now: str | None) -> str | None:
        """The text of `rel` when the run started, None when the run made the file. Asked before every write; `now`
        is its current text."""
        if self._start is None:
            self._snapshot()
        if rel not in self._originals:
            self._originals[rel] = treeguard.read(self.root, self._start, rel) if self._start else now
        return self._originals[rel]

    def _undo_forbidden(self, before: str) -> str:
        """Put back what the last command may not have changed since snapshot `before`. Returns a note, or ""."""
        if not before:
            return ""
        after = treeguard.snapshot(self.root)
        done = treeguard.changes(self.root, before, after)
        if not done:
            return ""
        if self.mode == "reviewer":
            treeguard.restore(self.root, before, set().union(*(c.paths for c in done)))
            known = sorted(c.old or c.path for c in done if c.kind != "A")
            return (f"\n[you are read-only: the changes this command made to {', '.join(known[:10])} were undone]"
                    if known else "")
        return self._undo_rewrites(before, after, set().union(*(c.paths for c in done)))

    def _undo_rewrites(self, before: str, after: str, touched: set[str]) -> str:
        """A builder's command may create, move and format code, and change it a little; it may not delete or
        rewrite code that was there when the run started, unless it said why (allow_rewrite)."""
        touched = touched | {self._moved[p] for p in touched if p in self._moved}
        bad: dict[str, str] = {}
        undo: set[str] = set()
        whole = treeguard.changes(self.root, self._start or "", after)
        added = {c.path: treeguard.read(self.root, after, c.path) or "" for c in whole
                 if c.kind == "A" and Path(c.path).suffix in structure.SOURCE_EXT} \
            if any(c.kind == "D" for c in whole) else {}
        for c in whole:
            rel = c.old or c.path
            if c.kind == "A" or not c.paths & touched or Path(rel).suffix not in structure.SOURCE_EXT:
                continue
            original = treeguard.read(self.root, self._start or "", rel) or ""
            moved = c.path if c.kind == "R" else ""
            if c.kind == "D":  # git does not see a move when the file was reformatted as well
                moved = next((p for p, text in added.items()
                              if treeguard.lost_share(original, text) <= REWRITE_SHARE), "")
            if moved:
                self._moved[moved], self._originals[moved] = rel, original  # its limits move along
            if len(original.splitlines()) < REWRITE_MIN_LINES or ({rel, moved} | c.paths) & self.rewrites.keys():
                continue
            if c.kind == "D":
                if moved:
                    continue
                bad[rel] = "deleted"
            elif treeguard.lost_share(original, treeguard.read(self.root, after, c.path) or "") > REWRITE_SHARE:
                bad[rel] = "rewritten"
            else:
                continue
            undo |= c.paths | {p for p in touched if self._moved.get(p) == rel}
        if not bad:
            return ""
        treeguard.restore(self.root, before, undo)
        return ("\nerror: undone, this command may not do that to existing code: "
                + ", ".join(f"{rel} ({what})" for rel, what in bad.items())
                + f". {REWRITE_HINT}")

    def execute(self, name: str, args: dict) -> tuple[str, bool]:
        if name not in self.names and name in self.grants:  # it knows the tool but did not load its skill
            skill = next((s for s in self.offered.values() if name in s.tools), None)
            if skill is not None:
                self._load(skill)
        if name not in self.names:
            return f"error: unknown tool {name}. Available: {', '.join(self.names)}", False
        try:
            fn = getattr(self, f"t_{name}", None)
            if fn is None and name in self.hooks:
                out = self.hooks[name](**args)  # a hook that refuses (an "error: ..." reply) is not terminal
                return out, name in TERMINAL and not str(out).startswith("error:")
            out = fn(**args)
            return out, name in TERMINAL and not str(out).startswith("error:")  # a refused finish is not terminal
        except TypeError as e:
            return f"error: bad arguments for {name}: {e}", False
        except Exception as e:  # noqa: BLE001
            return f"error: {e}", False

    def offer(self, skills: dict[str, Skill], grants: set[str]) -> None:
        self.offered, self.grants = skills, grants
        if skills and "use_skill" not in self.names:
            self.names = [*self.names[:-1], "use_skill", self.names[-1]]

    def start_with(self, names: list[str]) -> None:
        """The run starts with these skills: their text is in its prompt, and their tools are there from the first
        step (adding them later costs the model server a prompt reload)."""
        self.started = set(names)
        for name in names:
            if name in self.offered:
                self._bring(self.offered[name])

    def _bring(self, skill: Skill) -> list[str]:
        """Offer the skill's tools from now on; the new ones. The tool that ends the run stays last."""
        new = [t for t in skill.tools if t in self.grants and t not in self.names]
        self.names = [*self.names[:-1], *new, self.names[-1]]
        return new

    def _load(self, skill: Skill) -> list[str]:
        self.loaded[skill.name] = skill
        return self._bring(skill)

    def loaded_text(self) -> str:
        """The skills loaded on the way: they go along when the conversation is compacted."""
        return "\n\n".join(f"=== SKILL: {s.name} ===\n{s.body}" for s in self.loaded.values())

    # --- tools -------------------------------------------------------------
    def t_use_skill(self, name: str):
        skill = self.offered.get(str(name).strip().strip("`").lower())
        if skill is None:
            return f"error: no skill {name!r}. Available: {', '.join(sorted(self.offered)) or '(none)'}"
        new = self._load(skill)
        return (f"=== SKILL: {skill.name} ===\n{skill.body}"
                + (f"\n\nNew tool(s) you can call now: {', '.join(new)}" if new else ""))

    def t_allow_rewrite(self, paths, reason: str):
        if len(str(reason).split()) < 3:
            return "error: say why the existing code cannot stay (reason)"
        rels = []
        for p in lines(paths):
            full = self._path(p)
            self._check_write(full)
            if not full.is_file():
                return f"error: {p} is no file; give the files you will rewrite or delete, one per line"
            rels.append(self._rel(full))
        if not rels:
            return "error: give the files you will rewrite or delete"
        self.rewrites.update(dict.fromkeys(rels, str(reason).strip()))
        if self.on_rewrite is not None:
            self.on_rewrite(rels, str(reason).strip())
        return f"noted for QA: you may now rewrite or delete {', '.join(rels)}"

    def t_list_files(self, path: str = ".", depth: int = 3):
        base = self._path(path)
        lines = []

        def walk(d: Path, level: int):
            if level > depth or len(lines) > 400:
                return
            for e in sorted(d.iterdir(), key=lambda x: (x.is_file(), x.name)):
                if e.name in IGNORE_DIRS:
                    continue
                lines.append("  " * level + e.name + ("/" if e.is_dir() else ""))
                if e.is_dir():
                    walk(e, level + 1)

        walk(base, 0)
        return "\n".join(lines) or "(empty)"

    def t_read_file(self, path: str, start_line: int | None = None, end_line: int | None = None):
        full = self._path(path)
        text = full.read_text(errors="replace").splitlines()
        s = max(1, start_line or 1)
        e = min(len(text), end_line or len(text))
        body = "\n".join(f"{i:5}| {text[i - 1]}" for i in range(s, e + 1))
        return _truncate(body or "(empty file)", config.TOOL_OUTPUT_LIMIT * 2)

    def t_write_file(self, path: str, content: str):
        full = self._path(path)
        self._check_write(full)
        full.parent.mkdir(parents=True, exist_ok=True)
        new = not full.exists()
        now = None if new else full.read_text(errors="replace")
        if err := self._rewrite_error(self._rel(full), now, content):
            return err
        full.write_text(content)
        warn = self.path_check(self._rel(full)) if self.path_check and new else ""
        return f"wrote {self._rel(full)} ({len(content.splitlines())} lines){warn}"

    def t_edit_file(self, path: str, old: str, new: str):
        full = self._path(path)
        self._check_write(full)
        text = full.read_text()
        n = text.count(old)
        if n == 0 and (loose := _loose_match(text, old)):
            old, n = loose, 1  # differs only in trailing whitespace: the file's own text
        if n == 0:
            return "error: `old` text not found." + _closest(text, old)
        if n > 1:
            return f"error: `old` text occurs {n} times; include more surrounding lines to make it unique."
        result = text.replace(old, new, 1)
        if err := self._rewrite_error(self._rel(full), text, result):
            return err
        full.write_text(result)
        return f"edited {self._rel(full)}"

    def _rewrite_error(self, rel: str, now: str | None, result: str) -> str:
        """An error when this change leaves less than half of the code `rel` had when the run started, else "". What
        counts is what is gone, not how often the run edited; a change that takes away nothing more is free. Only for
        builders. `now`: its current text, None when the file is new."""
        if self.mode != "builder":
            return ""
        original = self._original(rel, now)
        if original is None or rel in self.rewrites or len(original.splitlines()) < REWRITE_MIN_LINES:
            return ""
        gone = treeguard.lost_share(original, result)
        if gone <= REWRITE_SHARE or gone <= treeguard.lost_share(original, now or ""):
            return ""
        return f"error: refused, {gone:.0%} of the code {rel} had when you started would be gone. {REWRITE_HINT}"

    def t_search(self, pattern: str, path: str = "."):
        rx = re.compile(pattern)
        base = self._path(path)
        hits = []
        for f in base.rglob("*"):
            if any(part in IGNORE_DIRS for part in f.relative_to(self.root).parts) or not f.is_file():
                continue
            try:
                for i, line in enumerate(f.read_text(errors="strict").splitlines(), 1):
                    if rx.search(line):
                        hits.append(f"{self._rel(f)}:{i}: {line.strip()[:200]}")
                        if len(hits) >= 200:
                            return "\n".join(hits) + "\n[more results truncated]"
            except (UnicodeDecodeError, OSError):
                continue
        return "\n".join(hits) or "no matches"

    def t_run_command(self, command: str, timeout: int | None = None):
        before = self._snapshot()
        if self.mode == "reviewer" and (err := _read_only_error(command, guarded=bool(before))):
            return err
        limit = min(timeout or config.COMMAND_TIMEOUT, 1800)
        server = longrun.looks_like_server(command)
        if server:
            limit = min(limit, longrun.PROBE_SECONDS)
        code, out = run_shell(command, self.root, limit)
        note = longrun.probe_note(command, limit) if server and code == 124 else ""
        return f"exit code: {code}\n{_truncate(out)}{note}{self._undo_forbidden(before)}"

    def t_finish(self, summary: str, tests_run=None, test_results: str = "", known_limitations=None,
                 open_issues=None):
        verified = ""
        if self.finish_gate is not None:
            passed, verified = self.finish_gate()
            if not passed:
                self.refused = verified
                return verified  # the refusal: what failed, with its output
        results = str(test_results)
        if verified:  # what Loopsmith ran, not only what the worker says it ran
            results = "\n".join(x for x in (results, f"Verified before QA (finish gate):\n{verified}") if x)
        self.report = {"summary": str(summary), "tests_run": _str_list(tests_run), "test_results": results,
                       "known_limitations": _str_list(known_limitations), "open_issues": _str_list(open_issues)}
        return summary

    def t_submit_diagnosis(self, cause: str, category: str, plan: str, evidence: str = "", question: str = ""):
        if category not in DIAGNOSIS_CATEGORIES:
            return f"error: category must be one of {', '.join(DIAGNOSIS_CATEGORIES)}"
        if not str(cause).strip() or (category != "needs_user" and not str(plan).strip()):
            return "error: give the root cause and a concrete plan"
        if category == "needs_user" and not str(question).strip():
            return "error: needs_user: put the question the user must answer in `question`"
        return json.dumps({"cause": str(cause), "category": category, "plan": str(plan), "evidence": str(evidence),
                           "question": str(question)})

    def t_submit_verdict(self, passed: bool, evidence: str, fix_instructions: str = "",
                         check_is_wrong: bool = False, needs_review: bool = False, missing: str = "",
                         repro_steps=None):
        needs = bool(needs_review) and not bool(passed)
        return json.dumps({"passed": bool(passed) and not needs, "evidence": evidence,
                           "fix_instructions": fix_instructions, "check_is_wrong": bool(check_is_wrong),
                           "outcome": "NEEDS_REVIEW" if needs else ("PASS" if passed else "FAIL"),
                           "missing": str(missing), "repro_steps": _str_list(repro_steps)})
