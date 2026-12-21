"""Benchmarks of a model as a coding worker, separate from Loopsmith: no import of `app`, standard library only.

One trial: a model gets one small task in a fresh copy of a case's files and works on it with tools (read, write,
edit, run the tests, finish) until it calls finish or its steps run out. The trial is ACCEPTED when the case's hidden
check passes afterwards. Every trial is one JSON line; `summary` rolls trials up per model and variant, with
accepted tasks per minute as the headline.

The variants are the suspects for a low acceptance rate, changed one at a time:
  --brief  short | loopsmith      a brief of a few lines, or the system prompt and task frame a Loopsmith leaf gets
  --tools  min | loopsmith        only the tools the task needs, or the 18 tools a Loopsmith leaf gets
  --edit   old_new | lines | whole | symbol | fenced  how a file is changed with --tools min: exact old text, line
                                  numbers, the whole file, a function / method / class by its name (no old text to
                                  copy), or the same written as plain text with the code in a fenced block (no code
                                  inside the JSON of a tool call)
  --edit   body                   no agent at all, the leaf builder of docs/requirements/harness.md: for every stub of
                                  the case one call without tools, the answer is the body, code splices it into
                                  the file and runs the stub's tests; a second call gets the gate's output
  --think  off | on               the model's reasoning before each step (Qwen3: enable_thinking)
  --gate   on | off               finish is refused while the visible tests fail, as Loopsmith's finish gate does

Usage (inside a container that reaches the model server):
  python bench.py run --base-url http://host.docker.internal:8080/v1 --model qwen3-8b --trials 3 > trials.jsonl
  python bench.py summary trials.jsonl
  python bench.py selftest            # no model: every case fails as it is and passes with its solution
"""
import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
PROMPTS = HERE / "prompts"
MAX_OUTPUT = 3000  # characters of a tool's answer the model gets
MAX_REFUSALS = 3  # finishes refused in one trial before it ends
MAX_FAILED = 4  # failed calls of a trial that are kept with their arguments
SHORT = ("You are a software engineer working in a small Python repository. Do exactly the task you are given, with "
         "the tools you have: read the files you need, change them, run the tests, and call finish when the tests "
         "pass. Change only what the task needs. Never change a test that exists unless the task says so.")

Tool = dict[str, Any]
Said = tuple[str, str]  # a tool's answer, and the kind of error it is ('' when it worked)


def _tool(name: str, description: str, /, **params: str) -> Tool:
    props = {k: {"type": "integer" if v.startswith("int:") else "string", "description": v.split(":", 1)[-1]}
             for k, v in params.items()}
    return {"type": "function", "function": {"name": name, "description": description,
                                             "parameters": {"type": "object", "properties": props,
                                                            "required": [k for k, v in params.items()
                                                                         if not v.startswith("opt:")]}}}


LIST = _tool("list_files", "List the files of the repository.")
READ = _tool("read_file", "Read a file. Its lines are shown with their numbers.", path="the file")
TESTS = _tool("run_tests", "Run the tests (pytest) and show the result.", target="opt:a test file or test id")
FINISH = _tool("finish", "Say that the task is done. Call it once the tests pass.", summary="what you did")
WRITE = _tool("write_file", "Create a file, or replace all of it.", path="the file", content="its content")
EDIT_TOOLS: dict[str, list[Tool]] = {
    "old_new": [WRITE, _tool("edit_file", "Replace one piece of a file. `old` must be the exact text that is in the "
                                          "file now, once.", path="the file", old="the exact text to replace",
                             new="the new text")],
    "lines": [WRITE, _tool("replace_lines", "Replace lines start_line to end_line of a file (the numbers read_file "
                                            "shows) with new text.", path="the file",
                           start_line="int:first line to replace", end_line="int:last line to replace",
                           new="the new text for these lines")],
    "whole": [_tool("write_file", "Create a file, or replace all of it. This is the only way to change a file: "
                                  "send the complete new content.", path="the file", content="its complete content")],
}
EDIT_TOOLS["symbol"] = [
    WRITE,
    _tool("replace_symbol", "Replace a whole function, method, class or top-level assignment of a Python file with "
                            "new code. You name it and send its complete new code; you never copy the old code.",
          path="the file", name="its name as in the file; a method as Class.method",
          new="its complete new code, from its def or class line (or its decorators) on"),
    _tool("insert_code", "Insert new code (functions, methods, imports, statements) into a Python file, next to a "
                         "function, method, class or assignment that you name, at that one's indentation. Give "
                         "neither after nor before to append at the end of the file.", path="the file",
          new="the code to insert", after="opt:the name it goes after; a method as Class.method",
          before="opt:the name it goes before; TOP for the first line of the file"),
]
EDIT_TOOLS["fenced"] = []
FENCED = """

To create or change a file you do NOT call a tool. You write plain text: a line that says what, and below it a fenced
code block with the code.
- `FILE: path` and the complete content of the file (a new file, or a small one).
- `REPLACE name IN path` and the complete new code of that function, method (Class.method), class or assignment.
- `INSERT AFTER name IN path` or `INSERT BEFORE name IN path` and the new code that goes there.
One or more of these in an answer. You are told what was changed. Reading files, running the tests and finish stay
tool calls."""
HEAD = re.compile(r"^[ `*#]*(FILE|REPLACE|INSERT AFTER|INSERT BEFORE):?[ `*]+(.+?)[ `*:]*$")
BLOCK = re.compile(r"^(?P<before>[^\n]*)\n+```[\w+-]*\n(?P<code>.*?)\n```", re.M | re.S)
NO_HEAD = ("error: nothing was changed: a code block needs a line that says where it goes, right above it: "
           "`FILE: path`, `REPLACE name IN path`, `INSERT AFTER name IN path` or `INSERT BEFORE name IN path`.")
