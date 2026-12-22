"""Sandboxed file/shell tools the agents use. Everything is confined to the project workspace."""
import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path

from ..core import config
from ..workspace import (deps, leafclones, longrun, phases, playbooks, routes, sandbox, structure, syntax, ticketwork,
                         treeguard)
from ..workspace.shell import IGNORE_DIRS, PROTECTED, run_shell
from ..project.skills import Skill
from ..project.stories import lines
from . import access, edits



MOUNT = "/workspace"  # where a sandbox has the workspace: agents read that path in command output and tracebacks


# List parameters are plain text on purpose: local models (qwen3-coder via Ollama) often emit broken XML for
# array arguments, which the server cannot parse. Handlers accept real lists too (see stories.lines() / stories.ids()).
def _lines(description: str = "") -> dict:
    return {"type": "string", "description": f"{description + ' ' if description else ''}(one per line)"}


def _ids(description: str) -> dict:
    return {"type": "string", "description": f"{description} (comma-separated)"}


PLAYBOOK_FILES = {f"{playbooks.PLAYBOOK_DIR}/{k}.yml" for k in playbooks.KINDS}  # written with write_playbook only


# A package installed into the sandbox's system (not into the workspace): gone with the sandbox.
HAND_INSTALL = re.compile(r"\b(?:pip3?|python3?\s+-m\s+pip|uv\s+pip)\s+install\b|\bapt(?:-get)?\s+install\b"
                          r"|\bnpm\s+(?:i|install)\b[^;&|]*\s(?:-g|--global)\b")
INSTALLED_HERE = ("\n[installed in this sandbox only: a new sandbox (the other leaves, QA, the feature branch after "
                  "the merge) will not have it. Make it last: a package the code imports goes into the project's "
                  "dependency file (requirements.txt, package.json), which Loopsmith installs in every sandbox before "
                  "the tests; an OS package or tool goes into the playbooks (skill `environment`).]")


def _env_agent_on() -> bool:
    """Agents change the sandbox's environment through its playbooks (as devops.on())."""
    mode = config.SANDBOX_ENV_AGENT
    return mode == "always" or (mode == "auto" and sandbox.enabled())


