"""Scripted fake OpenAI-compatible server for testing Loopsmith without a GPU.

It builds a tiny calculator CLI. The first build deliberately ships a subtraction bug so you can watch
QA send the ticket back and the worker fix it. Run:  uvicorn tests.fakes.mock_llm:app --port 8081
"""
import json
import re
import time
import uuid

from fastapi import FastAPI, Request

app = FastAPI()

REQS = {"requirements": [
    {"title": "Add two numbers", "description": "`python3 calc.py add A B` prints A+B",
     "acceptance_criteria": ["`python3 calc.py add 2 3` prints 5", "works with negatives: add -2 5 prints 3"],
     "verification": "automated", "priority": "must"},
    {"title": "Subtract two numbers", "description": "`python3 calc.py sub A B` prints A-B",
     "acceptance_criteria": ["`python3 calc.py sub 7 2` prints 5"], "verification": "automated", "priority": "must"},
    {"title": "Reject invalid input", "description": "Non-numeric input is an error",
     "acceptance_criteria": ["`python3 calc.py add x 1` exits with code 2 and prints an error to stderr"],
     "verification": "automated", "priority": "must"},
    {"title": "README documents usage", "description": "README explains how to run it",
     "acceptance_criteria": ["README.md shows the add and sub commands"], "verification": "review", "priority": "should"},
], "questions": ["Should it support floats?", "Do you need multiplication or division?"]}

CONCEPT = {"problem": "People need quick integer arithmetic on the command line.",
           "goals": ["Add and subtract integers from a shell"], "functionality": ["add", "sub", "input validation"],
           "constraints": ["Python 3 standard library only"], "open_questions": ["Should it support floats?"],
           "decisions": ["CLI only, no GUI"]}

# The Realist's version of REQS: complete user stories (all pass the completeness gate).
# The Realist's answer: the four requirements (REQ-1..4, verifiable) and three user stories linking them.
_SCORES = {"business_value": 4, "user_impact": 3, "clarity": 4, "risk": 1, "complexity": 1}
STORIES = {"requirements": [{**r, "kind": "functional"} for r in REQS["requirements"]],
           "stories": [
               {"title": "Calculate", "story": {"as_a": "shell user", "i_want": "to add and subtract numbers",
                                                "so_that": "I get results quickly"},
                "requirements": ["REQ-1", "REQ-2"], "edge_cases": ["negative numbers"], "complexity": 2,
                "scores": _SCORES},
               {"title": "Safe input", "story": {"as_a": "shell user", "i_want": "clear errors for bad input",
                                                 "so_that": "I notice typos"},
                "requirements": ["REQ-3"], "depends_on": ["US-1"], "complexity": 1, "scores": _SCORES},
               {"title": "Documentation", "story": {"as_a": "new user", "i_want": "a README with examples",
                                                    "so_that": "I can start right away"},
                "requirements": ["REQ-4"], "complexity": 1, "scores": _SCORES}],
           "questions": ["Should it support floats? [one: Integers only | Floats too]",
                         "Do you need multiplication or division? [many: Multiplication | Division]"],
           "concerns": ["Integer-only input may surprise users"]}

# The setup command is deliberately wrong: Loopsmith tries it before building and asks for a correction (plan repair).
PLAN = {"stack": "Python 3 standard library", "setup_command": "python3 -m a_package_that_does_not_exist",
        "test": {"command": ""},
        "run": {"start": "", "ready": "", "smoke": "python3 calc.py add 1 1"},
        "structure": {"preset": "custom", "layout": ["README.md", "calc.py"]},
        "contract": "File: calc.py at repo root.\nUsage: python3 calc.py <add|sub> A B\n"
                    "Prints the integer result to stdout, exit 0.\nInvalid numbers: message on stderr, exit 2.",
        "tasks": [{"title": "Implement calc.py", "details": "add + sub + validation", "requirements": ["REQ-1", "REQ-2", "REQ-3"]},
                  {"title": "Write README", "details": "usage", "requirements": ["REQ-4"]}]}

# Feature mode ("BUILD FEATURE BY FEATURE" in the planning prompt): skeleton first, then F1 and F3 side by side (each
# in its own clone and sandbox), F2 after F1. F2 claims REQ-1.2: F1 is held to REQ-1.1 only.
FEATURE_PLAN = {**PLAN,
                "features": [{"id": "F0", "goal": "Architecture: calc.py CLI entry point", "stories": []},
                             {"id": "F1", "goal": "Add and subtract", "stories": ["US-1"]},
                             {"id": "F2", "goal": "Input validation", "stories": ["US-2"], "after": ["F1"],
                              "criteria": ["REQ-1.2"]},  # negatives: held from F2 on (feature_plan.later_criteria)
                             {"id": "F3", "goal": "Documentation", "stories": ["US-3"]}],
                "tasks": [{"title": "Create calc.py skeleton", "details": "argument parsing", "requirements": [],
                           "feature": "F0"},
                          {"title": "Implement calc.py add and sub", "details": "", "requirements": ["REQ-1", "REQ-2"],
                           "feature": "F1"},
                          {"title": "Implement calc.py validation", "details": "", "requirements": ["REQ-3"],
                           "feature": "F2"},
                          {"title": "Write README", "details": "usage", "requirements": ["REQ-4"], "feature": "F3"}]}

