"""A whole build, from two agreed stories to the last check: every part of the loop with its real git, clones, gates and
commands. Only what models answer is written down here; whether a model answers so is not tested."""
import json
import re
import sys

import pytest

from app.agents import base
from app.core import llm, store
from app.loop import actions, pipeline, workqueue
from app.project import feature_plan, numbers

from ..gitrepo import git

PY = sys.executable
PLAN = {"stack": "Python 3", "setup_command": "", "contract": "calc.py: main(argv) prints the result, returns 0",
        "test": {"command": f"{PY} -m pytest -q -p no:cacheprovider tests"},
        "run": {"start": "", "ready": "", "smoke": f"{PY} calc.py add 2 3"},
        "structure": {"preset": "custom", "layout": ["calc.py", "tests/"]}}
START = '''import sys


def main(argv: list[str]) -> int:
    """Run the command."""
    raise NotImplementedError("not implemented yet (F1)")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
'''
MAIN = '''{serves}
# @calls {calls}
def main(argv: list[str]) -> int:
    """Print the result of `{commands}` with two integers. Returns 0."""
    raise NotImplementedError
'''
STUB = '''def {name}(a: int, b: int) -> int:
    """Return a {op} b."""
    raise NotImplementedError


'''
OPS = {"add": "+", "sub": "-"}
REQ = ("---\ntitle: {title}\nstatus: agreed\n---\nThe calculator prints the {what} of two integers.\n\n"
       "## Examples\n- `{name} 7 2` → prints {result}\n")
STORIES = {"add-in-the-shell": ("Add in the shell", "Print a sum", "add", "sum", 9),
           "subtract-in-the-shell": ("Subtract in the shell", "Print a difference", "sub", "difference", 5)}


def design(path, name: str) -> None:
    """What the designer writes for the story of `name`: its stub, and the entry point that serves both stories."""
    text = path.read_text()
    done = [n for n in OPS if f"def {n}(" in text and n != name] + [name]
    serves = "\n".join(f"# @serves {folder}/{title.lower().replace(' ', '-')}" for folder, (_, title, n, _, _)
                       in STORIES.items() if n in done)
    head, tail = text.index("def main"), text.index("if __name__")
    head = min(head, text.find("# @serves")) if "# @serves" in text else head
    main = MAIN.format(serves=serves, calls=", ".join(done), commands=" | ".join(done))
    path.write_text(text[:head] + STUB.format(name=name, op=OPS[name]) + main + "\n\n" + text[tail:])


def body(role: str, asked: str, tries: list[str]) -> str:
    """What the small model answers for a stub. The first body of `sub` is wrong."""
    name = role.split(":")[-1]
    if name == "main":
        calls = re.findall(r"# @calls (.*)", asked)[-1].split(", ")
        return ("a, b = int(argv[1]), int(argv[2])\n"
                + "".join(f"if argv[0] == '{c}':\n    print({c}(a, b))\n" for c in calls) + "return 0")
    return "return a + b" if name == "add" or tries.count(role) == 1 else "return a - b"


right = body


@pytest.fixture
def team(monkeypatch):
    """Every role answers. Returns the roles in the order they ran."""
    ran: list[str] = []

    def chat(messages, tools=None, model=None, meter=None, **kw):
        role = meter["role"]
        ran.append(role)
        if role == "planning":
            return {"content": json.dumps(PLAN)}
        return {"content": f"```python\n{body(role, messages[-1]['content'], ran)}\n```"}

    def agent(pid, role, system, task, tb, **kw):
        ran.append(role)
        kind, _, ref = role.partition(":")
        end = {"summary": "done"}
        if kind == "builder" and ref != "TKT-1":  # what no step of the ladder could do, a worker cannot either
            return {"ok": False, "tool": None, "result": "stopped at the step limit"}
        if kind == "builder":
            (tb.root / "tests").mkdir(exist_ok=True)
            (tb.root / "calc.py").write_text(START)
            (tb.root / "tests/test_calc.py").write_text("import calc\n\n\ndef test_it():\n    assert calc.main\n")
        elif kind == "designer" and "disputes its signature" in system + task:
            pass  # the signature stays
        elif kind == "designer":
            design(tb.root / "calc.py", "sub" if "Subtract in the shell" in task else "add")
        elif kind == "merger":  # what the other story delivered, with its body, and this one's design
            file = tb.root / "calc.py"
            file.write_text(START)
            design(file, "sub")
            file.write_text(file.read_text().replace("raise NotImplementedError\n", "return a - b\n", 1))
            design(file, "add")
        elif kind == "verifier":
            file = tb.root / ".loopsmith/acceptance" / f"test_{re.sub(r'[^a-z0-9]+', '_', ref.lower())}.py"
            name = ref.split(":")[-1]
            if name in OPS:
                test = f"def test_{name}():\n    assert calc.{name}(7, 2) == {eval(f'7 {OPS[name]} 2')}\n"
            else:
                says = re.search(r"Print the result of `(\w+)", system + task) if name == "main" else None
                op = says[1] if says else "sub" if ref == "REQ-2" else "add"
                result = 5 if op == "sub" else 9
                called = "main" if name == "main" else f"{name.replace('-', '_')}_1_prints"
                test = (f"def test_{called}(capsys):\n    assert calc.main(['{op}', '7', '2']) == 0\n"
                        f"    assert capsys.readouterr().out.strip() == '{result}'\n")
            file.write_text(f"import calc\n\n\n{test}")
            command = f"{PY} -m pytest -q -rA -p no:cacheprovider {file.relative_to(tb.root)}"
            said = tb.execute("register_check", {"req_id": ref, "command": command})[0]
            assert said.startswith("check registered"), said
        elif kind in ("reviewer", "qa"):
            tb.execute("submit_verdict", {"passed": True, "evidence": "seen", "fix_instructions": ""})
            return {"ok": True, "tool": "submit_verdict", "result": json.dumps({"passed": True, "evidence": "seen"})}
        said, over = tb.execute("finish", end)
        assert over, said
        return {"ok": True, "tool": "finish", "result": said, "report": end}

    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(base, "run_agent", agent)
    return ran