EDIT_TOOLS["body"] = []
BODY_SKILL = """You write the body of ONE Python function. You get the file it is in, the function to write and its tests.
Other functions of the file may still raise NotImplementedError: others write them, call them as their signatures and
docstrings say.

Answer with the body only, in one fenced code block: the lines that go below the signature and the docstring. No
signature, no docstring, no other function, no explanation."""
BODY_TRIES = 2  # the ladder's first two steps: one call, then one more with the gate's output
PLAN = ("\n\nBefore the code, write one line for every assertion of the tests that calls this function: the call, and "
        "what it must return or raise. Then the body, in one fenced code block.")
RULES = ("\n\nBefore the code, write one line for every rule the docstring states and one for every assertion of the "
         "tests that calls this function: the call, and what it must return or raise. Then the body, in one fenced "
         "code block, with one branch or expression for each of those lines.")
PLANS = {"": "", "tests": PLAN, "rules": RULES}
FRESH = ("\n\nThis body was tried and did NOT pass. Do not send it again:\n```python\n{body}\n```\nIt failed with:\n{out}"
         "\n\nFirst say in one or two sentences why it gives this result for this input. Then write a body that is "
         "different where it went wrong, in one fenced code block.")
WHY = ("That body did not pass:\n{out}\n\nNo code now. Say in one or two sentences what the body must do "
       "differently so that this passes: name the input and what has to happen for it.")
ADVISED = ("\n\nAn earlier body did not pass. What it got wrong, and what yours must do:\n{advice}\n\nWrite the body "
           "so that it does this, in one fenced code block.")
AGAIN = {  # what a failed body is answered with
    "same": "Answer with the corrected body only, in one fenced code block.",
    "fresh": "",  # FRESH, in a conversation of its own
    "ladder": "",  # diagnose first, then advice
    "advice": "",  # WHY in this conversation, then ADVISED in one of its own: the old body is not shown again
    "diagnose": ("Do not send that body again. First say in one or two sentences why it gives this result for this "
                 "input. Then write a body that is different where it went wrong, in one fenced code block."),
}
FENCE = re.compile(r"```[\w+-]*\n(.*?)\n?```", re.S)
# Tools of a Loopsmith leaf that a small task in a library never needs: a call to one is counted as off the task.
OFF_TASK = {
    "run_app": "error: this project is a library, it has no app to run. run_tests is how you check it.",
    "allow_rewrite": "noted",
    "ask_clarification": "noted: go on with your assumption",
    "read_comments": "(no comments)",
    "write_comment": "noted",
    "use_skill": "Loaded. Read the failing test and the code it calls, change one thing, run the test again.",
}


# ---------------------------------------------------------------- a stub and its body

def find_def(text: str, name: str) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    """The function a dotted name stands for (Class.method), or None."""
    try:
        node: ast.AST = ast.parse(text)
    except SyntaxError:
        return None
    for part in name.split("."):
        node = next((c for c in getattr(node, "body", []) if getattr(c, "name", None) == part), ast.Pass())
    return node if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) else None


def _after_docstring(node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """The line (from 1) after which the body proper starts: the end of its docstring, or of its signature."""
    first = node.body[0]
    has_doc = isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str)
    return int(first.end_lineno or first.lineno) if has_doc else first.lineno - 1


def body_of(text: str, name: str) -> str:
    """The body of a function as it stands in a file, without its docstring, not indented."""
    node = find_def(text, name)
    if node is None:
        raise ValueError(f"no function {name}")
    return textwrap.dedent("\n".join(text.split("\n")[_after_docstring(node):node.end_lineno]))


def body_from(answer: str, name: str) -> str:
    """The body an answer gives for the stub `name`. ValueError says why an answer is refused."""
    blocks = FENCE.findall(answer)  # the last one: an answer may reason first, or show the old body
    code = textwrap.dedent((blocks[-1] if blocks else answer).strip("\n"))
    short = name.split(".")[-1]
    own = find_def(code, short)
    if own is not None:  # it sent the signature too: only its body is taken, and nothing may stand beside it
        if any(isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and n.name != short
               for n in ast.parse(code).body):
            raise ValueError(f"the answer holds another function or class beside {short}: send the body of {short} only")
        if len(own.body) == 1 and _after_docstring(own) == (own.body[0].end_lineno or 0):
            raise ValueError("the answer holds a docstring and no body")
        code = body_of(code, short)
    if not code.strip():
        raise ValueError("the answer holds no code")
    try:
        ast.parse("def _():\n" + textwrap.indent(code, "    "))
    except SyntaxError as e:
        raise ValueError(f"the body does not parse (its line {(e.lineno or 1) - 1}: {e.msg})") from e
    return code


def splice(text: str, name: str, body: str) -> str:
    """The file with this body in place of the stub's: its signature and docstring stay as they are."""
    node = find_def(text, name)
    if node is None:
        raise ValueError(f"no function {name}")
    rows = text.split("\n")
    rows[_after_docstring(node):node.end_lineno] = textwrap.indent(body, " " * (node.col_offset + 4)).split("\n")
    return "\n".join(rows)