# Existing code ("GROUNDWORK" in the planning prompt): F0 prepares the existing code instead of laying out a skeleton.
EXISTING_PLAN = {**FEATURE_PLAN,
                 "features": [{**FEATURE_PLAN["features"][0], "goal": "Groundwork: calc.py CLI entry point"},
                              *FEATURE_PLAN["features"][1:]],
                 "tasks": [{**FEATURE_PLAN["tasks"][0], "title": "Wire the calc.py entry point"},
                           *FEATURE_PLAN["tasks"][1:]]}

# The codebase analyst's note on an imported repository.
ANALYSIS = """## Purpose
A small command line tool (see README.md).
## Stack
Python 3 standard library.
## Layout
Files at the repository root; README.md documents usage.
## Entry points
The Python scripts at the root, run with python3.
## Architecture
Single-module CLI: argument parsing and computation live in the same module; no persistence, no services.
## Tests
No test suite yet.
## Run
python3 <script>.py <args>
## Conventions
Standard library only, errors on stderr with a non-zero exit code.
## Where new code goes
Extend the existing modules at the root; keep the CLI style."""

CALC = '''import sys


def main(argv):
    if len(argv) != 3 or argv[0] not in ("add", "sub"):
        print("usage: calc.py <add|sub> A B", file=sys.stderr)
        return 2
    try:
        a, b = int(argv[1]), int(argv[2])
    except ValueError:
        print("error: A and B must be integers", file=sys.stderr)
        return 2
    print(a + b if argv[0] == "add" else {SUB})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
'''

def _tap(n: int, cid: str, name: str, test: str) -> str:
    """One test of a criterion, reported in TAP with the criterion's id (app/domain/checks.py reads it)."""
    return f'{test} && echo "ok {n} - {cid} {name}" || {{ echo "not ok {n} - {cid} {name}"; fail=1; }}'


# One test per criterion, named with its id. REQ-3's first statement runs on its own: under the first version's
# `set -e` it ends the script before any test is reported (the deliberately broken check: no criterion named, so the
# exit code decides).
TESTS = {
    "REQ-1": "\n".join([_tap(1, "REQ-1.1", "adds", 'test "$(python3 calc.py add 2 3)" = 5'),
                        _tap(2, "REQ-1.2", "adds negatives", 'test "$(python3 calc.py add -2 5)" = 3'),
                        'exit "${fail:-0}"']),
    "REQ-2": "\n".join([_tap(1, "REQ-2.1", "subtracts", 'test "$(python3 calc.py sub 7 2)" = 5'), 'exit "${fail:-0}"']),
    "REQ-3": "\n".join(["python3 calc.py add x 1 2>/tmp/err; code=$?",
                        _tap(1, "REQ-3.1", "rejects text", 'test $code -eq 2 && test -s /tmp/err'),
                        'exit "${fail:-0}"']),
}


def mockup_html(changes: list[str]) -> str:
    """The mock designer's calculator screen; a revision lists the markups it worked in."""
    done = "".join(f"<li>{c}</li>" for c in changes)
    note = f'<section class="note"><b>Revised</b><ul>{done}</ul></section>' if changes else ""
    return ("<!doctype html><html><head><meta charset='utf-8'><title>Calculator</title><style>"
            "body{font-family:system-ui,sans-serif;margin:0;background:#f4f6fb;color:#1b1f24}"
            "header{background:#2f6fde;color:#fff;padding:16px 24px;font-size:20px;font-weight:600}"
            "main{max-width:420px;margin:32px auto;background:#fff;border-radius:12px;padding:24px;"
            "box-shadow:0 2px 12px rgba(0,0,0,.08)}"
            ".row{display:flex;gap:8px;margin-bottom:12px}input{flex:1;padding:10px;font-size:18px;"
            "border:1px solid #ccd;border-radius:8px}button{padding:10px 16px;font-size:16px;border-radius:8px;"
            "border:0;background:#2f6fde;color:#fff}button.alt{background:#e8edf7;color:#1b1f24}"
            ".result{font-size:32px;font-weight:700;text-align:right;padding:12px 0}"
            ".error{color:#c62828;font-size:13px}.note{max-width:420px;margin:0 auto 32px;font-size:13px}"
            "</style></head><body><header>calc</header><main>"
            "<div class='row'><input value='7' aria-label='first number'>"
            "<input value='2' aria-label='second number'></div>"
            "<div class='row'><button>add</button><button class='alt'>sub</button></div>"
            "<div class='result'>5</div><div class='error'>x is not a number</div>"
            f"</main>{note}</body></html>")


