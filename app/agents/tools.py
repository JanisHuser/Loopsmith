"""Sandboxed file/shell tools the agents use. Everything is confined to the project workspace."""
import json
import os
import re
import shutil
import signal
import subprocess
from pathlib import Path

from ..core import config
from ..workspace import longrun
from ..project.stories import lines

IGNORE_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".pytest_cache",
               ".mypy_cache", "target", ".next", ".idea", ".vscode"}
PROTECTED = ".loopsmith"  # acceptance tests + checks live here; the builder may not touch them


# List parameters are plain text on purpose: local models (qwen3-coder via Ollama) often emit broken XML for
# array arguments, which the server cannot parse. Handlers accept real lists too (see lines() / id_list()).
def _lines(description: str = "") -> dict:
    return {"type": "string", "description": f"{description + ' ' if description else ''}(one item per line)"}


def _ids(description: str) -> dict:
    return {"type": "string", "description": f"{description} (comma-separated, e.g. REQ-1, REQ-2)"}


def id_list(v) -> list[str]:
    """'REQ-1, REQ-2' / 'REQ-1\nREQ-2' / ['REQ-1'] -> ['REQ-1', 'REQ-2']"""
    items = v if isinstance(v, list) else re.split(r"[,\s]+", str(v or ""))
    return [str(x).strip() for x in items if str(x).strip()]