# ---------------------------------------------------------------- the workspace of one trial

def numbered(text: str, first: int = 1) -> str:
    return "\n".join(f"{i:>4}| {line}" for i, line in enumerate(text.split("\n"), first))


def run_pytest(root: Path, target: str, full: bool = False) -> tuple[int, str]:
    """full: both sides of a failed comparison whole (pytest abbreviates them otherwise: 'id,name,gram...20'), and
    only the failing line of the traceback."""
    how = ["-vv", "--tb=short"] if full else ["-q"]
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", *how, "-x", "-p", "no:cacheprovider", *target.split()],
                           cwd=root, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return 124, "the tests did not end within 120 seconds"
    return r.returncode, r.stdout + r.stderr


class Workspace:
    """A copy of a case's files, and the tools that work on it. Every tool returns its answer and an error kind."""

    def __init__(self, case: Path, root: Path, stubs: bool = False):
        """stubs: the repository as a designer and the Verifier leave it, signatures with empty bodies and the
        locked tests, instead of the one a worker with tools starts from."""
        self.case, self.root = case, root
        self.task = (case / "task.md").read_text() if (case / "task.md").is_file() else ""
        shutil.copytree(case / "files", root, dirs_exist_ok=True)
        if stubs:
            shutil.copytree(case / "stubs", root, dirs_exist_ok=True)
            shutil.copytree(case / "check", root / "tests", dirs_exist_ok=True)

    def _path(self, path: object) -> Path | None:
        p = (self.root / str(path or "").strip().lstrip("/")).resolve()
        return p if p.is_relative_to(self.root.resolve()) else None

    def _missing(self, path: object) -> Said:
        return f"error: {path} does not exist. list_files shows what does.", "no_file"

    def files(self) -> list[str]:
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*")
                      if p.is_file() and not {"__pycache__", ".pytest_cache"} & set(p.parts))

    def list_files(self, **_: object) -> Said:
        return "\n".join(self.files()), ""

    def read_file(self, path: object = "", start_line: object = None, end_line: object = None, **_: object) -> Said:
        p = self._path(path)
        if p is None or not p.is_file():
            return self._missing(path)
        rows = p.read_text().split("\n")
        try:
            a = max(1, int(str(start_line))) if start_line not in (None, "") else 1
            b = min(len(rows), int(str(end_line))) if end_line not in (None, "") else len(rows)
        except ValueError:
            return "error: start_line and end_line must be numbers", "bad_args"
        return numbered("\n".join(rows[a - 1:b]), a), ""

    def write_file(self, path: object = "", content: object = "", **_: object) -> Said:
        p = self._path(path)
        if p is None or not str(path or "").strip():
            return "error: give the path of a file inside the repository", "bad_path"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(str(content))
        return f"wrote {path} ({len(str(content).splitlines())} lines)", ""

    def edit_file(self, path: object = "", old: object = "", new: object = "", **_: object) -> Said:
        p = self._path(path)
        if p is None or not p.is_file():
            return self._missing(path)
        text, old = p.read_text(), str(old)
        n = text.count(old) if old else 0
        if n == 0:
            return ("error: `old` text not found in the file as it is now. Read the file and copy the text exactly, "
                    "with its indentation."), "edit_miss"
        if n > 1:
            return f"error: `old` text occurs {n} times; include more surrounding lines to make it unique.", "edit_many"
        if old == str(new):
            return "error: nothing changed: `old` and `new` are the same text.", "edit_same"
        p.write_text(text.replace(old, str(new), 1))
        return f"edited {path}", ""

    def replace_lines(self, path: object = "", start_line: object = 0, end_line: object = 0, new: object = "",
                      **_: object) -> Said:
        p = self._path(path)
        if p is None or not p.is_file():
            return self._missing(path)
        rows = p.read_text().split("\n")
        try:
            a, b = int(str(start_line)), int(str(end_line))
        except ValueError:
            return "error: start_line and end_line must be numbers", "bad_args"
        if not 1 <= a <= b <= len(rows):
            return f"error: {path} has lines 1 to {len(rows)}; {a} to {b} is not a part of it.", "bad_lines"
        put = str(new).rstrip("\n").split("\n")
        rows[a - 1:b] = put
        p.write_text("\n".join(rows))
        lo = max(1, a - 2)
        return (f"edited {path}: lines {a}-{b} replaced. It reads there now:\n"
                + numbered("\n".join(rows[lo - 1:a + len(put) + 1]), lo)), ""

    def _span(self, text: str, name: str) -> tuple[int, int, int] | None:
        """The first and last line (from 1) and the indentation of the thing a dotted name stands for."""
        try:
            node: ast.AST = ast.parse(text)
        except SyntaxError:
            return None
        for part in name.strip().split("."):
            for child in getattr(node, "body", []):
                names = ([child.name] if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
                         else [t.id for t in child.targets if isinstance(t, ast.Name)] if isinstance(child, ast.Assign)
                         else [child.target.id] if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name)
                         else [])
                if part in names:
                    node = child
                    break
            else:
                return None
        line = int(getattr(node, "lineno", 1))
        first = min([line, *(d.lineno for d in getattr(node, "decorator_list", []))])
        return first, int(getattr(node, "end_lineno", None) or line), int(getattr(node, "col_offset", 0))

    def _names(self, text: str) -> str:
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return "(the file does not parse)"
        out = []
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                out += [node.name, *(f"{node.name}.{m.name}" for m in node.body if isinstance(m, ast.FunctionDef))]
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                out.append(node.name)
            elif isinstance(node, ast.Assign):
                out += [t.id for t in node.targets if isinstance(t, ast.Name)]
        return ", ".join(out)

    def _put(self, p: Path, rows: list[str], path: object, what: str) -> Said:
        """Writes a Python file only when it still parses: a change that breaks it is not made."""
        text = "\n".join(rows)
        try:
            ast.parse(text)
        except SyntaxError as e:
            return (f"error: not changed: with this code {path} would no longer parse (line {e.lineno}: {e.msg}). "
                    "Send the complete, correct code again."), "syntax"
        p.write_text(text)
        return what, ""

    def replace_symbol(self, path: object = "", name: object = "", new: object = "", **_: object) -> Said:
        p = self._path(path)
        if p is None or not p.is_file():
            return self._missing(path)
        text = p.read_text()
        span = self._span(text, str(name))
        if span is None:
            return f"error: {path} has no {name}. It has: {self._names(text)}.", "no_symbol"
        first, last, indent = span
        rows = text.split("\n")
        rows[first - 1:last] = textwrap.indent(textwrap.dedent(str(new)).strip("\n"), " " * indent).split("\n")
        return self._put(p, rows, path, f"replaced {name} in {path}")

    def insert_code(self, path: object = "", new: object = "", after: object = "", before: object = "",
                    **_: object) -> Said:
        p = self._path(path)
        if p is None or not p.is_file():
            return self._missing(path)
        text = p.read_text()
        rows = text.rstrip("\n").split("\n")
        code = textwrap.dedent(str(new)).strip("\n")
        anchor = str(after or before or "").strip()
        if anchor == "TOP":
            rows[0:0] = [*code.split("\n"), ""]
        elif not anchor:
            rows += ["", "", *code.split("\n")]
        else:
            span = self._span(text, anchor)
            if span is None:
                return f"error: {path} has no {anchor}. It has: {self._names(text)}.", "no_symbol"
            first, last, indent = span
            gap = [""] if indent else ["", ""]
            put = textwrap.indent(code, " " * indent).split("\n")
            at = last if after else first - 1
            rows[at:at] = [*gap, *put] if after else [*put, *gap]
        return self._put(p, [*rows, ""], path, f"inserted into {path}" + (f", {'after' if after else 'before'} {anchor}"
                                                                         if anchor else ", at its end"))

    def fenced(self, content: str) -> list[tuple[str, str, str]]:
        """The changes an answer wrote as plain text (FENCED): (what, its answer, the kind of error) for each."""
        out: list[tuple[str, str, str]] = []
        for block in BLOCK.finditer("\n" + content):
            code = str(block["code"])
            head = HEAD.match(block["before"].strip())
            if head is None and (inside := HEAD.match(code.split("\n")[0].strip())):  # the line as the block's first
                head, code = inside, code.split("\n", 1)[-1]
            if head is None:
                continue
            what, where = head.groups()
            name, _, path = where.rpartition(" IN ")
            if what == "FILE":
                said = self.write_file(where.strip(), code + "\n")
            elif not name:
                said = f"error: write `{what} name IN path`: {where!r} names no file.", "bad_format"
            elif what == "REPLACE":
                said = self.replace_symbol(path.strip(), name.strip(), code)
            else:
                said = self.insert_code(path.strip(), code, **{what.split()[1].lower(): name.strip()})
            out.append((what.replace(" ", "_"), *said))
        if not out and "```" in content:
            out.append(("CODE", NO_HEAD, "bad_format"))
        return out

    def search(self, pattern: object = "", path: object = "", **_: object) -> Said:
        try:
            rx = re.compile(str(pattern))
        except re.error as e:
            return f"error: not a regular expression: {e}", "bad_args"
        hits = [f"{rel}:{i}: {line.strip()}" for rel in self.files() if rel.startswith(str(path or "").lstrip("./"))
                for i, line in enumerate((self.root / rel).read_text(errors="replace").split("\n"), 1)
                if rx.search(line)]
        return "\n".join(hits[:60]) or "(no match)", ""

    def run_command(self, command: object = "", **_: object) -> Said:
        try:
            r = subprocess.run(["sh", "-c", str(command)], cwd=self.root, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return "error: the command did not end within 60 seconds", "timeout"
        return f"exit code: {r.returncode}\n{(r.stdout + r.stderr)[-MAX_OUTPUT:]}", ""

    def run_tests(self, target: object = "", **_: object) -> Said:
        code, out = run_pytest(self.root, str(target or "").strip() or "tests")
        return f"exit code: {code}\n{out[-MAX_OUTPUT:]}", ""

    def run_checks(self, **_: object) -> Said:
        return self.run_tests()

    def read_task(self, **_: object) -> Said:
        return self.task, ""

    def undo_changes(self, **_: object) -> Said:
        shutil.copytree(self.case / "files", self.root, dirs_exist_ok=True)
        return "the files of the project are as they were before your run", ""

    def accepted(self) -> tuple[bool, str]:
        """The case's hidden check, run on what the trial left: its test files replace those of the same name."""
        shutil.copytree(self.case / "check", self.root / "tests", dirs_exist_ok=True)
        code, out = run_pytest(self.root, "tests")
        return code == 0, out[-600:]


# ---------------------------------------------------------------- the model

def chat(base_url: str, model: str, messages: list, tools: list, think: bool, temperature: float,
         timeout: int = 900) -> dict:
    body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": 4096,
            "chat_template_kwargs": {"enable_thinking": think}, **({"tools": tools} if tools else {})}
    if not think:
        body["reasoning_effort"] = "none"
    req = urllib.request.Request(base_url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out: dict = json.load(r)
    return out


# ---------------------------------------------------------------- one trial

def tools_for(kind: str, edit: str) -> list[Tool]:
    if kind == "loopsmith":
        tools: list[Tool] = json.loads((PROMPTS / "loopsmith-tools.json").read_text())
        return tools
    return [LIST, READ, TESTS, *EDIT_TOOLS[edit], FINISH]


def prompts_for(kind: str, ws: Workspace) -> tuple[str, str]:
    """The system prompt and the first user message."""
    if kind == "short":
        return SHORT, ws.task
    if kind == "fenced":
        return SHORT + FENCED, ws.task
    frame = (PROMPTS / "loopsmith-task.md").read_text()
    return ((PROMPTS / "loopsmith-system.md").read_text(),
            frame.replace("{{TASK}}", ws.task.strip()).replace("{{FILES}}", "\n".join(ws.files())))


def trial(case: Path, ask: Callable[[list, list], dict], edit: str = "old_new", brief: str = "short",
          tools_kind: str = "min", gate: bool = True, max_steps: int = 40, keep: bool = False) -> dict:
    """One model on one case. ask(messages, tools) -> the model server's answer (so a test can script a model)."""
    tools = tools_for(tools_kind, edit)
    known = {t["function"]["name"] for t in tools}
    errors: Counter[str] = Counter()
    used: Counter[str] = Counter()
    trace: list[str] = []  # every tool call in turn, with the kind of its error: "edit_file!edit_miss"
    failed: list[dict] = []  # the first calls that failed, with their arguments: what the model actually sent
    rec: dict[str, Any] = {"case": case.name, "edit": edit if tools_kind == "min" else "loopsmith", "brief": brief,
                           "tools": tools_kind, "gate": gate, "steps": 0, "calls": 0, "tool_calls": 0, "prompt": 0,
                           "first_prompt": 0, "completion": 0, "refused": 0, "finished": False, "end": "steps"}
    llm = 0.0
    started = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        ws = Workspace(case, Path(tmp) / "repo")
        system, user = prompts_for("fenced" if edit == "fenced" and brief == "short" else brief, ws)
        messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        silent = 0
        while rec["steps"] < max_steps and rec["end"] == "steps":
            rec["steps"] += 1
            t0 = time.time()
            try:
                answer = ask(messages, tools)
                msg = answer["choices"][0]["message"]
            except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, IndexError) as e:
                rec["end"] = f"model error: {str(e)[:160]}"
                break
            llm += time.time() - t0
            rec["calls"] += 1
            usage = answer.get("usage") or {}
            rec["prompt"] += int(usage.get("prompt_tokens") or 0)
            rec["first_prompt"] = rec["first_prompt"] or int(usage.get("prompt_tokens") or 0)
            rec["completion"] += int(usage.get("completion_tokens") or 0)
            calls = msg.get("tool_calls") or []
            said: dict = {"role": "assistant", "content": msg.get("content") or ""}
            if calls:
                said["tool_calls"] = calls
            messages.append(said)
            written = ws.fenced(said["content"]) if edit == "fenced" else []
            for what, text, kind in written:
                rec["tool_calls"] += 1
                used[what] += 1
                trace.append(f"{what}!{kind}" if kind else what)
                errors.update([kind] if kind else [])
            changed = "\n".join(text for _, text, _ in written)[:MAX_OUTPUT]
            if written and not calls:
                silent = 0
                messages.append({"role": "user", "content": changed})
                continue
            if not calls:
                silent += 1
                errors["no_tool_call"] += 1
                if silent >= 3:
                    rec["end"] = "no tool call three times in a row"
                messages.append({"role": "user", "content": "Call a tool: go on with the task, or call finish."})
                continue
            silent = 0
            for c in calls:
                rec["tool_calls"] += 1
                name = str(c["function"]["name"])
                used[name] += 1
                text, kind = execute(ws, name, c["function"].get("arguments"), known, gate)
                trace.append(f"{name}!{kind}" if kind else name)
                if kind == "bad_json":  # the model server refuses a history with arguments that are not JSON
                    c["function"]["arguments"] = "{}"
                if kind:
                    errors[kind] += 1
                    if kind != "refused" and len(failed) < MAX_FAILED:
                        failed.append({"step": rec["steps"], "tool": name, "kind": kind,
                                       "arguments": str(c["function"].get("arguments"))[:600]})
                if name == "finish" and not kind:
                    rec["finished"], rec["end"] = True, "finish"
                elif kind == "refused":
                    rec["refused"] += 1
                    if rec["refused"] >= MAX_REFUSALS:
                        rec["end"] = f"finish refused {MAX_REFUSALS} times"
                messages.append({"role": "tool", "tool_call_id": c.get("id") or "", "content": text[:MAX_OUTPUT]})
            if written:  # the changes were made before the calls of the same answer ran
                messages.append({"role": "user", "content": changed})
        rec["accepted"], rec["check"] = ws.accepted()
    if keep:
        rec["messages"] = messages
    rec.update(seconds=round(time.time() - started, 1), llm_seconds=round(llm, 1), errors=dict(errors),
               used=dict(used), trace=trace, failed=failed, off_task=sum(n for name, n in used.items() if name in OFF_TASK))
    return rec