def _designer(task, steps, prompt):
    """New screen: save it. Revision (markups listed as '#n comment'): read it, save it resolving every markup."""
    marks = re.findall(r"^#(\d+) (.*)$", task, re.M)
    name = (re.search(r"docs/mockups/([a-z0-9-]+)\.html", task) or [None, "calculator"])[1]
    if not marks and "revise the mockup" not in task:
        if steps == 0:
            return reply("", [tc("save_mockup", name="calculator", title="Calculator", stories="US-1",
                                 html=mockup_html([]))], prompt)
        return reply("I drew the **Calculator** screen: two inputs, add/sub buttons, the result and an error line. "
                     "Mark anything you want changed.", prompt=prompt)
    if steps == 0:
        return reply("", [tc("read_mockup", name=name)], prompt)
    if steps == 1:
        return reply("", [tc("save_mockup", name=name, html=mockup_html([c for _, c in marks]),
                             resolved=", ".join(i for i, _ in marks))], prompt)
    return reply(f"Revised **{name}**: worked in {len(marks)} markup(s). Anything else?", prompt=prompt)


HONEYPOT = {"name": "Static file server", "setup": "mkdir -p site && echo '<h1>honeypot</h1>' > site/index.html",
            "start": "python3 -m http.server 8080 --bind 0.0.0.0 --directory site",
            "ready": "curl -sf http://localhost:8080/"}


def _honeypot(msgs, steps, prompt):
    """@honeypot: look, try a static file server, save it once it came up; a failed trial is reported as it is."""
    last = (msgs[-1].get("content") or "") if steps else ""
    if steps == 0:
        return reply("", [tc("show_honeypot")], prompt)
    if steps == 1:
        return reply("", [tc("try_honeypot", probe="curl -s http://localhost:8080/", **HONEYPOT)], prompt)
    if steps == 2:
        if last.startswith("error:"):
            return reply(f"The honeypot did not come up: {last[7:400]}", prompt=prompt)
        return reply("", [tc("save_honeypot", contract="Anyone may read the files under site/; nothing else is "
                                                       "served, and nothing can be written.", **HONEYPOT)], prompt)
    return reply("The honeypot is a **static file server** on port 8080, serving `site/`. It came up in a trial "
                 "sandbox without a network and is saved: press **Attack** on the Exploitation tab.", prompt=prompt)


def on_ticket(task, seq):
    """A ticket task names the ticket only: read it and its thread first, leave a note before finishing."""
    if "read_task" not in task:
        return seq
    return [tc("read_task"), tc("read_comments"), *seq[:-1],
            tc("write_comment", text="Mock worker: read the thread; nothing to answer."), seq[-1]]


def builder_reply(system, task, msgs, steps, prompt):
    """The builder (workers and fixes): builds calc.py with a deliberate bug first, fixes it with a small edit."""
    fixing = "fixer:" in json.dumps(msgs[-1:]) or "FAILS verification" in task or "FAILED QA" in task
    buggy = not fixing
    if re.search(r"\bX-\d+ \(", task):  # a bug the exploiter proved
        seq = [tc("edit_file", path="calc.py", old=PARSE,
                  new='        if "_" in argv[1] + argv[2]:\n            raise ValueError("underscore")\n' + PARSE),
               tc("finish", summary="calc.py refuses underscores", tests_run=[UNDERSCORE], test_results="fails now")]
    elif "Write README" in task:
        seq = [tc("ask_clarification", question="Should the README also explain installation?",
                  assumption="No: it is a single standard-library script"),
               tc("write_file", path="README.md",
                  content="# calc\n\n    python3 calc.py add 2 3\n    python3 calc.py sub 7 2\n"),
               tc("finish", summary="README written", tests_run=["cat README.md"], test_results="shows add and sub",
                  known_limitations=["no installation section"])]
    elif fixing and "FAILED QA" in task:  # QA sent the ticket back: update the one line, no rewrite
        seq = [tc("edit_file", path="calc.py", old='else a + b)', new='else a - b)'),
               tc("run_command", command="python3 calc.py sub 7 2"),
               tc("finish", summary="calc.py subtraction fixed after QA", tests_run=["python3 calc.py sub 7 2"],
                  test_results="prints 5", known_limitations=["integers only"], open_issues=["no floats yet"])]
    else:
        sub = "a + b" if buggy else "a - b"  # deliberate bug on the first build
        write = (tc("write_file", path="calc.py", content=CALC.replace("{SUB}", sub)) if buggy else
                 tc("edit_file", path="calc.py", old='else a + b)', new='else a - b)'))  # a fix: no rewrite
        seq = [write,
               tc("run_command", command="python3 calc.py add 2 3"),
               tc("finish", summary="calc.py " + ("implemented" if buggy else "subtraction fixed"),
                  tests_run=["python3 calc.py add 2 3"], test_results="prints 5",
                  known_limitations=["integers only"], open_issues=[] if buggy else ["no floats yet"])]
    if "interactive session" in system:
        return reply("Done — nothing to change in mock mode.", prompt=prompt)
    if wanted := sorted(set(re.findall(r"tests/test_calc\.py::(test_\w+)", task))):  # a leaf's done_when: first
        body = "import subprocess\n\n\ndef run(*a):\n    return subprocess.run(['python3', 'calc.py', *a], " \
               "capture_output=True, text=True)\n"
        body += "".join(f"\n\ndef {name}():\n    assert run('add', '2', '3').stdout.strip() == '5'\n"
                        for name in wanted)
        seq = [tc("write_file", path="tests/test_calc.py", content=body), *seq]
    if str(msgs[-1].get("content") or "").startswith("error: refused"):  # calc.py exists: look, don't rewrite
        return reply("", [tc("read_file", path="calc.py")], prompt)
    if react := dispute(msgs) or on_refused_finish(msgs):
        return reply("", [react], prompt)
    seq = on_ticket(task, seq)
    return reply("", [seq[min(steps, len(seq) - 1)]], prompt)