def _fn(name, description, props, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": props, "required": required}}}


DIAGNOSIS_CATEGORIES = ("code", "tests", "environment", "requirement", "too_big", "plan",
                        "needs_user")

DEFS = {
    "list_files": _fn("list_files", "List the workspace's files as a tree.",
                      {"path": {"type": "string", "description": "default '.'"},
                       "depth": {"type": "integer", "description": "default 3"}}, []),
    "read_file": _fn("read_file", "Read a text file with line numbers.",
                     {"path": {"type": "string"},
                      "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"]),
    "write_file": _fn("write_file", "Create a file. Change existing ones with edit_file; replacing most of one needs "
                      "allow_rewrite first.",
                      {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    "delete_file": _fn("delete_file", "Delete a draft file you wrote: the old file of a rename, a requirement that "
                       "is dropped.", {"path": {"type": "string"}}, ["path"]),
    "edit_file": _fn("edit_file", "Replace an exact, unique snippet of a file you have read. To insert, repeat an "
                     "anchor line in `new`. Keep edits small.",
                     {"path": {"type": "string"}, "old": {"type": "string", "description": "exact text to replace"},
                      "new": {"type": "string"}}, ["path", "old", "new"]),
    # A tool of its own, every field required: as two optional fields of edit_file (one day on the office PC) the 8B
    # sent 9 of 14 edits with neither `old` nor the numbers, the whole file in `new`.
    "replace_lines": _fn("replace_lines", "Replace lines start_line-end_line (read_file's numbers) with `new`.",
                         {"path": {"type": "string"}, "start_line": {"type": "integer"},
                          "end_line": {"type": "integer"}, "new": {"type": "string"}},
                         ["path", "start_line", "end_line", "new"]),
    "search": _fn("search", "Regex search in the workspace; returns file:line: text.",
                  {"pattern": {"type": "string"}, "path": {"type": "string"}}, ["pattern"]),
    "run_command": _fn("run_command",
                       "Run a bash command in the workspace root. A server in the foreground is stopped after a few "
                       "seconds: use run_app, or `timeout 30 bash -c '<server> & sleep 3; curl -s localhost:PORT/'`. "
                       "GUI apps show on the user's virtual desktop; `browser <url>` opens a page there.",
                       {"command": {"type": "string"},
                        "timeout": {"type": "integer", "description": f"seconds, default {config.COMMAND_TIMEOUT}"}},
                       ["command"]),
    "run_tests": _fn("run_tests", "Run the project's unit/integration tests; returns the failures. Does not start "
                     "the app.",
                     {"target": {"type": "string", "description": "only this test file or filter"}}, []),
    "run_app": _fn("run_app",
                   "Run the app as the run gate does, in its sandbox (base + prod playbooks, not yours): setup, "
                   "start, wait until ready, smoke command, stop. Returns the step that failed and the app log. Not "
                   "a test.",
                   {}, []),
    "set_run_commands": _fn("set_run_commands",
                            "Correct the plan's commands when they are wrong (a package that does not exist, a "
                            "wrong port); give only those to change. A command cannot be removed or made a no-op. "
                            "Runs run_app right away.",
                            {"reason": {"type": "string", "description": "why the current one is wrong"},
                             "setup": {"type": "string", "description": "installs the packages"},
                             "test": {"type": "string", "description": "only when it runs no tests at all"},
                             "start": {"type": "string", "description": "runs the app"},
                             "ready": {"type": "string"}, "smoke": {"type": "string"}},
                            ["reason"]),
    "run_quality": _fn("run_quality", "Check the quality goals and structure rules (lint, format, types, "
                       "complexity, length, duplication, security, secrets, suppressions).", {}, []),
    "run_checks": _fn("run_checks", "Run what finish checks (listed in your task) without finishing.", {}, []),
    "finish": _fn("finish", "End the run: the task is complete, or you are blocked. Workers fill in every field.",
                  {"summary": {"type": "string", "description": "what changed and how it works"},
                   "tests_run": _lines("commands"),
                   "test_results": {"type": "string", "description": "pass/fail counts"},
                   "known_limitations": _lines(), "open_issues": _lines()},
                  ["summary"]),
    "ask_clarification": _fn("ask_clarification",
                             "Report missing information instead of guessing. With an assumption you go on; without "
                             "one your ticket waits for the user (then call finish).",
                             {"question": {"type": "string"},
                              "assumption": {"type": "string", "description": "omit when you cannot go on"}},
                             ["question"]),
    "use_skill": _fn("use_skill", "Load one of MORE SKILLS: its instructions and tools.",
                     {"name": {"type": "string"}}, ["name"]),
    "allow_rewrite": _fn("allow_rewrite",
                         "Call before you delete an existing file or replace most of it, by any tool. Not needed for "
                         "new files, moves and small edits. QA reads the reason. Never to drop a failing test.",
                         {"paths": _lines("files"),
                          "reason": {"type": "string", "description": "why the code cannot stay"}},
                         ["paths", "reason"]),
    "undo_changes": _fn("undo_changes",
                        "Put files back as they were before your ticket's first run.",
                        {"paths": _lines("files")}, ["paths"]),
    "split_ticket": _fn("split_ticket", "Keep a part of your ticket; the rest becomes follow-up tickets.",
                        {"keep": _lines("this ticket's new 'done when' notes"),
                         "rest": _lines("follow-up tickets in build order, one line each: 'Title: what to do, in "
                                        "which files'")},
                        ["keep", "rest"]),
    "submit_diagnosis": _fn(
        "submit_diagnosis", "Submit why the ticket keeps failing. The next worker follows it.",
        {"cause": {"type": "string", "description": "root cause: files, functions, tests"},
         "category": {"type": "string", "enum": ["code", "tests", "environment", "requirement", "too_big",
                                                 "plan", "needs_user"],
                      "description": "code: implementation wrong; tests: unit tests contradict each other or the "
                                     "contract; environment: package or tool missing; requirement: the ticket "
                                     "contradicts the contract; too_big: not doable in one run; plan: a command "
                                     "of the plan is wrong; needs_user: only the user can decide"},
         "plan": {"type": "string", "description": "numbered steps: what to change where, what to leave alone"},
         "evidence": {"type": "string", "description": "what you ran or read that shows it"},
         "question": {"type": "string", "description": "needs_user only: what the user must answer"}},
        ["cause", "category", "plan"]),
    "dispute_check": _fn("dispute_check",
                         "ONLY when an acceptance check itself contradicts the requirement or contract. The verifier "
                         "answers right away: revised, or upheld with the reason.",
                         {"req_id": {"type": "string"}, "reason": {"type": "string"}}, ["req_id", "reason"]),
    "register_check": _fn("register_check",
                          "Register the command that verifies a requirement (exit code 0 = PASS). Replaces the "
                          "previous one.",
                          {"req_id": {"type": "string"},
                           "command": {"type": "string", "description": "run from the workspace root"},
                           "description": {"type": "string"}}, ["req_id", "command"]),
    "create_ticket": _fn("create_ticket", "Add a ticket to this feature's backlog. Returns its id.",
                         {"title": {"type": "string"},
                          "type": {"type": "string", "enum": ["story", "task", "chore"]},
                          "description": {"type": "string",
                                          "description": "what to build and where: files, functions, contract parts"},
                          "acceptance": _lines("Done when ... (observable outcomes)"),
                          "story": {"type": "string", "description": "REQUIRED: the user story it serves (US-n); a "
                                                                     "sub-task may omit it to take its parent's"},
                          "requirements": _ids("requirement ids it serves"),
                          "depends_on": _ids("REQUIRED when it needs another ticket's work: its DIRECT "
                                             "prerequisites only"),
                          "parent": {"type": "string", "description": "ticket id this is a sub-task of"},
                          "criteria": _ids("a leaf: the criterion ids of this feature it delivers (REQ-1.3), 1-3"),
                          "files": _ids("a leaf: the files it creates or changes, workspace-relative, at most 3 "
                                        "(tests not counted); a parent gives none"),
                          "interface": {"type": "string",
                                        "description": "a leaf: the signatures it implements, copied from the "
                                                       "contract"},
                          "done_when": _lines("a leaf: 1-3 unit tests it writes first, as path::test_name")},
                         ["title", "type", "description"]),
    "read_task": _fn("read_task", "Read a ticket: description, done-when criteria, user stories, parent and "
                     "sub-tasks.",
                     {"ticket": {"type": "string", "description": "TKT-n, default yours"}}, []),
    "read_comments": _fn("read_comments", "Read a ticket's comments: remarks from the user and teammates, earlier "
                         "workers' reports, QA findings.",
                         {"ticket": {"type": "string", "description": "TKT-n, default yours"}}, []),
    "write_comment": _fn("write_comment", "Comment on your ticket: answer a remark, or leave a note for whoever "
                         "works on it next.",
                         {"text": {"type": "string"}}, ["text"]),
    "write_env_script": _fn("write_env_script",
                            "Save the idempotent bash script that installs everything this project needs in the "
                            "sandbox. It is re-run whenever the sandbox is recreated.",
                            {"content": {"type": "string", "description": "the whole script"}}, ["content"]),
    "save_analysis": _fn("save_analysis", "Save your analysis. Every later agent reads it.",
                         {"content": {"type": "string", "description": "markdown, every section"}}, ["content"]),
    "list_tickets": _fn("list_tickets", "List this feature's tickets with their status.", {}, []),
    "submit_verdict": _fn("submit_verdict",
                          "Submit PASS (passed=true), FAIL (passed=false) or NEEDS REVIEW (needs_review=true: you "
                          "cannot verify it for lack of information or environment).",
                          {"passed": {"type": "boolean"},
                           "needs_review": {"type": "boolean"},
                           "missing": {"type": "string", "description": "NEEDS REVIEW: what you need to know"},
                           "repro_steps": _lines("FAIL: how to reproduce it"),
                           "evidence": {"type": "string", "description": "files, lines, outputs"},
                           "fix_instructions": {"type": "string", "description": "FAIL: precise, for the builder"},
                           "check_is_wrong": {"type": "boolean",
                                              "description": "the automated check itself is invalid"},
                           "tickets": _ids("FAIL of a requirement: the ids of the listed tickets whose work must "
                                           "change; they go back to their workers")},
                          ["passed", "evidence"]),
}

# The mockup agent's tools (handlers in ui_designer.tool_hooks: they write only under docs/mockups/).
DEFS.update({
    "show_honeypot": _fn("show_honeypot", "Show what the honeypot is now: its commands, the attack methods, whether "
                         "the repository has code and sandboxes are on.", {}, []),
    "try_honeypot": _fn("try_honeypot",
                        "Bring the honeypot up exactly as an attack will: a fresh sandbox, setup with a network, the "
                        "network cut, start, wait until ready. Takes minutes. Returns what failed, or that it runs.",
                        {"start": {"type": "string", "description": "runs it in the foreground on a fixed port, "
                                                                    "listening on 0.0.0.0"},
                         "setup": {"type": "string", "description": "installs it (the only step with a network)"},
                         "ready": {"type": "string", "description": "exits 0 once it answers, e.g. curl -sf URL"},
                         "probe": {"type": "string", "description": "optional: a command run while it is up, to "
                                                                    "see what answers (e.g. curl -s URL | head)"},
                         "name": {"type": "string"}}, ["start"]),
    "save_honeypot": _fn("save_honeypot",
                         "Save the honeypot the exploiter attacks. Only commands that came up in try_honeypot "
                         "unchanged are accepted.",
                         {"start": {"type": "string"}, "setup": {"type": "string"}, "ready": {"type": "string"},
                          "name": {"type": "string", "description": "what runs there, e.g. 'WordPress 4.7'"},
                          "contract": {"type": "string", "description": "who may do what in it, and how it should "
                                                                        "answer invalid input: findings are "
                                                                        "measured against this"}},
                         ["start", "name"]),
    "list_mockups": _fn("list_mockups", "List the UI mockups with their open markups.", {}, []),
    "read_mockup": _fn("read_mockup", "Read a mockup: its HTML and the user's numbered open markups.",
                       {"name": {"type": "string"}}, ["name"]),
    "save_mockup": _fn(
        "save_mockup",
        "Create or replace a mockup: ONE self-contained HTML document (inline <style>, no scripts, no external files, "
        "realistic sample content).",
        {"name": {"type": "string", "description": "kebab-case, e.g. login-screen"},
         "html": {"type": "string", "description": "the complete document"},
         "title": {"type": "string"},
         "stories": _ids("user story ids it serves"),
         "resolved": _ids("numbers of the markups this version addresses")},
        ["name", "html"]),
})

DEFS.update({
    "list_requirements": _fn("list_requirements", "Show the user stories and requirements.", {}, []),
    "upsert_requirement": _fn(
        "upsert_requirement",
        "Create a requirement, a verifiable fact (omit id), or update one (fields you omit stay).",
        {"id": {"type": "string", "description": "e.g. REQ-3"},
         "title": {"type": "string"}, "description": {"type": "string"},
         "acceptance_criteria": _lines("concrete, observable criteria"),
         "verification": {"type": "string", "enum": ["automated", "review"]},
         "priority": {"type": "string", "enum": ["must", "should", "could"]},
         "kind": {"type": "string", "enum": ["functional", "non_functional"]}},
        []),
    "delete_requirement": _fn("delete_requirement", "Delete a requirement.",
                              {"id": {"type": "string"}}, ["id"]),
    "upsert_story": _fn("upsert_story", "Create a user story (omit id) or update one (fields you omit stay).",
                        {"id": {"type": "string", "description": "e.g. US-2"},
                         "title": {"type": "string"}, "as_a": {"type": "string"}, "i_want": {"type": "string"},
                         "so_that": {"type": "string"},
                         "requirements": _ids("existing requirement ids it delivers"),
                         "acceptance_criteria": _lines("creates a new linked requirement with these"),
                         "edge_cases": _lines()},
                        []),
    "hand_over_to_realist": _fn("hand_over_to_realist",
                                "Let the Realist turn the concept into scored user stories. Only after the user "
                                "agreed that discovery is done.",
                                {"note": {"type": "string",
                                          "description": "what the user agreed, e.g. open questions they accept"}},
                                []),
    "resolve_concern": _fn("resolve_concern",
                           "Resolve a Realist's concern; the resolution becomes a decision of the concept. Only with "
                           "the user's decision.",
                           {"number": {"type": "integer", "description": "from 1"},
                            "resolution": {"type": "string", "description": "what the user decided"}},
                           ["number", "resolution"]),
    "raise_concern": _fn("raise_concern",
                         "Add a concern the user must decide on: something risky, unrealistic, ambiguous or "
                         "conflicting.",
                         {"concern": {"type": "string", "description": "one or two sentences"}},
                         ["concern"]),
    "rescore_stories": _fn("rescore_stories",
                           "Let the Realist rewrite and rescore all stories and requirements and replace the "
                           "concerns. Only when the user agreed.",
                           {"note": {"type": "string", "description": "what the user agreed"}},
                           []),
    "start_implementation": _fn("start_implementation",
                                "Start the build loop; its progress goes to a new Implementation chat. Only when the "
                                "user asked to start.",
                                {"note": {"type": "string", "description": "what the user asked for"}},
                                []),
    "update_concept": _fn("update_concept", "Update the product concept: given fields are replaced, others stay.",
                          {"problem": {"type": "string"},
                           **{k: _lines() for k in ("goals", "functionality", "constraints", "open_questions",
                                                    "decisions")}},
                          []),
    "ask_user": _fn("ask_user",
                    "Ask the user questions as a card. Ends your turn; the answers are their next message. One "
                    "question per line with its input: [one: A | B] radio buttons, [many: A | B] checkboxes, [text] "
                    "free answer. Choices always allow another answer too.",
                    {"questions": {"type": "string", "description":
                                   "e.g.\nFloats or integers only? [one: Integers only | Floats too]\n"
                                   "What should the command be called? [text]"},
                     "intro": {"type": "string", "description": "optional one-line lead-in"}},
                    ["questions"]),
    "mark_no_input_needed": _fn("mark_no_input_needed",
                                "Stop the chat showing 'Waiting for you'. Call it on your own whenever this turn "
                                "leaves the user nothing to answer or decide.",
                                {"reason": {"type": "string"}}, []),
    "mark_input_needed": _fn("mark_input_needed", "Undo mark_no_input_needed: the user must answer after all.",
                             {"question": {"type": "string"}}, []),
    "save_knowledge": _fn("save_knowledge",
                          "Save a project note all later agents read (decisions, conventions, domain facts). Same "
                          "name overwrites.",
                          {"name": {"type": "string", "description": "e.g. auth-decision"},
                           "content": {"type": "string", "description": "markdown"}}, ["name", "content"]),
})

# The tools of the runs that design and fill stubs (handlers in designer.py and stubs.py).
DEFS.update({
    "link_entry_point": _fn("link_entry_point",
                            "Say which requirements an entry point serves (an endpoint, a command, a public function "
                            "the user reaches). The link is kept by Loopsmith, never written into the code.",
                            {"entry": {"type": "string", "description": "file and name, e.g. api/recipes.py:scale"},
                             "requirements": _lines("the requirements it serves, as <story>/<name>")},
                            ["entry", "requirements"]),
    "dispute_signature": _fn("dispute_signature",
                             "ONLY when your stub cannot be filled because of its signature or types. The designer "
                             "answers right away: changed, or kept with the reason.",
                             {"reason": {"type": "string", "description": "what a correct body needs that the "
                                                                          "signature does not give"},
                              "stub": {"type": "string", "description": "on a ticket: the stub, as file:name"}},
                             ["reason"]),
    "dispute_test": _fn("dispute_test",
                        "ONLY when a test of your stub cannot pass for a correct body. The Verifier answers right "
                        "away: changed, or kept with the reason.",
                        {"reason": {"type": "string", "description": "the test's line, and what it contradicts"},
                         "stub": {"type": "string", "description": "on a ticket: the stub, as file:name"}},
                        ["reason"]),
})

TERMINAL = {"finish", "submit_verdict", "submit_diagnosis", "ask_user"}
ELIDED = re.compile(r"\s*\[\d+ lines elided\]\s*$")  # runtime._elide_payloads


def _str_list(v) -> list[str]:
    return lines(v)


# Workers build on existing code. A change that takes away most of a file that was there when the run started is nearly
# always real code replaced by a stub (it happened when agents treated a cloned repo as a new project), so it is
# refused until the agent says why (allow_rewrite). The same rule for write_file, edit_file and shell commands; small
# files and the run's own new ones are free.
REWRITE_MIN_LINES = 10
INTACT_SHARE = 0.1  # with no more than this gone, a file still has what it had before the ticket
REWRITE_SHARE = 0.5  # the most of an existing file's words that may go without a reason
REWRITE_HINT = ("If the code really has to go, call allow_rewrite with the path and the reason, then do it again. "
                "Otherwise keep it and change only what your task needs.")
UNDO_ASKS = 10  # lines of the ticket's work in a file this run edited, from which undo_changes says first what goes
# The recipe manager's TKT-137 and TKT-21 each had REQ-2's check at 10 of 11 criteria, broke the file with one edit by
# line numbers, called undo_changes "to revert my changes" and were back at the code the ticket started from.
UNDO_FIRST = ("not undone yet: undo_changes puts {rel} back as it was BEFORE YOUR TICKET. Everything this ticket "
              "changed in it goes ({n} lines, this run's edits and the earlier runs'), not only your last edit, and "
              "the checks that passed with it fail again. If only your last edit went wrong: read_file that part "
              "and correct it with edit_file or replace_lines. If the whole file has to go back, call undo_changes "
              "again with the same path.")
UNDO_HINT = " To take back all your ticket changed in it, call undo_changes."
# The recipe manager's leaf model replaced the app's main.py (543 lines) with 21 of its own, three tickets in two
# days, each with a reason ("requires adding the get_preferences function"): the app no longer started in its clone,
# and two of the tickets ended FAILED for the user.
# The recipe manager's TKT-83 on the leaf model: its ticket named recipes/import_service.py, the app's is
# src/app/services/import_service.py (335 lines). Refused once, it wrote the second one: 15 lines that nothing
# imports, with a name it never defined. Its own test passed on them, QA passed it, the ticket was done.
TWIN_NOT_HERE = ("error: not written. {path} would be a second module named like {twin}: the app imports {twin}, so "
                 "nothing would use the new one. This run does not create it. Read {twin} and add what your ticket "
                 "needs to it with edit_file (a function, a method, an import; to add after its last line, replace "
                 "that line with itself plus the new lines), and import it from there in your test.")
# The recipe manager's TKT-66 is done by recipes/test_import_service.py::test_partial_import_failure. Its worker moved
# that file to tests/unit/ ("the correct location for unit tests", allowed with a reason) and worked 80 minutes on the
# copy: every finish was refused, "recipes/test_import_service.py does not exist", and the ticket was FAILED for the
# user.
TEST_STAYS = ("error: undone: {files} stays where it is. This ticket is done by {tests}, and QA runs it at that "
              "path: a test of that name in another file does not count. Change what is in the file with edit_file; "
              "a test file of your own elsewhere is fine beside it.")
STAYS_NOTE = (" {files} stays at its path whatever is in it: this ticket is done by {tests}, QA runs it there (a "
              "command that moves or deletes the file is undone).")
NOT_YOUR_FILE = ("error: not allowed. {files}: not a file of this ticket (its files: {own}), so it is not this "
                 "ticket's to rewrite or delete. Other tickets' code is in it. Keep it as it is and add only what "
                 "your ticket needs there with edit_file (an import, a route, a line of wiring): a small edit needs "
                 "no permission. To take back what you changed in it, call undo_changes.")


# Reviewers never change the repository's state; the files a command changed are put back (ToolBox guard).
_GIT_WRITE = re.compile(r"\bgit(\s+-[cC]\s+\S+|\s+--?\S+)*\s+(commit|reset|checkout|switch|restore|stash|merge|rebase|"
                        r"clean|add|apply|am|cherry-pick|revert|pull|push)\b")
_FILE_WRITE = re.compile(r"(\brm\b|\bmv\b|\btee\b|\bsed\s+(-\S+\s+)*-\w*i)")
_HARMLESS_REDIRECT = re.compile(r"\d*>&\d|(\d|&)?>>?\s*/dev/null\b")


# The recipe manager's TKT-115 had REQ-2's check at 10 of 11 criteria, was refused undo_changes on a file other tickets
# had changed too, and ran `git checkout HEAD -- src/app/main.py` in the shell: six criteria failed again.
GIT_IS_LOOPSMITHS = ("error: not run: `git {verb}` changes the repository's state. That is Loopsmith's: it commits "
                     "your work itself, and a file taken back through git loses the edits the checks passed with. "
                     "One wrong edit: read_file that part and correct it with edit_file or replace_lines. A whole "
                     "file back as it was before your ticket: undo_changes (it says first what goes). Reading is "
                     "fine: git diff, git log, git show, git status.")


def _read_only_error(command: str, guarded: bool) -> str:
    """An error when a read-only agent's command changes something, judged by its text, else "". guarded: its file
    changes are put back, so only git's own state needs protection here."""
    if _GIT_WRITE.search(command) or (not guarded and (_FILE_WRITE.search(command)
                                                       or ">" in _HARMLESS_REDIRECT.sub("", command))):
        return "error: reviewer may only run read-only commands (tests, builds, inspection)"
    return ""


def numbered(text: str, start: int | None = None, end: int | None = None) -> str:
    """The text with line numbers, as read_file shows it ('' for an empty one)."""
    rows = text.splitlines()
    s, e = max(1, start or 1), min(len(rows), end or len(rows))
    return "\n".join(f"{i:5}| {rows[i - 1]}" for i in range(s, e + 1))


# A small model read a 102-line file ten lines per step (TKT-23's leaf: nine reads, then ended as idle).
READ_MIN = 80  # lines a read shows at least; a file up to twice that is shown whole


def _whole_read(text: str, start: int | None, end: int | None) -> tuple[int | None, int | None, str]:
    """The range read_file shows for the one asked for, and a note when it is wider: a slice shorter than READ_MIN
    lines becomes READ_MIN lines from its start, or the whole file when that is short."""
    total = len(text.splitlines())
    s, e = max(1, start or 1), min(total, end or total)
    if (start is None and end is None) or not total or (e >= s and e - s + 1 >= READ_MIN):
        return start, end, ""
    if total <= 2 * READ_MIN:
        return None, None, f"\n[the whole file, {total} lines: it is short, no need to read it in parts]"
    if e < s:  # past the end: its last lines, not "(empty file)"
        s = max(1, total - READ_MIN + 1)
        return s, total, f"\n[the file has only {total} lines: these are its last ones]"
    e = min(total, s + READ_MIN - 1)
    return s, e, f"\n[lines {s}-{e} of {total}: a read shows at least {READ_MIN} lines]"


def digest(text: str) -> str:
    """What tells whether a file changed since an agent was given it (ToolBox.known)."""
    return hashlib.sha256(text.encode()).hexdigest()


KNOWN = "already in your context ({where}): {path} — read it again only after you changed it"


# A shell command that runs tests. Of the 30B's runs that ended at the step limit, 89 test runs went through
# run_command (the acceptance check is run that way): its answer began with a plugin's warning and was cut in the
# middle, where the failing assertion is.
AS_RUN_CHECKS = ("This is run_checks instead: the same checks with the app started fresh from your code, and what the "
                 "app logged.")
AS_NAMED = "This is the check you named instead, with the app started fresh from the code, and what the app logged."
CHECK_BY_HAND = ("(Not run as typed. An acceptance check calls the app, and run by hand it gets whatever server is "
                 "left running in the sandbox: one started before the latest changes answers with the old code, and "
                 f"with none running the test only says \"connection refused\". {AS_RUN_CHECKS})\n")
CHECK_NAMED = "check_by_hand"  # the hook that runs the acceptance check a shell command names (loop/finish_gate)
TEST_RUN = re.compile(r"\bpytest\b|\bnode\s+--test\b|-m\s+unittest\b|\b(?:npm|pnpm|yarn)\s+(?:run\s+)?test\b"
                      r"|\b(?:vitest|jest)\b")


def _truncate(s: str, limit: int | None = None) -> str:
    limit = limit or config.TOOL_OUTPUT_LIMIT
    if len(s) <= limit:
        return s
    half = limit // 2
    return s[:half] + f"\n... [{len(s) - limit} chars truncated] ...\n" + s[-half:]


class ToolBox:
    """mode: what the run may write, a key of access.RULES ('builder', 'verifier', 'reviewer' (read-only), ...).
    guard: the agent has the workspace to itself, so what its shell commands change is checked and put back where it
    may not change it (app/workspace/treeguard.py): everything for a reviewer, rewritten or deleted code for a builder.
    writable: when given, the only files (workspace-relative) it may write, whatever the mode (the merge agent)."""

    def __init__(self, root: Path, mode: str, names: list[str], hooks: dict | None = None, path_check=None,
                 writable: set[str] | None = None, guard: bool = False):
        self.root = root.resolve()
        self.writable = writable
        self.outside = ""  # what a refused write outside `writable` is told besides (access.STUB_HINT)
        self.mode = mode
        self.names = names
        self.hooks = hooks or {}
        self.path_check = path_check  # (rel_path) -> warning text or "", e.g. structure rules
        self.report: dict = {}  # structured finish report of the last run
        self.remind: Callable[[], str | None] | None = None  # runtime.loop's remind (a worker's status clock)
        self.guard = guard
        self.offered: dict[str, Skill] = {}  # the skills this run may load (base.ToolAgent)
        self.grants: set[str] = set()  # the tools those may bring along
        self.withheld: dict[str, str] = {}  # tools this run is not offered, with what it does instead when it asks
        self.locked: dict[str, str] = {}  # files this run does not write (relative), with what it does instead
        self.after: Callable[[str, str], str] | None = None  # what the role adds to a tool's answer (name, answer)
        self.started: set[str] = set()  # the skills in its system prompt (start_with)
        self.loaded: dict[str, Skill] = {}  # the ones it loaded on the way
        self.rewrites: dict[str, str] = {}  # existing files it may rewrite or delete -> the reason (allow_rewrite)
        self.own: set[str] | None = None  # a leaf model's run: its leaf's files, the only ones it may rewrite
        self.done_by: dict[str, list[str]] = {}  # a leaf's own tests by their file: it is never moved or deleted
        self.on_rewrite: Callable[[list[str], str], None] | None = None
        self.ticket = ""  # builder on a ticket: its id, and the commit it started from (ticketwork.start)
        self.ticket_start = ""
        self.undo_told: set[str] = set()  # files whose undo_changes was answered with what it takes away (UNDO_FIRST)
        self._start: str | None = None  # builder: the workspace when the run first changed it (treeguard.snapshot)
        self._moved: dict[str, str] = {}  # existing code the run moved: new path -> the path it had
        self._originals: dict[str, str | None] = {}  # rel path -> its text at the start of the run, None: not there
        # builder on a ticket: QA's deterministic checks, run when it calls finish -> (passed, refusal or what passed)
        self.finish_gate: Callable[[], tuple[bool, str]] | None = None
        self.hand_installed: list[str] = []  # pip packages installed by name in this run (deps.pip_packages)
        self.verdict_gate: Callable[[dict], str] | None = None  # why a judge's verdict is not taken as it is
        self.refused = ""  # the gate's last refusal of finish (what still failed)
        self.refusals = 0  # how often the gate refused finish in this run
        self.max_refusals = 0  # after this many the run ends as failed (0 = no limit)
        self.ended = ""  # set when the run must end as failed: why (runtime ends it after this call)
        # files the agent was given in full at the start (a leaf's bundle, app/agents/context.py): rel path -> digest.
        # Its first read_file of one that is unchanged says so instead of repeating it; known_as names where it is.
        self.known: dict[str, str] = {}
        self.numbered: dict[str, str] = {}  # the files whose line numbers the run has seen, as they were then
        self.twins_told: set[str] = set()  # new files refused once for the name of an existing module
        self.routes_told: set[tuple[str, str, str]] = set()  # routes never reached that a write was told of
        self.known_as = "bundle"
        self.changes = 0  # how often a tool changed files (a write, an edit, a command; runtime's no-progress rule)
        self.versions: dict[str, set[int]] = {}  # the contents each file had in this run (hashes), see _changed

    @property
    def schemas(self):
        return [DEFS[n] for n in self.names]

    def _path(self, p: str) -> Path:
        p = str(p or ".")
        if p == MOUNT or p.startswith(MOUNT + "/"):  # as the sandbox's commands print it: the workspace itself
            p = p[len(MOUNT):].lstrip("/") or "."
        full = (self.root / p).resolve()
        if full != self.root and self.root not in full.parents:
            raise PermissionError(f"path escapes workspace: {p}. Paths are relative to the project's folder "
                                  f"(src/app/main.py, not an absolute path); list_files shows what is there.")
        return full

    def _rel(self, full: Path) -> str:
        return str(full.relative_to(self.root)) or "."

    def _check_write(self, full: Path, restoring: bool = False):
        """Raises when this run may not write `full`. `restoring`: undo_changes puts back a version that was there,
        which the playbook rule (write_playbook checks a new one first) does not stop."""
        rel = self._rel(full).replace("\\", "/")
        if ".git" in rel.split("/"):  # git runs what .git/config and .git/hooks name: in the engine (core/gitenv.py)
            raise PermissionError(f"not allowed: {rel} is git's own data. Loopsmith commits your work itself: change "
                                  f"the project's files, and put what git should ignore into .gitignore.")
        if rel in self.locked and not restoring:
            raise PermissionError(self.locked[rel].removeprefix("error: "))  # execute() puts it in front
        if self.writable is not None:
            if rel not in self.writable:
                raise PermissionError(f"not allowed: {rel}. You may only write: {', '.join(sorted(self.writable))}."
                                      f"{self.outside}")
            return
        if why := access.refusal(self.mode, rel):
            raise PermissionError(why)
        if self.mode == "builder" and rel in PLAYBOOK_FILES and _env_agent_on() and not restoring:
            raise PermissionError(f"{rel} is a sandbox playbook: save it with write_playbook (load the skill "
                                  f"`environment` if you do not have it). It checks the playbook first: one that does "
                                  f"not run breaks every new sandbox.")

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
        self.changes += 1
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
        stays: list[str] = []
        undo: set[str] = set()
        whole = treeguard.changes(self.root, self._start or "", after)
        added = {c.path: treeguard.read(self.root, after, c.path) or "" for c in whole
                 if c.kind == "A" and Path(c.path).suffix in structure.SOURCE_EXT} \
            if any(c.kind == "D" for c in whole) else {}
        for c in whole:
            rel = c.old or c.path
            if c.kind in ("D", "R") and c.paths & touched and rel in self.done_by:
                stays.append(rel)
                undo |= c.paths
                continue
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
            elif self._rewrites(rel, original, treeguard.read(self.root, before, c.path) or "",
                                treeguard.read(self.root, after, c.path) or ""):
                bad[rel] = "rewritten"
            else:
                continue
            undo |= c.paths | {p for p in touched if self._moved.get(p) == rel}
        if not bad and not stays:
            return ""
        treeguard.restore(self.root, before, undo)
        out = "\n" + self._stays(TEST_STAYS, stays) if stays else ""
        if bad:
            out += ("\nerror: undone, this command may not do that to existing code: "
                    + ", ".join(f"{rel} ({what})" for rel, what in bad.items())
                    + f". {REWRITE_HINT}{UNDO_HINT if self.ticket_start else ''}")
        return out

    def _stays(self, text: str, rels: list[str]) -> str:
        """`text` for the files of this ticket's own tests among `rels`, '' when none is."""
        mine = [r for r in rels if r in self.done_by]
        tests = ", ".join(t for r in mine for t in self.done_by[r])
        return text.format(files=", ".join(mine), tests=tests) if mine else ""

    def _rewrites(self, rel: str, original: str, now: str, result: str) -> bool:
        """Whether a change from `now` to `result` leaves too little of `original`, the text when the run started.
        Not when it brings back code from before the ticket, or keeps all of that: then only what an earlier run of
        the same ticket wrote goes, and a mistake of that run needs no protection."""
        if treeguard.lost_share(original, result) <= REWRITE_SHARE:
            return False
        before = treeguard.read(self.root, self.ticket_start, rel)
        if before is None:
            return True
        gone = treeguard.lost_share(before, result)
        return gone > INTACT_SHARE and gone >= treeguard.lost_share(before, now)

    def execute(self, name: str, args: dict) -> tuple[str, bool]:
        if name not in self.names and name in self.grants:  # it knows the tool but did not load its skill
            skill = next((s for s in self.offered.values() if name in s.tools), None)
            if skill is not None:
                self._load(skill)
        if name not in self.names and name in self.withheld:
            return self.withheld[name], False
        if name not in self.names:
            return f"error: unknown tool {name}. Available: {', '.join(self.names)}", False
        if cut := [k for k, v in args.items() if isinstance(v, str) and ELIDED.match(v)]:
            # what runtime._elide_payloads leaves of an older call's text, sent back as if it were the text
            return (f"error: `{cut[0]}` is not text: \"{args[cut[0]].strip()}\" only marks where the text of one of "
                    f"your earlier calls was shortened to save space. Send the real text in full: read_file shows "
                    f"the file as it is now."), False
        try:
            fn = getattr(self, f"t_{name}", None)
            # a hook that refuses (an "error: ..." reply) is not terminal, and neither is a refused finish
            out = self.hooks[name](**args) if fn is None and name in self.hooks else fn(**args)
            if self.after is not None and isinstance(out, str):
                out += self.after(name, out)
            return out, name in TERMINAL and not str(out).startswith("error:")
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
        key = str(name).strip().strip("`").lower()
        skill = self.offered.get(key)
        if skill is None and key in self.started:  # a small model asked for `implement` four times in one run
            return (f"The skill {key!r} is loaded already: it is the instructions at the top of this conversation. "
                    "Go on with YOUR TASK: read the files it names, then write code with write_file or edit_file.")
        if key in self.loaded:  # 221 of 374 use_skill calls of the recipe manager's runs loaded a skill a second time
            return (f"The skill {key!r} is loaded already: its instructions are above in this conversation and its "
                    f"tools are yours to call ({', '.join(self.loaded[key].tools) or 'it brings none'}). Loading it "
                    f"again changes nothing: take the next step it describes.")
        if skill is None and (told := next((v for k, v in self.withheld.items() if k.replace("_", "-") == key), "")):
            return told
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
        if self.own is not None and (others := [r for r in rels if r not in self.own]):
            return NOT_YOUR_FILE.format(files=", ".join(others), own=", ".join(sorted(self.own)) or "none")
        self.rewrites.update(dict.fromkeys(rels, str(reason).strip()))
        if self.on_rewrite is not None:
            self.on_rewrite(rels, str(reason).strip())
        return f"noted for QA: you may now rewrite or delete {', '.join(rels)}{self._stays(STAYS_NOTE, rels)}"

    def t_undo_changes(self, paths):
        rels = []
        for p in lines(paths):
            full = self._path(p)
            self._check_write(full, restoring=True)
            rels.append(self._rel(full))
        if not rels:
            return "error: give the files to put back"
        self._snapshot()  # the start of the run, if this is its first change
        out = [self._undo(rel) for rel in rels]
        self.changes += any(not said.startswith("not undone yet") for said in out)
        return "\n".join(out)

    def _undo(self, rel: str) -> str:
        """One file back as it was before the ticket; a leaf's playbook as the feature branch has it (its playbooks
        may have been fixed since the leaf started, and going back to the start would lose that)."""
        if rel.startswith(f"{playbooks.PLAYBOOK_DIR}/") and leafclones.is_leaf(self.root):
            done = leafclones.from_feature(self.root, [rel])
            return f"{rel}: " + ("back as" if done else "already as") + " the feature branch has it"
        if rel in self._originals and rel not in self.undo_told:  # this run edited it: is the last edit meant?
            self.undo_told.add(rel)
            if (n := ticketwork.lost(self.root, self.ticket_start, rel)) >= UNDO_ASKS:
                return UNDO_FIRST.format(rel=rel, n=n)
        return ticketwork.undo(self.root, self.ticket, self.ticket_start, rel)

    def t_list_files(self, path: str = ".", depth: int = 3):
        base = self._path(path)
        if not base.is_dir():  # a folder nothing was written to yet is asked for before the first write
            if base.is_file():
                return f"error: {path} is a file. read_file(path=\"{path}\") shows it."
            near = next((p for p in base.parents if p.is_dir()), self.root)
            return (f"error: there is no directory {path} yet: write_file creates it with the first file in it. "
                    f"list_files(path=\"{self._rel(near) or '.'}\") shows what is there.")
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
        if not full.is_file():
            return self._no_file(path, full)
        text = full.read_text(errors="replace")
        rel = self._rel(full)
        self.numbered[rel] = digest(text)  # shown now, or in the bundle with the same numbers
        if self.known.pop(rel, None) == digest(text):
            return KNOWN.format(where=self.known_as, path=rel)
        start_line, end_line, note = _whole_read(text, start_line, end_line)
        return _truncate((numbered(text, start_line, end_line) or "(empty file)") + note,
                         config.TOOL_OUTPUT_LIMIT * 2)

    def _no_file(self, path: str, full: Path) -> str:
        """What read_file answers where there is no file to read, with what to do next."""
        if full.is_dir():
            return f"error: {path} is a directory. list_files(path=\"{path}\") shows what is in it."
        rel = self._rel(full)
        if rel in self.done_by:
            return (f"error: {rel} does not exist. It is where this ticket's own test goes "
                    f"({', '.join(self.done_by[rel])}): write it there with write_file.")
        return f"error: {path} does not exist. list_files shows what does; search without path looks everywhere."

    def t_write_file(self, path: str, content: str):
        full = self._path(path)
        self._check_write(full)
        new = not full.exists()
        now = None if new else full.read_text(errors="replace")
        if (bare := edits.unnumbered(content)) is not None:  # copied out of read_file with its line numbers
            content = bare
        if err := self._rewrite_error(self._rel(full), now, content) or self._malformed(self._rel(full), content):
            return err
        if new and (err := self._twin(self._rel(full))):
            return err
        full.parent.mkdir(parents=True, exist_ok=True)  # after the refusals: a refused write leaves no directory
        if now == content:
            return (f"unchanged: {self._rel(full)} has exactly this content already, nothing was written. Writing it "
                    f"again changes no test result: read what the latest run reported and change what it names.")
        full.write_text(content)
        self._changed(self._rel(full), now, content)
        warn = self.path_check(self._rel(full)) if self.path_check and new else ""
        rel = self._rel(full)
        return f"wrote {rel} ({len(content.splitlines())} lines){warn}{self._broken(rel, content)}"

    def t_delete_file(self, path: str):
        """Takes a file away, where the run's access says it may (access.DELETES): the authors' drafts. A folder the
        file leaves empty goes with it, a story is its folder."""
        full = self._path(path)
        self._check_write(full)
        rel = self._rel(full).replace("\\", "/")
        if not full.is_file():
            return f"error: {rel} does not exist: nothing to delete. list_files shows what does."
        if why := access.undeletable(self.mode, self.root, rel):
            return f"error: {why}"
        before = full.read_text(errors="replace")
        full.unlink()
        if not any(full.parent.iterdir()):
            full.parent.rmdir()
        self._changed(rel, before, "")
        return f"deleted {rel}"

    def _twin(self, rel: str) -> str:
        """A new source file with the name of an existing module, or in a top-level directory the project has no
        code in, is refused once in a run (structure.misplaced); written again, it is meant. A leaf model's run
        does not write a second module at all (TWIN_NOT_HERE)."""
        if self.own is not None and (found := structure.twins(structure.list_files(self.root), rel)):
            return TWIN_NOT_HERE.format(path=rel, twin=found[0])
        if rel in self.twins_told or not (why := structure.misplaced(structure.list_files(self.root), rel)):
            return ""
        self.twins_told.add(rel)
        return (f"error: not written. {why} If {rel} is really meant here, call write_file for {rel} again: it is "
                f"then written.")

    def _broken(self, rel: str, text: str) -> str:
        """What a write is told besides when the file does not parse as it is now (Python, JSON): the line, and
        that line with its numbers, good for the next edit. A worker of the recipe manager edited its test file 14
        times and ran the test after each: every run failed on the same unterminated string, which pytest reports
        after its own frames. The write stands: a long file is written in parts."""
        why, at = syntax.problem(text, rel)
        if not why:
            return self._unreached(rel, text)
        note = f"\nBUT {rel} DOES NOT PARSE as it is now ({why})"
        if not at:
            return note + ". Correct that before you run anything."
        self.numbered[rel] = digest(text)
        how = (f"replace_lines(path=\"{rel}\", start_line=N, end_line=M, new=...) with the numbers above"
               if "replace_lines" in self.names else "edit_file with one of the lines above as `old`")
        return (f"{note}:\n{numbered(text, max(1, at - 2), at + 2)}\nNo test of it can pass like this. If the file "
                f"is not finished, add the rest; else correct it now: {how}.")

    def _unreached(self, rel: str, text: str) -> str:
        """What a write is told besides when it left a route that is never reached (workspace/routes.py): said once
        a run for each, and only for those the run added, not for what was in the file before it."""
        if not rel.endswith(".py"):
            return ""
        new = [s for s in routes.added(self._originals.get(rel) or "", text)
               if (rel, s.method, s.path) not in self.routes_told]
        self.routes_told.update((rel, s.method, s.path) for s in new)
        return "".join(f"\nBUT {routes.note(rel, s)}" for s in new)

    def _by_number(self, rel: str, text: str, told: str) -> str:
        """What an edit whose `old` missed is told besides: the same edit by line number. Where the answer shows the
        file's lines as they are now, their numbers are good for the next call."""
        if "as it is now" not in told:  # no lines shown (or the edit is applied already): nothing to number
            return told
        self.numbered[rel] = digest(text)
        if "replace_lines" not in self.names:
            return told
        return (f"{told}\nOr change it by line number, without the old text: replace_lines(path=\"{rel}\", "
                f"start_line=N, end_line=M, new=...) replaces lines N to M of those shown above.")

    def t_edit_file(self, path: str, new: str, old: str = "", start_line: int | None = None,
                    end_line: int | None = None):
        """An edit by its old text, or by line number. Of 509 edit_file calls of the recipe manager's 8B runs 200
        missed because `old` was not the file's text, and 128 of those were the same call again: a model that cannot
        repeat a text letter for letter can still read a number."""
        full = self._path(path)
        self._check_write(full)
        rel = self._rel(full)
        if not full.is_file():
            return f"error: {rel} does not exist: create it with write_file."
        text = full.read_text()
        lines = start_line is not None or end_line is not None
        if not old and not lines:
            return ("error: nothing was replaced: edit_file needs `old`, the exact lines to replace, copied from "
                    "read_file without their line numbers, and `new`, what to put in their place. To replace lines "
                    "by their numbers, call replace_lines(path, start_line, end_line, new). To write the whole file "
                    "again, call write_file(path, content).")
        if old and old not in text and (bare := edits.unnumbered(old)) is not None:  # copied with the line numbers
            bare_new = edits.unnumbered(new)
            old, new = bare, new if bare_new is None else bare_new
        n = text.count(old) if old else 0
        if n == 1:
            result = text.replace(old, new, 1)
        elif lines:  # no `old`, or one that does not say where: the numbers do
            return self._replace_lines(rel, full, text, start_line, end_line, new)
        elif n > 1:
            return (f"error: `old` text occurs {n} times; include more surrounding lines to make it unique"
                    + (". Or name the lines: replace_lines(path, start_line, end_line, new) with the numbers "
                       "read_file shows." if "replace_lines" in self.names else "."))
        else:  # not letter for letter: its lines apart from whitespace and one indentation (agents/edits.py)
            found = edits.locate(text, old, new)
            if isinstance(found, int):
                return self._by_number(rel, text, edits.miss(text, old, new, found))
            start, end, put = found
            result = text[:start] + put + text[end:]
        if err := self._rewrite_error(rel, text, result) or self._malformed(rel, result):
            return err
        if result == text:
            return ("error: nothing changed: `old` and `new` are the same text, so the file is as it was. If the "
                    "file is right already, the failure is somewhere else: read what the latest test run names.")
        full.write_text(result)
        self._changed(rel, text, result)
        return f"edited {rel}{self._broken(rel, result)}"

    def t_replace_lines(self, path: str, start_line: int, end_line: int, new: str):
        full = self._path(path)
        self._check_write(full)
        rel = self._rel(full)
        if not full.is_file():
            return f"error: {rel} does not exist: create it with write_file."
        return self._replace_lines(rel, full, full.read_text(), start_line, end_line, new)

    def _replace_lines(self, rel: str, full: Path, text: str, start_line: int | None, end_line: int | None,
                       new: str) -> str:
        if digest(text) not in (self.numbered.get(rel), self.known.get(rel)):  # known: shown in its bundle
            return (f"error: not replaced: {rel} is not as you last read it (or you have not read it), so its line "
                    f"numbers may have moved. Call read_file(path=\"{rel}\") now, then replace_lines with the "
                    f"numbers it shows.")
        rows = text.split("\n")
        last = len(rows) - 1 if text.endswith("\n") else len(rows)
        try:
            a = int(start_line if start_line is not None else end_line or 0)
            b = int(end_line if end_line is not None else a)
        except (TypeError, ValueError):
            return "error: start_line and end_line are the whole numbers read_file shows in front of the lines."
        if not 1 <= a <= b <= last:
            return (f"error: {rel} has lines 1 to {last}; start_line {a} to end_line {b} is not a part of it. To add "
                    f"after the last line, replace it with itself plus the new lines.")
        bare = edits.unnumbered(new)
        put = (new if bare is None else bare).rstrip("\n")
        result = "\n".join(rows[:a - 1] + (put.split("\n") if put.strip() else []) + rows[b:])
        if err := self._rewrite_error(rel, text, result) or self._malformed(rel, result):
            return err
        if result == text:
            return (f"error: nothing changed: lines {a}-{b} of {rel} are exactly that already. If the file is right, "
                    f"the failure is somewhere else: read what the latest test run names.")
        full.write_text(result)
        self._changed(rel, text, result)
        count = len(result.split("\n")) - len(rows) + (b - a + 1)
        whole = result.count("\n") <= edits.WHOLE_LINES
        if whole:
            self.numbered[rel] = digest(result)
        there = numbered(result) if whole else numbered(result, max(1, a - 3), a + count + 2)
        how = ("The file now:" if whole else
               "It reads there now (read_file before the next edit by line number: the lines after it moved):")
        return (f"edited {rel}: lines {a}-{b} replaced with {count} line{'s' if count != 1 else ''}. {how}\n{there}"
                f"{self._broken(rel, result)}")

    def _changed(self, rel: str, before: str | None, after: str) -> None:
        """Count a write as a change of the run (runtime's no-progress rule) when it leaves `rel` as it has not been
        in this run: R-151 wrote the same two versions of one line of requirements.txt in turn for 80 steps, each
        write "progress", each test run the same failure."""
        seen = self.versions.setdefault(rel, {hash(before)})
        if hash(after) not in seen:
            seen.add(hash(after))
            self.changes += 1

    def _malformed(self, rel: str, result: str) -> str:
        """An error when the file would not keep the format its kind of run writes (access.FORMATS), else ""."""
        why = access.malformed(self.mode, self.root, rel.replace("\\", "/"), result)
        return f"error: {why}" if why else ""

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
        if gone <= treeguard.lost_share(original, now or "") or not self._rewrites(rel, original, now or "", result):
            return ""
        return (f"error: refused, {gone:.0%} of the code {rel} had when you started would be gone. {REWRITE_HINT}"
                f"{UNDO_HINT if self.ticket_start else ''}")

    def t_search(self, pattern: str, path: str = "."):
        rx = re.compile(pattern)
        base = self._path(path)
        if not base.exists():
            return f"error: {path} does not exist. list_files shows what does; search without path looks everywhere."
        hits = []
        for f in [base] if base.is_file() else base.rglob("*"):  # a file as path: QA got "no matches" six times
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

    def _check_instead(self, named: str) -> str:
        """An acceptance check asked for by hand (a shell command, a target of run_tests), run as the gate runs it:
        '' when this run has no gate to ask."""
        if CHECK_NAMED in self.hooks and (said := self.hooks[CHECK_NAMED](named)):
            return CHECK_BY_HAND.replace(AS_RUN_CHECKS, AS_NAMED) + str(said)
        if "run_checks" in self.hooks:
            return CHECK_BY_HAND + str(self.hooks["run_checks"]())
        return ""

    def t_run_tests(self, target: str = ""):
        """The supervisor on the recipe manager's vendor lane asked run_tests for the REQ-4 check: it ran without
        the app, said "connection refused", and the diagnosis never saw what the app answers ("no such table")."""
        if f"{PROTECTED}/acceptance/" in target and (said := self._check_instead(target)):
            return said
        return self.hooks["run_tests"](**({"target": target} if target else {}))

    def t_run_command(self, command: str, timeout: int | None = None):
        before = self._snapshot()
        if self.mode == "reviewer" and (err := _read_only_error(command, guarded=bool(before))):
            return err
        if self.mode == "builder" and self.ticket and (m := _GIT_WRITE.search(command)):
            return GIT_IS_LOOPSMITHS.format(verb=m.group(2))
        # the recipe manager's worker on the vendor bug ran the acceptance test by hand 13 times in two runs: each
        # time a server left running in its sandbox answered 500 with the code it was started with
        by_hand = TEST_RUN.search(command) and f"{PROTECTED}/acceptance/" in command
        if by_hand and (said := self._check_instead(command)):
            return said
        limit = min(timeout or config.COMMAND_TIMEOUT, 1800)
        server = longrun.looks_like_server(command)
        if server:
            limit = min(limit, longrun.PROBE_SECONDS)
        own = treeguard.own_folder(self.root) if self.guard else None
        # the declared dependencies first, as before every test run (a stamp check once they are in): a worker's own
        # pytest saw "No module named psycopg2" in a sandbox Loopsmith had not installed requirements.txt in yet
        pre = deps.command(self.root)
        code, out = run_shell(f"{pre}; {command}" if pre else command, self.root, limit)
        note = longrun.probe_note(command, limit) if server and code == 124 else ""
        if own and (undone := treeguard.tidy_own_folder(self.root, own, command)):
            note += (f"\n[undone in {PROTECTED}/: {', '.join(undone)}. These files only show Loopsmith's state; "
                     f"changing or copying them changes nothing.{access.PLAN_HINT if self.mode == 'builder' else ''}]")
        if code == 0 and HAND_INSTALL.search(command):
            self.hand_installed += deps.pip_packages(command)
            if _env_agent_on():
                note += INSTALLED_HERE
        # a test run says what failed, as run_tests does, instead of its first and its last characters
        shown = phases.digest(out, int(config.TOOL_OUTPUT_LIMIT)) if TEST_RUN.search(command) else _truncate(out)
        return f"exit code: {code}\n{shown}{note}{self._undo_forbidden(before)}"

    def t_finish(self, summary: str, tests_run=None, test_results: str = "", known_limitations=None,
                 open_issues=None):
        verified = ""
        if self.finish_gate is not None:
            passed, verified = self.finish_gate()
            if not passed:
                self.refused = verified
                self.refusals += 1
                return verified + self._refusal_note()  # the refusal: what failed, with its output
        results = str(test_results)
        if verified:  # what Loopsmith ran, not only what the worker says it ran
            results = "\n".join(x for x in (results, f"Verified before QA (finish gate):\n{verified}") if x)
        self.report = {"summary": str(summary), "tests_run": _str_list(tests_run), "test_results": results,
                       "known_limitations": _str_list(known_limitations), "open_issues": _str_list(open_issues)}
        return summary

    def _refusal_note(self) -> str:
        """Bounds a worker that keeps calling finish while the same checks fail: it is warned once before its
        last try, and then the run ends as failed (the ticket's failure, which the supervisor diagnoses)."""
        if not self.max_refusals:
            return ""
        if self.refusals >= self.max_refusals:
            self.ended = (f"finish refused {self.refusals} times in this run; the run ends here. Last refusal:\n"
                          f"{self.refused}")
            return (f"\n\nThis was refused finish number {self.refusals}: your run ends now and counts as a failure "
                    f"of the ticket.")
        if self.refusals == self.max_refusals - 1:
            return ("\n\nWARNING: your next refused finish ends this run as a failure. Do not call finish again "
                    "until run_tests shows the failing tests passing; change your approach instead of repeating it.")
        return ""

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
                         repro_steps=None, tickets=""):
        needs = bool(needs_review) and not bool(passed)
        verdict = {"passed": bool(passed) and not needs, "evidence": evidence,
                   "fix_instructions": fix_instructions, "check_is_wrong": bool(check_is_wrong),
                   "outcome": "NEEDS_REVIEW" if needs else ("PASS" if passed else "FAIL"),
                   "missing": str(missing), "repro_steps": _str_list(repro_steps),
                   "tickets": list(dict.fromkeys(re.findall(r"TKT-\d+", str(tickets))))}
        if self.verdict_gate is not None and (refused := self.verdict_gate(verdict)):
            return refused  # an "error: ..." reply: the judge corrects its verdict in the same run
        return json.dumps(verdict)