def focused(text: str, name: str) -> str:
    """The stub's own lines once more: its signature and docstring, as they stand in the file."""
    node = find_def(text, name)
    if node is None:
        return ""
    first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
    return "THE FUNCTION TO WRITE:\n```python\n" + textwrap.dedent(
        "\n".join(text.split("\n")[first - 1:_after_docstring(node)])) + "\n```\n\n"


def fill(case: Path, ask: Callable[[list, list], dict], keep: bool = False, retry: str = "same",
         tries: int = BODY_TRIES, again: Callable[[list, list], dict] | None = None, plan: str = "",
         samples: int = 1, full: bool = False, focus: bool = False) -> dict:
    """The leaf builder without an agent: every stub of a case is one call (and more with the gate's output),
    the answer is its body, code puts it into the file and runs the stub's tests. again: who answers after a
    failed body (the same model at a higher temperature, say); default the same as the first call.
    plan: the first call lists what the tests expect before it writes. retry "fresh": a failed body is shown in a
    new conversation instead of as the model's own earlier turn. samples: bodies asked for per call after the
    first one failed its gate; the first that passes is taken (the gate is cheap, a model call is not).
    retry "ladder": a small correction in the same conversation first, then advice in a new one; a body that was
    tried before goes to advice at once. full: the gate's output with both sides of a failed comparison whole.
    focus: the stub's signature and docstring once more at the end of the prompt, after the file and the tests."""
    stubs = json.loads((case / "stubs.json").read_text())
    errors: Counter[str] = Counter()
    how = (f"stub, {tries} calls, retry {retry}" + (f", plan {plan}" if plan else "")
           + (f", {samples} samples" if samples > 1 else "") + (", full output" if full else "")
           + (", focus" if focus else ""))
    rec: dict[str, Any] = {"case": case.name, "edit": "body", "brief": how,
                           "tools": "none", "gate": True,
                           "steps": 0, "calls": 0, "tool_calls": 0, "prompt": 0, "first_prompt": 0, "completion": 0,
                           "refused": 0, "stubs": len(stubs), "filled": 0, "filled_first": 0, "per_stub": []}
    llm, started, kept = 0.0, time.time(), []
    with tempfile.TemporaryDirectory() as tmp:
        ws = Workspace(case, Path(tmp) / "repo", stubs=True)
        for stub in stubs:
            path = ws.root / stub["file"]
            tests = sorted({t.split("::")[0] for t in stub["tests"].split()})
            shown = "\n\n".join(f"{t}:\n```python\n{(ws.root / t).read_text()}```" for t in tests) or "(none of its own)"
            messages = [{"role": "system", "content": BODY_SKILL},
                        {"role": "user", "content": f"THE FILE {stub['file']}:\n```python\n{path.read_text()}```\n\n"
                                                    f"ITS TESTS:\n{shown}\n\n"
                                                    + (focused(path.read_text(), stub["name"]) if focus else "")
                                                    + f"Write the body of `{stub['name']}`." + PLANS[plan]}]
            first = [dict(m) for m in messages]
            filled_at, t_stub, code, kind = 0, time.time(), 1, ""
            tried: set[str] = set()
            for step in range(1, tries + 1):
                for _ in range(1 if step == 1 else samples):
                    t0 = time.time()
                    try:
                        answer = (ask if step == 1 or again is None else again)(messages, [])
                        content = str(answer["choices"][0]["message"].get("content") or "")
                    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, IndexError) as e:
                        rec["end"] = f"model error: {str(e)[:160]}"
                        break
                    llm += time.time() - t0
                    rec["calls"] += 1
                    usage = answer.get("usage") or {}
                    rec["prompt"] += int(usage.get("prompt_tokens") or 0)
                    rec["first_prompt"] = rec["first_prompt"] or int(usage.get("prompt_tokens") or 0)
                    rec["completion"] += int(usage.get("completion_tokens") or 0)
                    before, body = path.read_text(), ""
                    try:
                        body = body_from(content, stub["name"])
                        path.write_text(splice(before, stub["name"], body))
                        code, out = run_pytest(ws.root, stub["tests"], full) if stub["tests"] else (0, "")
                        kind = ("repeated" if body in tried else "gate") if code else ""
                        tried.add(body)
                    except ValueError as e:
                        code, out, kind = 1, f"refused: {e}", "refused"
                    if not code:
                        break
                    errors[kind] += 1
                    path.write_text(before)
                kept.append([*messages, {"role": "assistant", "content": content}])
                if not code or "end" in rec:
                    filled_at = 0 if code else step
                    break
                style = retry if retry != "ladder" else "advice" if kind == "repeated" or step >= 2 else "diagnose"
                if style == "advice":
                    try:
                        told = again or ask
                        why = told([*messages, {"role": "assistant", "content": content},
                                    {"role": "user", "content": WHY.format(out=out[-1500:])}], [])
                        advice = str(why["choices"][0]["message"].get("content") or "").strip()
                    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, IndexError):
                        advice = out[-600:]
                    rec["calls"] += 1
                    rec["completion"] += int((why.get("usage") or {}).get("completion_tokens") or 0) if advice else 0
                    messages = [first[0], {"role": "user", "content": first[1]["content"].removesuffix(PLANS[plan])
                                           + ADVISED.format(advice=FENCE.sub("", advice)[:800])}]
                elif style == "fresh":
                    messages = [first[0], {"role": "user", "content": first[1]["content"].removesuffix(PLANS[plan]) + FRESH.format(
                        body=body or content[:1500], out=out[-1500:])}]
                else:
                    messages += [{"role": "assistant", "content": content},
                                 {"role": "user", "content": f"That body did not pass:\n{out[-1500:]}\n\n{AGAIN[style]}"}]
            rec["filled"] += bool(filled_at)
            rec["filled_first"] += filled_at == 1
            rec["per_stub"].append({"name": stub["name"], "filled_at": filled_at,
                                    "seconds": round(time.time() - t_stub, 1)})
        rec["accepted"], rec["check"] = ws.accepted()
    rec["steps"] = rec["calls"]
    rec["finished"] = rec["filled"] == rec["stubs"]
    rec.setdefault("end", "filled" if rec["finished"] else "not filled")
    if keep:
        rec["messages"] = kept
    rec.update(seconds=round(time.time() - started, 1), llm_seconds=round(llm, 1), errors=dict(errors), used={},
               trace=[f"{s['name']}@{s['filled_at']}" for s in rec["per_stub"]], failed=[], off_task=0)
    return rec