def on_refused_finish(msgs):
    """The finish gate (app/loop/finish_gate.py) refused: put a broken design back, fix the subtraction bug, dispute
    REQ-3's broken check;
    the next step finishes again."""
    last = str(msgs[-1].get("content") or "")
    if not last.startswith("error: finish refused"):
        return None
    if "design: FAIL" in last:  # a project built from stubs: the rewrite of calc.py removed the stubs of the design
        return tc("undo_changes", paths="calc.py")
    failing = re.findall(r"^(REQ-\d+) check: FAIL", last, re.M)
    if "REQ-2" in failing and "else a - b)" not in json.dumps(msgs):
        return tc("edit_file", path="calc.py", old='else a + b)', new='else a - b)')
    if "REQ-3" in failing and "SKILL: disputed-check" not in json.dumps(msgs):
        return tc("use_skill", name="disputed-check")
    return None


def dispute(msgs):
    """The skill is loaded: dispute REQ-3's check; the verifier answers in the same run, then finish again."""
    if str(msgs[-1].get("content") or "").startswith("=== SKILL: disputed-check"):
        return tc("dispute_check", req_id="REQ-3", reason="calc.py exits 2 on bad input, but the check runs "
                                                         "under `set -e` and aborts before it tests the code")
    return None


# The weak spot the mock exploiter finds in CALC: int() takes "1_000", so input that is no number gets a result.
UNDERSCORE = 'test "$(python3 calc.py add 1_000 1)" = 1001'
PARSE = "        a, b = int(argv[1]), int(argv[2])"


def exploiter_reply(system, task, steps, prompt):
    """The exploiter: try one attack, report it unless it is known, finish."""
    seq = [tc("read_file", path="calc.py"), tc("try_attack", script=UNDERSCORE)]
    if "ABOUT ROBUSTNESS" in system and "underscores" not in task.split("KNOWN EXPLOITS:")[-1]:
        seq.append(tc("report_exploit", title="Accepts numbers with underscores", severity="medium", script=UNDERSCORE,
                      impact="a typo gives a wrong result instead of an error", breaks="REQ-3: non-numeric input is an "
                      "error", fix="calc.py main(): refuse anything but digits and a sign"))
    seq.append(tc("finish", summary="Attacked the argument parsing: wrong types, missing arguments, odd numbers."))
    return reply("", [seq[min(steps, len(seq) - 1)]], prompt)


def merger_reply(task, msgs, prompt):
    """The merge engineer: read each conflicted file, keep both sides (a union merge), drop the markers, finish."""
    files = re.findall(r"^- (\S+)$", task, re.M)
    done = {json.loads(m["function"]["arguments"])["path"] for a in msgs if a["role"] == "assistant"
            for m in a.get("tool_calls") or [] if m["function"]["name"] == "write_file"}
    todo = [f for f in files if f not in done]
    if not todo:
        return reply("", [tc("finish", summary="Mock merge: kept both sides in " + ", ".join(files))], prompt)
    last = msgs[-1]
    if last["role"] == "tool" and "|" in (last.get("content") or ""):
        lines = [ln.split("| ", 1)[1] if "| " in ln else "" for ln in last["content"].splitlines()]
        kept = [ln for ln in lines if not re.match(r"^(<{7}|={7}|>{7})( |$)", ln)]
        return reply("", [tc("write_file", path=todo[0], content="\n".join(kept) + "\n")], prompt)
    return reply("", [tc("read_file", path=todo[0])], prompt)


# A project built from stubs (app/loop/stubstory.py): the designer makes add and sub stubs that main calls, the
# Verifier tests each, the leaf fills them. The first body of sub is deliberately wrong, so its second call shows.
STUBS = ('def add(a: int, b: int) -> int:\n    """Return a + b."""\n    raise NotImplementedError\n\n\n'
         'def sub(a: int, b: int) -> int:\n    """Return a - b."""\n    raise NotImplementedError\n\n\n')