@pytest.fixture
def project(monkeypatch, tmp_path):
    """Two agreed stories, and nothing else."""
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    pid = store.create_project("calc", "a calculator")["id"]
    ws = store.main_workspace(pid)
    for folder, (title, req, name, what, result) in STORIES.items():
        story = ws / "docs/requirements" / folder
        story.mkdir(parents=True)
        (story / "story.md").write_text(f"---\ntitle: {title}\n---\nA user wants {what}s.\n")
        (story / f"{req.lower().replace(' ', '-')}.md").write_text(
            REQ.format(title=req, what=what, name=name, result=result))
    store.git_commit(pid, "requirements")
    return pid


def test_two_agreed_stories_become_a_tested_and_delivered_calculator(project, team):
    pipeline.start_build(project)
    assert workqueue.wait_idle(120, pid=project)
    p = store.load(project)
    said = [e["text"] for e in store.read_events(project, 0)[0]]
    assert p["status"] == "done", "\n".join(said[-12:]) + str(team)
    assert [(f["id"], f["status"]) for f in p["plan"]["features"]] == [("F0", "done"), ("F1", "done"), ("F2", "done")]
    ws = store.main_workspace(project)
    assert git(ws, "symbolic-ref", "--short", "HEAD") == "development" and not git(ws, "status", "--porcelain")
    for f in ws.glob("docs/requirements/*/print-*.md"):
        assert "status: done" in f.read_text()
    text = (ws / "calc.py").read_text()
    assert "return a - b" in text and "return a + b" in text and "NotImplementedError" not in text
    # the order: the skeleton, then a story at a time, each designed and tested before a body is written
    kinds = [r.split(":")[0] for r in team]
    assert kinds[:2] == ["planning", "builder"] and (kinds.count("designer"), kinds.count("builder")) == (2, 1)
    n = numbers.of(p, [])["project"]
    assert (n["stubs"], n["filled"], n["at_step"][2]) == (3, 3, 1)  # `sub` took a second try
    assert feature_plan.delivered(p["plan"]) == {"REQ-1", "REQ-2"} and not (store.feature_dir(project, "F1")).exists()
    assert any("New: Print a difference" in s for s in said)


def test_what_the_user_agrees_after_the_build_is_built_by_the_next_one(project, team):
    ws = store.main_workspace(project)
    later = ws / "docs/requirements/subtract-in-the-shell/print-a-difference.md"
    later.write_text(later.read_text().replace("status: agreed", "status: draft"))
    pipeline.start_build(project)
    assert workqueue.wait_idle(120, pid=project)
    p = store.load(project)
    assert p["status"] == "done" and [f["id"] for f in p["plan"]["features"]] == ["F0", "F1"], p["phase_detail"]
    later.write_text(later.read_text().replace("status: draft", "status: agreed"))
    pipeline.start_build(project)
    assert workqueue.wait_idle(120, pid=project)
    p = store.load(project)
    assert p["status"] == "done" and [f["status"] for f in p["plan"]["features"]] == ["done"] * 3, p["phase_detail"]
    assert team.count("planning") == 1 and "return a - b" in (ws / "calc.py").read_text()


def test_a_skipped_story_is_built_after_the_one_behind_it(project, team, monkeypatch):
    """The first story is given up half built, the second one is delivered without it, then the first one goes on in
    the clone and with the design it had."""
    monkeypatch.setitem(globals(), "body", lambda role, asked, tries: "return a * b" if role.endswith(":add")
                        else right(role, asked, tries))
    pipeline.start_build(project)
    assert workqueue.wait_idle(120, pid=project)
    p = store.load(project)
    said = [e["text"] for e in store.read_events(project, 0)[0]]
    assert p.get("halted") == "F1" and p["stub_plan"]["stubs"]["calc.py:add"]["step"] == 6, "\n".join(said[-40:])
    actions.skip_feature(project, "F1")
    pipeline.start_build(project)
    assert workqueue.wait_idle(120, pid=project)
    p = store.load(project)
    said = [e["text"] for e in store.read_events(project, 0)[0]]
    assert p["status"] == "done" and feature_plan.delivered(p["plan"]) == {"REQ-2"}, "\n".join([*said, *team[-20:]])
    assert "calc.py:add" not in p["stub_plan"]["stubs"] and "def add" not in (
        store.main_workspace(project) / "calc.py").read_text()
    monkeypatch.setitem(globals(), "body", right)
    actions.reopen_feature(project, "F1")
    pipeline.start_build(project)
    assert workqueue.wait_idle(120, pid=project)
    p = store.load(project)
    said = [e["text"] for e in store.read_events(project, 0)[0]]
    assert p["status"] == "done" and feature_plan.delivered(p["plan"]) == {"REQ-1", "REQ-2"}, "\n".join(said[-25:])