def _fn(name, description, props, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": props, "required": required}}}


DEFS = {
    "list_files": _fn("list_files", "List files in the workspace (recursive tree).",
                      {"path": {"type": "string", "description": "Directory, default '.'"},
                       "depth": {"type": "integer", "description": "Max depth, default 3"}}, []),
    "read_file": _fn("read_file", "Read a text file with line numbers.",
                     {"path": {"type": "string"},
                      "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"]),
    "write_file": _fn("write_file", "Create or overwrite a file with the full content.",
                      {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    "edit_file": _fn("edit_file", "Replace an exact, unique snippet in a file. Read the file first.",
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
                                 "description": "Optional: a test file or filter appended to the command"}}, []),
    "run_app": _fn("run_app",
                   "RUN: start the app in the background, wait until it is ready, run the smoke command and always "
                   "stop it. Returns where it failed (start/ready/smoke) plus the app log. Separate from testing.",
                   {}, []),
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
    "dispute_check": _fn("dispute_check",
                         "Use ONLY if an acceptance check is itself wrong (contradicts the requirement or contract). "
                         "An independent verifier will review it. You cannot edit checks yourself.",
                         {"req_id": {"type": "string"}, "reason": {"type": "string"}}, ["req_id", "reason"]),
    "register_check": _fn("register_check",
                          "Register the shell command that verifies a requirement. Exit code 0 means PASS. "
                          "Registering again for the same req_id replaces the previous check.",
                          {"req_id": {"type": "string"},
                           "command": {"type": "string", "description": "Run from the workspace root"},
                           "description": {"type": "string"}}, ["req_id", "command"]),
    "create_ticket": _fn("create_ticket",
                         "Add a ticket to this sprint's backlog. Returns its id (use it in depends_on or parent "
                         "of later tickets).",
                         {"title": {"type": "string"},
                          "type": {"type": "string", "enum": ["story", "task", "chore"]},
                          "description": {"type": "string",
                                          "description": "What to build and where: files, functions, contract parts"},
                          "acceptance": _lines("Done when ... (observable outcomes)"),
                          "story": {"type": "string", "description": "The user story id it belongs to (US-n)"},
                          "requirements": _ids("Requirement ids this ticket serves"),
                          "depends_on": _ids("Ticket ids that must be done first"),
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
    "list_tickets": _fn("list_tickets", "List the tickets of this sprint with their status.", {}, []),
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

# The mockup agent's tools (handlers in mockups.tool_hooks: they write only under docs/mockups/).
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
    "start_implementation": _fn("start_implementation",
                                "Start building: the build loop runs in the background and posts its progress to a "
                                "new Implementation conversation. Call it only when the user asked to start.",
                                {"note": {"type": "string", "description": "what the user asked for, briefly"}},
                                []),
    "update_concept": _fn("update_concept",
                          "Update the product concept. Fields you give replace the current value; omit the rest.",
                          {"problem": {"type": "string"},
                           **{k: _lines() for k in ("goals", "functionality", "constraints", "open_questions",
                                                    "decisions")}},
                          []),
    "mark_no_input_needed": _fn("mark_no_input_needed",
                                "Mark that this turn leaves the user nothing to answer or decide, so the conversation "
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

TERMINAL = {"finish", "submit_verdict"}


def _str_list(v) -> list[str]:
    return lines(v)


def _truncate(s: str, limit: int | None = None) -> str:
    limit = limit or config.TOOL_OUTPUT_LIMIT
    if len(s) <= limit:
        return s
    half = limit // 2
    return s[:half] + f"\n... [{len(s) - limit} chars truncated] ...\n" + s[-half:]


def run_shell(cmd: str, cwd: Path, timeout: int) -> tuple[int, str]:
    """Runs in the project's sandbox container when sandboxes are on, otherwise locally."""
    from ..workspace import sandbox
    pid = sandbox.pid_for(cwd)
    if pid and sandbox.enabled():
        try:
            return sandbox.run(pid, cmd, timeout)
        except Exception as e:  # noqa: BLE001
            return 125, f"sandbox error: {e}"
    shell_exe = shutil.which("bash")
    kwargs = {"cwd": cwd, "stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "text": True,
              "errors": "replace", "env": {**os.environ, "CI": "1", "TERM": "dumb"}}
    if os.name == "posix":
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(cmd, shell=True, executable=shell_exe, **kwargs)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
        out, _ = proc.communicate()
        return 124, (out or "") + f"\n[timed out after {timeout}s and was killed]"


class ToolBox:
    """mode: 'builder' (cannot touch .loopsmith), 'verifier' (writes only in .loopsmith), 'reviewer' (read-only)."""

    def __init__(self, root: Path, mode: str, names: list[str], hooks: dict | None = None, path_check=None):
        self.root = root.resolve()
        self.mode = mode
        self.names = names
        self.hooks = hooks or {}
        self.path_check = path_check  # (rel_path) -> warning text or "", e.g. structure rules
        self.report: dict = {}  # structured finish report of the last run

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

    def execute(self, name: str, args: dict) -> tuple[str, bool]:
        if name not in self.names:
            return f"error: unknown tool {name}. Available: {', '.join(self.names)}", False
        try:
            fn = getattr(self, f"t_{name}", None)
            if fn is None and name in self.hooks:
                return self.hooks[name](**args), name in TERMINAL
            return fn(**args), name in TERMINAL
        except TypeError as e:
            return f"error: bad arguments for {name}: {e}", False
        except Exception as e:  # noqa: BLE001
            return f"error: {e}", False

    # --- tools -------------------------------------------------------------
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
        full.write_text(content)
        warn = self.path_check(self._rel(full)) if self.path_check and new else ""
        return f"wrote {self._rel(full)} ({len(content.splitlines())} lines){warn}"

    def t_edit_file(self, path: str, old: str, new: str):
        full = self._path(path)
        self._check_write(full)
        text = full.read_text()
        n = text.count(old)
        if n == 0:
            return "error: `old` text not found. Re-read the file and copy the snippet exactly."
        if n > 1:
            return f"error: `old` text occurs {n} times; include more surrounding lines to make it unique."
        full.write_text(text.replace(old, new, 1))
        return f"edited {self._rel(full)}"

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
        if self.mode == "reviewer" and re.search(r"(\brm\b|>|\bmv\b|\bgit\s+(commit|reset|checkout))", command):
            return "error: reviewer may only run read-only commands (tests, builds, inspection)"
        limit = min(timeout or config.COMMAND_TIMEOUT, 1800)
        server = longrun.looks_like_server(command)
        if server:
            limit = min(limit, longrun.PROBE_SECONDS)
        code, out = run_shell(command, self.root, limit)
        note = longrun.probe_note(command, limit) if server and code == 124 else ""
        return f"exit code: {code}\n{_truncate(out)}{note}"

    def t_finish(self, summary: str, tests_run=None, test_results: str = "", known_limitations=None,
                 open_issues=None):
        self.report = {"summary": str(summary), "tests_run": _str_list(tests_run), "test_results": str(test_results),
                       "known_limitations": _str_list(known_limitations), "open_issues": _str_list(open_issues)}
        return summary

    def t_submit_verdict(self, passed: bool, evidence: str, fix_instructions: str = "",
                         check_is_wrong: bool = False, needs_review: bool = False, missing: str = "",
                         repro_steps=None):
        needs = bool(needs_review) and not bool(passed)
        return json.dumps({"passed": bool(passed) and not needs, "evidence": evidence,
                           "fix_instructions": fix_instructions, "check_is_wrong": bool(check_is_wrong),
                           "outcome": "NEEDS_REVIEW" if needs else ("PASS" if passed else "FAIL"),
                           "missing": str(missing), "repro_steps": _str_list(repro_steps)})