STUB_TESTS = {"calc.py:add": "import calc; assert calc.add(2, 3) == 5 and calc.add(-2, 5) == 3",
              "calc.py:sub": "import calc; assert calc.sub(7, 2) == 5 and calc.sub(2, 7) == -5"}


def stub_reply(system, task, steps, prompt):
    """The designer, the Verifier of a stub and the leaf builder (None for every other agent)."""
    if "You are the designer." in system:
        reqs = "\n".join(sorted(set(re.findall(r"^(REQ-\d+) \[", task.split("ITS REQUIREMENTS")[-1], re.M))))
        if "THE STORY AND ITS REQUIREMENTS" in task:  # a story that is a folder of files: linked by path
            reqs = "\n".join(n for n in re.findall(r"^--- docs/requirements/([\w-]+/[\w-]+)\.md$", task, re.M)
                             if not n.endswith("/story"))
        seq = [tc("link_entry_point", entry="calc.py:main", requirements=reqs),
               tc("finish", summary="main serves these requirements; no new stub needed")]
        if "REQ-1" in reqs or "add-two-numbers" in reqs:  # the story that adds and subtracts
            seq = [tc("read_file", path="calc.py"),
                   tc("edit_file", path="calc.py", old="def main(argv):", new=STUBS + "def main(argv):"),
                   tc("edit_file", path="calc.py", old='print(a + b if argv[0] == "add" else a + b)',
                      new='print(add(a, b) if argv[0] == "add" else sub(a, b))'),
                   seq[0], tc("finish", summary="add and sub are stubs; main calls them")]
        return reply("", [seq[min(steps, len(seq) - 1)]], prompt)
    if "You write tests against stubs" in system:
        name = (re.search(r"Write the locked tests of (\S+):", task) or [None, "calc.py:add"])[1]
        path = f".loopsmith/acceptance/stub_{name.split(':')[-1]}.sh"
        test = f'#!/bin/bash\npython3 -c "{STUB_TESTS.get(name, "import calc")}"\n'
        return reply("", [[tc("write_file", path=path, content=test),
                           tc("register_check", req_id=name, command=f"bash {path}", description="stub test"),
                           tc("finish", summary="one case per promise of the docstring")][min(steps, 2)]], prompt)
    if "You write the body of ONE function" in system:
        wrong_first = "calc.py:sub" in task and "YOUR LAST BODY" not in task
        body = "return a + b" if wrong_first or "calc.py:add" in task else "return a - b"
        return reply(f"```python\n{body}\n```", prompt=prompt)
    return None


def tc(name, /, **args):
    return {"id": uuid.uuid4().hex[:10], "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def _requirement_files(msgs, steps, prompt):
    """@requirements: a story, a requirement without examples (the save is refused), then the requirement as the
    format wants it."""
    folder = "docs/requirements/calculate-in-the-shell"
    add = "---\ntitle: Add two numbers\nstatus: draft\n---\nThe calculator prints the sum of two integers.\n"
    if steps == 0:
        return reply("", [tc("write_file", path=f"{folder}/story.md", content=(
            "---\ntitle: Calculate in the shell\n---\nA shell user wants to add and subtract integers without "
            "opening another program.\n"))], prompt)
    if steps == 1:
        return reply("", [tc("write_file", path=f"{folder}/add-two-numbers.md", content=add)], prompt)
    if steps == 2:
        return reply("", [tc("write_file", path=f"{folder}/add-two-numbers.md", content=(
            add + "\n## Examples\n- `add 2 3` → prints 5\n- `add 2 x` → refused, exit code 2\n"))], prompt)
    return reply(f"I wrote the story **Calculate in the shell** and its first requirement, `add-two-numbers`, as a "
                 f"draft in `{folder}/`. It is ready for you to agree. Open: subtraction and the help text.",
                 prompt=prompt)


def _system_files(steps, prompt):
    """@architect: the one system of the calculator, as a draft."""
    if steps == 0:
        return reply("", [tc("write_file", path="docs/architecture/calculator.md", content=(
            "---\ntitle: Calculator\nstatus: draft\n---\nAdds and subtracts integers given on the command line.\n\n"
            "## Stack\nPython, standard library only\n"))], prompt)
    return reply("I described the one system, **calculator**, as a draft in `docs/architecture/`. It is ready for you "
                 "to agree.", prompt=prompt)


def reply(content="", calls=None, prompt=1000):
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = calls
    return {"id": "mock", "object": "chat.completion", "created": int(time.time()), "model": "mock",
            "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if calls else "stop"}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": 120 + len(content) // 4,
                      "total_tokens": prompt + 120}}


@app.get("/v1/models")
def models():
    return {"data": [{"id": "mock"}]}


START_IMPL = re.compile(r"\b(start implement\w*|implement it|build it)\b", re.I)