def execute(ws: Workspace, name: str, raw: object, known: set[str], gate: bool) -> Said:
    try:
        args = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or {})
        if not isinstance(args, dict):
            raise ValueError("not an object")
    except ValueError:
        return f"error: the arguments of this {name} call were not valid JSON. Send them again.", "bad_json"
    if name not in known:
        return f"error: there is no tool {name}. Your tools: {', '.join(sorted(known))}.", "unknown_tool"
    if name == "finish":
        code, out = run_pytest(ws.root, "tests") if gate else (0, "")
        if code:
            return (f"error: finish refused: the tests do not pass. Fix what fails and call finish again.\n"
                    f"{out[-1500:]}"), "refused"
        return "noted", ""
    if name in OFF_TASK:
        return OFF_TASK[name], ""
    try:
        text, kind = getattr(ws, name)(**args)
    except TypeError as e:
        return f"error: wrong arguments for {name}: {e}", "bad_args"
    return str(text), str(kind)


# ---------------------------------------------------------------- commands

def cases(names: str) -> list[Path]:
    found = sorted(p for p in CASES.iterdir() if (p / "task.md").is_file())
    return [p for p in found if not names or p.name in names.split(",")]


def cmd_run(a: argparse.Namespace) -> int:
    def ask(messages: list, tools: list) -> dict:
        return chat(a.base_url, a.model, messages, tools, a.think == "on", a.temperature)
    def hot(messages: list, tools: list) -> dict:
        return chat(a.base_url, a.model, messages, tools, a.think == "on", a.retry_temperature)
    for n in range(a.trials):
        for case in cases(a.cases):
            rec = (fill(case, ask, a.messages, a.retry, a.tries, hot, a.plan, a.samples, a.full, a.focus)
                   if a.edit == "body" else
                   trial(case, ask, a.edit, a.brief, a.tools, a.gate == "on", a.max_steps, a.messages))
            rec.update(model=a.model, think=a.think, temperature=a.temperature, trial=n, t=round(time.time()))
            print(json.dumps(rec), flush=True)
            print(f"{a.model} brief={a.brief} tools={a.tools} edit={rec['edit']} think={a.think} {case.name} #{n}: "
                  f"{'ACCEPTED' if rec['accepted'] else 'not accepted'} ({rec['end']}, {rec['steps']} steps, "
                  f"{rec['seconds']}s)", file=sys.stderr, flush=True)
    return 0


