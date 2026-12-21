"""Benchmarks of a model as a coding worker, separate from Loopsmith: no import of `app`, standard library only.

One trial: a model gets one small task in a fresh copy of a case's files and works on it with tools (read, write,
edit, run the tests, finish) until it calls finish or its steps run out. The trial is ACCEPTED when the case's hidden
check passes afterwards. Every trial is one JSON line; `summary` rolls trials up per model and variant, with
accepted tasks per minute as the headline.

The variants are the suspects for a low acceptance rate, changed one at a time:
  --brief  short | loopsmith      a brief of a few lines, or the system prompt and task frame a Loopsmith leaf gets
  --tools  min | loopsmith        only the tools the task needs, or the 18 tools a Loopsmith leaf gets
  --edit   old_new | lines | whole  how a file is changed with --tools min: exact old text, line numbers, whole file
  --think  off | on               the model's reasoning before each step (Qwen3: enable_thinking)
  --gate   on | off               finish is refused while the visible tests fail, as Loopsmith's finish gate does

Usage (inside a container that reaches the model server):
  python bench.py run --base-url http://host.docker.internal:8080/v1 --model qwen3-8b --trials 3 > trials.jsonl
  python bench.py summary trials.jsonl
  python bench.py selftest            # no model: every case fails as it is and passes with its solution
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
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
SHORT = ("You are a software engineer working in a small Python repository. Do exactly the task you are given, with "
         "the tools you have: read the files you need, change them, run the tests, and call finish when the tests "
         "pass. Change only what the task needs. Never change a test that exists unless the task says so.")

Tool = dict[str, Any]
Said = tuple[str, str]  # a tool's answer, and the kind of error it is ('' when it worked)


def _tool(name: str, description: str, **params: str) -> Tool:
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
# Tools of a Loopsmith leaf that a small task in a library never needs: a call to one is counted as off the task.
OFF_TASK = {
    "run_app": "error: this project is a library, it has no app to run. run_tests is how you check it.",
    "allow_rewrite": "noted",
    "ask_clarification": "noted: go on with your assumption",
    "read_comments": "(no comments)",
    "write_comment": "noted",
    "use_skill": "Loaded. Read the failing test and the code it calls, change one thing, run the test again.",
}


# ---------------------------------------------------------------- the workspace of one trial

def numbered(text: str, first: int = 1) -> str:
    return "\n".join(f"{i:>4}| {line}" for i, line in enumerate(text.split("\n"), first))


def run_pytest(root: Path, target: str) -> tuple[int, str]:
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *target.split()],
                           cwd=root, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return 124, "the tests did not end within 120 seconds"
    return r.returncode, r.stdout + r.stderr


class Workspace:
    """A copy of a case's files, and the tools that work on it. Every tool returns its answer and an error kind."""

    def __init__(self, case: Path, root: Path):
        self.case, self.root = case, root
        self.task = (case / "task.md").read_text() if (case / "task.md").is_file() else ""
        shutil.copytree(case / "files", root, dirs_exist_ok=True)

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
    body = {"model": model, "messages": messages, "tools": tools, "temperature": temperature, "max_tokens": 4096,
            "chat_template_kwargs": {"enable_thinking": think}}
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
    frame = (PROMPTS / "loopsmith-task.md").read_text()
    return ((PROMPTS / "loopsmith-system.md").read_text(),
            frame.replace("{{TASK}}", ws.task.strip()).replace("{{FILES}}", "\n".join(ws.files())))


def trial(case: Path, ask: Callable[[list, list], dict], edit: str = "old_new", brief: str = "short",
          tools_kind: str = "min", gate: bool = True, max_steps: int = 40) -> dict:
    """One model on one case. ask(messages, tools) -> the model server's answer (so a test can script a model)."""
    tools = tools_for(tools_kind, edit)
    known = {t["function"]["name"] for t in tools}
    errors: Counter[str] = Counter()
    used: Counter[str] = Counter()
    rec: dict[str, Any] = {"case": case.name, "edit": edit if tools_kind == "min" else "loopsmith", "brief": brief,
                           "tools": tools_kind, "gate": gate, "steps": 0, "calls": 0, "tool_calls": 0, "prompt": 0,
                           "first_prompt": 0, "completion": 0, "refused": 0, "finished": False, "end": "steps"}
    llm = 0.0
    started = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        ws = Workspace(case, Path(tmp) / "repo")
        system, user = prompts_for(brief, ws)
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
                if kind:
                    errors[kind] += 1
                if name == "finish" and not kind:
                    rec["finished"], rec["end"] = True, "finish"
                elif kind == "refused":
                    rec["refused"] += 1
                    if rec["refused"] >= MAX_REFUSALS:
                        rec["end"] = f"finish refused {MAX_REFUSALS} times"
                messages.append({"role": "tool", "tool_call_id": c.get("id") or "", "content": text[:MAX_OUTPUT]})
        rec["accepted"], rec["check"] = ws.accepted()
    rec.update(seconds=round(time.time() - started, 1), llm_seconds=round(llm, 1), errors=dict(errors),
               used=dict(used), off_task=sum(n for name, n in used.items() if name in OFF_TASK))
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
    for n in range(a.trials):
        for case in cases(a.cases):
            rec = trial(case, ask, a.edit, a.brief, a.tools, a.gate == "on", a.max_steps)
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
                    "by_case": by_case})
    return out


def cmd_summary(a: argparse.Namespace) -> int:
    rows = [json.loads(line) for f in a.files for line in Path(f).read_text().splitlines() if line.startswith("{")]
    head = (*KEYS, "trials", "acceptance", "accepted_per_minute", "minutes_per_accepted", "steps_median",
            "errors_per_100_calls", "off_task_per_100_calls", "first_prompt_tokens", "tokens_per_second")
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
        ok = not before and after and visible == 0
        bad += not ok
        print(f"{case.name}: {'ok' if ok else 'BROKEN'} (as it is: {'accepted' if before else 'not accepted'}; with "
              f"its solution: visible tests exit {visible}, {'accepted' if after else 'not accepted'})"
              + ("" if ok else f"\n{shown[-400:]}\n{said}"))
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