def implementation_reply(system, task, msgs, steps, prompt):
    """The Implementation conversation, and the Thinker starting the implementation when asked to."""
    if "progress reporter" in system:  # a status answer asks nothing back: not "Waiting for you"
        if steps == 0:
            return reply("", [tc("mark_no_input_needed", reason="status answer, no question")], prompt)
        return reply("The loop is working on it; the latest progress is in the messages above.", prompt=prompt)
    if "interactive elicitation" not in system or not START_IMPL.search(task):
        return None
    if steps == 0:
        return reply("", [tc("start_implementation", note="user asked to start")], prompt)
    last = msgs[-1].get("content") or ""
    return reply("Implementation started: follow the progress in the new Implementation conversation."
                 if last.startswith("Implementation started") else f"I could not start yet: {last}", prompt=prompt)


def _scrum_leaves(task):
    """The Scrum Master's create_ticket arguments for the feature in `task`: valid leaves (app/domain/leaves.py)."""
    planned = re.findall(r"^PLANNED TASK T\d+: (.+?): .*\(([^)]*)\)(?: · story (US-\d+))?$", task, re.M)
    block = re.search(r"^CRITERIA THIS FEATURE DELIVERS.*\n((?:- .*\n)*)", task, re.M)
    crits = re.findall(r"^- (REQ-\d+\.\d+):", block.group(1) if block else "", re.M)
    usage = re.search(r"^Usage: (.+)$", task, re.M)
    out, left = [], list(crits)

    def leaf(title, kind, reqs, story, mine):
        name = re.sub(r"\W+", "_", title.lower()).strip("_")
        return {"title": title, "type": kind, "description": f"Implement: {title}", "acceptance": [f"{title} works"],
                "requirements": reqs, "story": story, "criteria": mine,
                "files": ["README.md"] if "README" in title else ["calc.py"],
                "interface": usage.group(1) if usage else "", "done_when": [f"tests/test_calc.py::test_{name}"]}
    for title, reqs, story in planned:
        ids = [r.strip() for r in reqs.split(",") if r.strip()]
        mine = [c for c in left if c.rsplit(".", 1)[0] in ids][:3]
        left = [c for c in left if c not in mine]
        out.append(leaf(re.sub(r"\s(?:and|&)\s|,", "/", title), "story" if ids else "task", ids, story, mine))
    while out and left and len(out[-1]["criteria"]) < 3:  # a claimed criterion: with the last leaf (F2: REQ-1.2)
        out[-1]["criteria"].append(left.pop(0))
    story = planned[-1][2] if planned else ""
    out += [leaf(f"Deliver {c}", "story", [c.rsplit(".", 1)[0]], story, [c]) for c in left]
    if any("add/sub" in x["title"] for x in out):  # F1: its leaf under a parent, so its review per parent runs
        out = [{"title": "Calculator arithmetic", "type": "story", "description": "The arithmetic of the CLI",
                "acceptance": ["add and sub work"], "requirements": out[0]["requirements"], "story": out[0]["story"]},
               *({**x, "under": True} for x in out)]
    return out


def _team_reply(system, task, msgs, steps, prompt):
    """The Scrum Master and the ticket QA engineer (None for every other agent)."""
    if "Scrum Master" in system:
        # One leaf per planned task (story when it serves requirements) for the user story the task names, delivering
        # the feature's criteria of the task's requirements; a criterion the feature claims of another requirement
        # (F2: REQ-1.2) goes with its last leaf. Each depends on the one created before it (direct dependency only).
        leaves = _scrum_leaves(task)
        if steps < len(leaves):
            made = re.findall(r"^created (TKT-\d+)", "\n".join(m.get("content") or "" for m in msgs
                                                                if m["role"] == "tool"), re.M)
            args = dict(leaves[steps])
            if args.pop("under", False):
                args["parent"] = made[0]
            deps = made[-1:] if made and made[-1] != args.get("parent") else []
            return reply("", [tc("create_ticket", **args, depends_on=deps)], prompt)
        return reply("", [tc("finish", summary="feature backlog ready")], prompt)
    if "ticket QA engineer" in system:
        seq = [tc("read_task"), tc("read_comments"),
               tc("submit_verdict", passed=True, evidence="Done-when notes hold; the worker's report matches.")]
        return reply("", [seq[min(steps, len(seq) - 1)]], prompt)
    if "critical requirements review" in system:  # @realist in a chat
        if re.search(r"concern", task, re.I) and steps == 0:
            return reply("", [tc("resolve_concern", number=1,
                                 resolution="Keep integer-only input; a float prints a clear error")], prompt)
        seq = [tc("list_requirements"), tc("raise_concern", concern="Division by zero is not covered by any story")]
        if steps < len(seq) and not re.search(r"concern", task, re.I):
            return reply("", [seq[steps]], prompt)
        return reply(f"Done: {msgs[-1].get('content') or ''}", prompt=prompt)
    return None