KEYS = ("model", "think", "brief", "tools", "edit")


def summarize(rows: list[dict]) -> list[dict]:
    groups: defaultdict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        groups[tuple(r.get(k) for k in KEYS)].append(r)
    out = []
    for key, rs in sorted(groups.items(), key=lambda kv: str(kv[0])):
        n, ok = len(rs), sum(bool(r.get("accepted")) for r in rs)
        minutes = sum(float(r.get("seconds") or 0) for r in rs) / 60
        calls = sum(int(r.get("tool_calls") or 0) for r in rs)
        llm = sum(float(r.get("llm_seconds") or 0) for r in rs)
        errs: Counter[str] = Counter()
        for r in rs:
            errs.update(r.get("errors") or {})
        by_case = {c: f"{sum(bool(r.get('accepted')) for r in rs if r['case'] == c)}/{sum(r['case'] == c for r in rs)}"
                   for c in sorted({r["case"] for r in rs})}
        out.append({**dict(zip(KEYS, key, strict=True)), "trials": n, "accepted": ok, "acceptance": round(ok / n, 2),
                    "accepted_per_minute": round(ok / minutes, 3) if minutes else 0.0,
                    "minutes_per_accepted": round(minutes / ok, 1) if ok else None,
                    "finish_called": sum(bool(r.get("finished")) or int(r.get("refused") or 0) > 0 for r in rs),
                    "steps_median": sorted(int(r.get("steps") or 0) for r in rs)[n // 2],
                    "errors_per_100_calls": round(100 * sum(errs.values()) / calls, 1) if calls else 0.0,
                    "off_task_per_100_calls": round(100 * sum(int(r.get("off_task") or 0) for r in rs) / calls, 1)
                    if calls else 0.0,
                    "top_errors": dict(errs.most_common(4)),
                    "first_prompt_tokens": sorted(int(r.get("first_prompt") or 0) for r in rs)[n // 2],
                    "tokens_per_second": round(sum(int(r.get("completion") or 0) for r in rs) / llm, 1) if llm else 0,
                    **stub_numbers(rs, minutes),
                    "by_case": by_case})
    return out


def stub_numbers(rs: list[dict], minutes: float) -> dict:
    """What only the body builder has: stubs filled, how many at the first call, and stubs filled per minute."""
    n = sum(int(r.get("stubs") or 0) for r in rs)
    if not n:
        return {"stubs_filled": "-", "first_call": "-", "stubs_per_minute": "-"}
    filled = sum(int(r.get("filled") or 0) for r in rs)
    return {"stubs_filled": f"{filled}/{n}", "first_call": f"{sum(int(r.get('filled_first') or 0) for r in rs)}/{n}",
            "stubs_per_minute": round(filled / minutes, 2) if minutes else 0.0}


def cmd_summary(a: argparse.Namespace) -> int:
    rows = [json.loads(line) for f in a.files for line in Path(f).read_text().splitlines() if line.startswith("{")]
    head = (*KEYS, "trials", "acceptance", "accepted_per_minute", "minutes_per_accepted", "steps_median",
            "errors_per_100_calls", "off_task_per_100_calls", "first_prompt_tokens", "tokens_per_second",
            "stubs_filled", "first_call", "stubs_per_minute")
    print("| " + " | ".join(head) + " | by case | top errors |\n|" + "---|" * (len(head) + 2))
    for s in summarize(rows):
        print("| " + " | ".join(str(s[h]) for h in head) + " | "
              + ", ".join(f"{re.sub(r'^[0-9]+_', '', c)} {v}" for c, v in s["by_case"].items()) + " | "
              + ", ".join(f"{k} {v}" for k, v in s["top_errors"].items()) + " |")
    return 0


def cmd_selftest(_: argparse.Namespace) -> int:
    """Every case is a fair task: it is not accepted as it is, and accepted with its reference solution."""
    bad = 0
    for case in cases(""):
        with tempfile.TemporaryDirectory() as tmp:
            before, _ = Workspace(case, Path(tmp) / "a").accepted()
            ws = Workspace(case, Path(tmp) / "b")
            shutil.copytree(case / "solution", ws.root, dirs_exist_ok=True)
            visible, shown = run_pytest(ws.root, "tests")
            after, said = ws.accepted()
            empty, _ = Workspace(case, Path(tmp) / "c", stubs=True).accepted()
            stubbed = Workspace(case, Path(tmp) / "d", stubs=True)
            for stub in json.loads((case / "stubs.json").read_text()):  # the solution's bodies, put in as a leaf's are
                path = stubbed.root / stub["file"]
                path.write_text(splice(path.read_text(), stub["name"],
                                       body_of((case / "solution" / stub["file"]).read_text(), stub["name"])))
            spliced, how = stubbed.accepted()
        ok = not before and after and visible == 0 and not empty and spliced
        bad += not ok
        print(f"{case.name}: {'ok' if ok else 'BROKEN'} (as it is: {'accepted' if before else 'not accepted'}; with "
              f"its solution: visible tests exit {visible}, {'accepted' if after else 'not accepted'}; its stubs "
              f"empty: {'accepted' if empty else 'not accepted'}, with the solution's bodies spliced in: "
              f"{'accepted' if spliced else 'not accepted'})" + ("" if ok else f"\n{shown[-400:]}\n{said}\n{how}"))
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--base-url", required=True)
    r.add_argument("--model", required=True)
    r.add_argument("--trials", type=int, default=3)
    r.add_argument("--cases", default="")
    r.add_argument("--edit", choices=sorted(EDIT_TOOLS), default="old_new")
    r.add_argument("--brief", choices=["short", "loopsmith"], default="short")
    r.add_argument("--tools", choices=["min", "loopsmith"], default="min")
    r.add_argument("--think", choices=["off", "on"], default="off")
    r.add_argument("--gate", choices=["on", "off"], default="on")
    r.add_argument("--temperature", type=float, default=0.2)
    r.add_argument("--max-steps", type=int, default=40)
    r.add_argument("--retry", choices=sorted(AGAIN), default="same", help="--edit body: what a failed body is told")
    r.add_argument("--plan", choices=sorted(PLANS), default="", help="--edit body: what the first call lists before "
                                                                     "it writes: the tests' assertions, the rules too")
    r.add_argument("--full", action="store_true", help="--edit body: the gate's output with whole comparisons")
    r.add_argument("--focus", action="store_true", help="--edit body: the stub once more at the end of the prompt")
    r.add_argument("--samples", type=int, default=1, help="--edit body: bodies asked for per call after the first")
    r.add_argument("--tries", type=int, default=BODY_TRIES, help="--edit body: calls per stub")
    r.add_argument("--retry-temperature", type=float, default=0.2, help="--edit body: temperature after the first call")
    r.add_argument("--messages", action="store_true", help="keep every message of a trial in its record")
    r.set_defaults(fn=cmd_run)
    s = sub.add_parser("summary")
    s.add_argument("files", nargs="+")
    s.set_defaults(fn=cmd_summary)
    sub.add_parser("selftest").set_defaults(fn=cmd_selftest)
    a = p.parse_args(argv)
    code: int = a.fn(a)
    return code


if __name__ == "__main__":
    sys.exit(main())