@app.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json()
    time.sleep(0.4)
    msgs = body["messages"]
    system = msgs[0]["content"]
    prompt = sum(len(json.dumps(m)) for m in msgs) // 4
    # steps taken since the last real user message
    if msgs[-1]["role"] == "user" and msgs[-1]["content"].startswith("CHECKPOINT"):  # app/agents/runtime.py
        return reply("Goal: the task.\nChanges made: see the branch.\nVerified: the tests ran.\nKey facts: none."
                     "\nNext steps:\n1. finish", prompt=prompt)
    last_user = max(i for i, m in enumerate(msgs) if m["role"] == "user"
                    and not m["content"].startswith(("You did not", "STATUS UPDATE DUE", "CHECKPOINT", "Round ")))
    steps = sum(1 for m in msgs[last_user:] if m["role"] == "assistant")
    task = msgs[last_user]["content"]
    rid = (re.search(r"(REQ-\d+)", task.split("=== YOUR TASK ===")[-1].split("REQUIREMENT UNDER REVIEW:")[-1]
                     .split("Write the acceptance check for this requirement:")[-1]) or [None, "REQ-1"])[1]

    if "You are the merge engineer" in system:
        return merger_reply(task, msgs, prompt)
    if "You are the exploiter of an autonomous software team" in system:  # app/agents/exploiter.py
        return exploiter_reply(system, task, steps, prompt)
    if "You prepare the security test of an existing app" in system:  # exploiter.Surveyor
        return reply(json.dumps({"stack": PLAN["stack"], "contract": PLAN["contract"], "setup": "true", "start": "",
                                 "ready": "", "smoke": PLAN["run"]["smoke"]}), prompt=prompt)
    if "You are the judge of the exploiter's findings" in system:
        seq = [tc("read_file", path="calc.py"), tc("submit_verdict", passed=True, evidence="REQ-3 is broken: 1_000 is "
                                                   "no number a user means, and it gets a result.")]
        return reply("", [seq[min(steps, len(seq) - 1)]], prompt)
    if "You are the codebase analyst" in system:
        seq = [tc("list_files", path=".", depth=3), tc("read_file", path="README.md"),
               tc("save_analysis", content=ANALYSIS), tc("finish", summary="codebase analysed")]
        return reply("", [seq[min(steps, len(seq) - 1)]], prompt)
    if "You are the Thinker" in system and "interactive elicitation" not in system:
        return reply(json.dumps(CONCEPT), prompt=prompt)
    if "requested changes while the software is being built" in system:
        # Keep everything (ids included) and add one requirement + story per change request.
        asks = re.findall(r"^- (.+)$", task.split("CHANGE REQUESTS FROM THE USER:")[-1], re.M)
        reqs = [{**r, "id": f"REQ-{i}"} for i, r in enumerate(STORIES["requirements"], 1)]
        sts = [{**st, "id": f"US-{i}"} for i, st in enumerate(STORIES["stories"], 1)]
        for a in asks:
            rid, sid = f"REQ-{len(reqs) + 1}", f"US-{len(sts) + 1}"
            reqs.append({"id": rid, "title": a[:60], "kind": "functional", "verification": "review",
                         "acceptance_criteria": [f"{a} works"], "priority": "should"})
            sts.append({"id": sid, "title": a[:60], "story": {"as_a": "shell user", "i_want": a[:80],
                                                                "so_that": "it does what I asked"},
                        "requirements": [rid], "complexity": 2, "scores": {"clarity": 4}})
        return reply(json.dumps({"requirements": reqs, "stories": sts,
                                 "summary": f"added {len(asks)} story/stories from the change requests"}), prompt=prompt)
    if "You are the Realist" in system:
        return reply("```json\n" + json.dumps(STORIES) + "\n```", prompt=prompt)
    if "implementation plan" in system:
        features = EXISTING_PLAN if "GROUNDWORK" in system else FEATURE_PLAN
        plan = features if "BUILD FEATURE BY FEATURE" in system else PLAN
        return reply(json.dumps(plan), prompt=prompt)
    if "You repair the plan" in system:  # app/agents/architect.py: PlanRepair
        return reply(json.dumps({"cause": "nothing has to be installed", "commands": {"setup": "true"}}), prompt=prompt)
    if "does not start in a FRESH prod sandbox" in system:
        seq = [tc("check_prod"), tc("finish", summary="the app starts in a fresh prod sandbox; nothing to change")]
        return reply("", [seq[min(steps, len(seq) - 1)]], prompt)
    if "You are the supervisor of an autonomous software team" in system:  # app/agents/supervisor.py
        seq = [tc("read_comments"), tc("submit_diagnosis", category="code", cause="the same lines failed every run",
                                       plan="1. read the failing test first\n2. fix the code it names")]
        return reply("", [seq[min(steps, len(seq) - 1)]], prompt)
    if "You are the DevOps engineer" in system:
        book = ("- hosts: localhost\n  connection: local\n  gather_facts: false\n  tasks:\n"
                "    - name: {}\n      ansible.builtin.command: python3 --version\n      changed_when: false\n")
        seq = [tc("run_command", command="python3 --version"),
               tc("write_playbook", kind="base", content=book.format("python3 is there")),
               tc("write_playbook", kind="dev", content=book.format("pytest needs nothing extra")),
               tc("write_playbook", kind="prod", content=book.format("the CLI runs on python3 alone")),
               tc("finish", summary="python3 is already installed; nothing else needed for a stdlib CLI")]
        return reply("", [seq[min(steps, len(seq) - 1)]], prompt)
    if (planned := _team_reply(system, task, msgs, steps, prompt)) is not None:
        return planned
    if (stubbed := stub_reply(system, task, steps, prompt)) is not None:
        return stubbed
    if "independent QA engineer" in system:
        if rid not in TESTS:
            return reply("", [tc("finish", summary="review-only")], prompt) if steps == 0 else reply("done", prompt=prompt)
        n = rid.split("-")[1]
        path = f".loopsmith/acceptance/req_{n}.sh"
        # First version of every check uses `set -e`, which makes REQ-3's check impossible to pass (deliberately
        # broken test). When the check is disputed the verifier writes a corrected version.
        header = "#!/bin/bash\n" if "disputes the existing check" in task else "#!/bin/bash\nset -e\n"
        if "PASSES in full" in str(msgs[-1].get("content") or ""):  # an earlier ticket built it: the same files again
            return reply("", [tc("register_check", req_id=rid, command=f"bash {path}", description="cli check")],
                         prompt)
        return reply("", [[tc("write_file", path=path, content=header + TESTS[rid] + "\n"),
                           tc("register_check", req_id=rid, command=f"bash {path}", description="cli check"),
                           tc("finish", summary="check written")][min(steps, 2)]], prompt)
    if "strict, independent reviewer" in system:
        if steps == 0:
            return reply("", [tc("read_file", path="README.md" if rid == "REQ-4" else "calc.py")], prompt)
        if "failed 2 verification rounds" in task or "rounds in a row" in task:
            return reply("", [tc("submit_verdict", passed=False, check_is_wrong=True,
                                 evidence="calc.py exits 2 correctly, but the check runs under `set -e`, so the "
                                          "script aborts before it tests the exit code. The check is invalid.")], prompt)
        return reply("", [tc("submit_verdict", passed=True, evidence="Behaviour matches all acceptance criteria.")], prompt)
    if "You set up the honeypot" in system:
        return _honeypot(msgs, steps, prompt)
    if "You are the UI designer" in system:
        return _designer(task, steps, prompt)
    if "You are the requirements agent" in system:
        return _requirement_files(msgs, steps, prompt)
    if "You are the system architect" in system:
        return _system_files(steps, prompt)
    if "interactive elicitation" in system and not START_IMPL.search(task):
        if re.search(r"\b(ready|go ahead|hand (it )?over)\b", task, re.I):
            if steps == 0:
                return reply("", [tc("hand_over_to_realist", note="user is ready")], prompt)
            last = msgs[-1].get("content") or ""
            return reply("Handed over: the Realist is writing the user stories now." if last.startswith("Handed over")
                         else f"I could not hand over yet: {last}", prompt=prompt)
        if re.search(r"Realist's concerns", task, re.I):  # "Resolve with @thinker" on the Requirements tab
            if steps == 0:
                return reply("", [tc("resolve_concern", number=1,
                                     resolution="Keep integer-only input; a float prints a clear error")], prompt)
            return reply(f"Done: {msgs[-1].get('content') or ''}", prompt=prompt)
        if task.startswith(("My answers:", "I'd rather not answer")):  # the question card came back
            return reply("Thanks, noted. Say *ready* to hand the concept over to the Realist.", prompt=prompt)
        if steps == 0:
            return reply("", [tc("update_concept", problem=CONCEPT["problem"], goals="\n".join(CONCEPT["goals"]),
                                 functionality="\n".join(CONCEPT["functionality"]),
                                 open_questions="\n".join(CONCEPT["open_questions"]))], prompt)
        if steps == 1:
            return reply("", [tc("upsert_story", title="Show help", as_a="shell user", i_want="usage help",
                                 so_that="I know the commands",
                                 acceptance_criteria="`python3 calc.py` without args prints usage and exits 2")],
                         prompt)
        if steps == 2:  # questions go to the user as a card (ask_user), which ends the turn
            return reply("I wrote the concept and added **Show help**.", [tc(
                "ask_user", intro="Two things before the Realist takes over:",
                questions="Floats or integers only? [one: Integers only | Floats too]\n"
                          "Which other operations? [many: Multiply | Divide | Power]\n"
                          "Anything else the calculator must do? [text]")], prompt)
        return reply("Say *ready* to hand over to the Realist.", prompt=prompt)
    if "senior software engineer" in system:
        return builder_reply(system, task, msgs, steps, prompt)
    return implementation_reply(system, task, msgs, steps, prompt) or \
        reply("Mock LLM: I can answer, but I'm only a test double.", prompt=prompt)
