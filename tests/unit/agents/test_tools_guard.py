"""ToolBox(guard=True): what shell commands may change, for builders and for reviewers."""
import pytest

from app.agents.tools import ToolBox
from tests.unit.gitrepo import commit, init

CODE = "".join(f"def f{i}():\n    return {i}\n\n\n" for i in range(20))


@pytest.fixture
def ws(tmp_path):
    ws = init(tmp_path)
    commit(ws, {"mod.py": CODE, "small.py": "x = 1\n", "data.json": "{}\n" * 30}, "start")
    return ws


def box(ws, mode="builder", guard=True):
    return ToolBox(ws, mode, ["write_file", "edit_file", "run_command", "allow_rewrite"], guard=guard)


def run(tb, command):
    return tb.execute("run_command", {"command": command})[0]


def edit(tb, path, old, new):
    return tb.execute("edit_file", {"path": path, "old": old, "new": new})[0]


@pytest.mark.parametrize("command, what", [
    ("printf 'class Stub: pass\\n' > mod.py", "mod.py (rewritten)"),
    ("python3 -c \"open('mod.py','w').write('x = 1')\"", "mod.py (rewritten)"),
    ("rm mod.py", "mod.py (deleted)"),
    ("git mv mod.py other.py && echo 'x = 1' > other.py", "mod.py (deleted)")])
def test_a_builders_command_cannot_rewrite_or_delete_existing_code(ws, command, what):
    out = run(box(ws), command)
    assert "error: undone" in out and what in out and "allow_rewrite" in out
    assert (ws / "mod.py").read_text() == CODE


def test_a_builders_command_may_create_move_format_and_change_a_little(ws):
    tb = box(ws)
    for command in ("echo 'y = 1' > new.py", "rm new.py", "sed -i.bak 's/return 3$/return 33/' mod.py && rm mod.py.bak",
                    "rm small.py", "echo '[]' > data.json",
                    "python3 -c \"import re;s=open('mod.py').read();"
                    "open('mod.py','w').write(re.sub(r':\\n    ', ': ', s))\"",  # reformatted: every line, same words
                    "mkdir pkg && git mv mod.py pkg/mod.py"):
        assert "undone" not in run(tb, command), command
    assert "return 33" in (ws / "pkg/mod.py").read_text() and not (ws / "mod.py").exists()
    assert "undone" in run(tb, "echo > pkg/mod.py")  # the limits moved along
    assert "return 33" in (ws / "pkg/mod.py").read_text()  # only that command is undone, not the earlier ones


def test_only_the_forbidden_change_of_a_command_is_undone(ws):
    run(box(ws), "echo 'y = 1' > new.py; rm mod.py")
    assert (ws / "new.py").exists() and (ws / "mod.py").read_text() == CODE


def test_shell_and_edits_share_one_budget(ws):
    (ws / "v.txt").write_text("".join(f"alpha{i}\n" for i in range(40)))
    tb = box(ws)
    assert "undone" not in run(tb, "sed -i.bak '1,15s/alpha/beta/' v.txt && rm v.txt.bak")
    outs = [edit(tb, "v.txt", f"alpha{i}\n", f"beta{i}\n") for i in range(20, 26)]
    assert outs[:5] == ["edited v.txt"] * 5 and outs[5].startswith("error: refused, 5")


def test_with_a_reason_a_command_may_delete_existing_code(ws):
    tb = box(ws)
    tb.execute("allow_rewrite", {"paths": "mod.py", "reason": "nothing uses it any more"})
    assert "undone" not in run(tb, "rm mod.py") and not (ws / "mod.py").exists()


def test_a_builder_may_rework_its_own_new_file_as_often_as_it_needs(ws):
    tb = box(ws)
    tb.execute("write_file", {"path": "new.py", "content": CODE})
    for k in range(60):
        assert edit(tb, "new.py", f"def f0():\n    return {k}\n", f"def f0():\n    return {k + 1}\n") == "edited new.py"
    assert tb.execute("write_file", {"path": "new.py", "content": "x = 1\n"})[0].startswith("wrote")
    later = box(ws)  # the next run found it there: existing code now
    (ws / "new.py").write_text(CODE)
    assert later.execute("write_file", {"path": "new.py", "content": "x\n"})[0].startswith("error: refused")


def test_reworking_the_same_lines_of_an_existing_file_counts_once(ws):
    tb = box(ws)
    for k in range(60):
        assert edit(tb, "mod.py", f"def f0():\n    return {k}\n", f"def f0():\n    return {k + 1}\n") == "edited mod.py"


@pytest.mark.parametrize("command", ["echo x >> mod.py", "rm mod.py", "python3 -c \"open('mod.py','w')\"",
                                     "mv mod.py x.py"])
def test_a_reviewers_changes_are_undone(ws, command):
    (ws / "small.py").write_text("x = 2\n")  # the worker's uncommitted work stays
    out = run(box(ws, "reviewer"), command)
    assert out.startswith("exit code: 0") and "you are read-only" in out and "mod.py" in out
    assert (ws / "mod.py").read_text() == CODE and (ws / "small.py").read_text() == "x = 2\n"
    assert not (ws / "x.py").exists()


def test_files_a_reviewers_command_leaves_behind_go_without_a_word(ws):
    out = run(box(ws, "reviewer"), "echo data > .coverage")
    assert "read-only" not in out and not (ws / ".coverage").exists()


@pytest.mark.parametrize("command", ["git stash", "git -C . commit -am x", "git --no-pager checkout .", "git reset"])
def test_a_reviewer_never_changes_gits_state(ws, command):
    for guard in (True, False):
        assert run(box(ws, "reviewer", guard), command).startswith("error: reviewer may only run read-only")


@pytest.mark.parametrize("command, allowed", [
    ("ls 2>&1 | tail -5", True), ("ls nope 2>/dev/null; ls &>/dev/null", True), ("git log --grep commit", True),
    ("echo x > mod.py", False), ("sed -i s/a/b/ mod.py", False), ("echo x | tee mod.py", False)])
def test_a_read_only_chat_is_judged_by_the_command(ws, command, allowed):
    """It runs beside the project's job (no guard): undoing files could undo the job's work."""
    assert run(box(ws, "reviewer", guard=False), command).startswith("exit code:") is allowed
    assert (ws / "mod.py").read_text() == CODE


def test_the_edit_chat_may_delete_what_the_user_asks_it_to(ws):
    assert "undone" not in run(box(ws, guard=False), "rm mod.py") and not (ws / "mod.py").exists()


@pytest.mark.parametrize("mode", ["builder", "reviewer"])
def test_commands_leave_nothing_behind_in_loopsmiths_folder(ws, mode):
    own = ws / ".loopsmith"
    own.mkdir()
    (own / "plan.json").write_text('{"setup_command": "pip install sqlite3"}')
    out = run(box(ws, mode), "cd .loopsmith && python3 -c \"import shutil;shutil.copy('plan.json','plan.json.bak');"
                             "open('plan.json','w').write('{}')\"")
    assert [f.name for f in own.iterdir()] == ["plan.json"] and "sqlite3" in (own / "plan.json").read_text()
    assert "undone in .loopsmith/: plan.json.bak, plan.json" in out
    assert ("set_run_commands" in out) is (mode == "builder")


def test_what_loopsmith_writes_there_meanwhile_stays(ws):
    own = ws / ".loopsmith"
    own.mkdir()
    (own / "plan.json").write_text("{}")
    out = run(box(ws), "echo new > .loopsmith/plan.json.x; mv .loopsmith/plan.json.x .loopsmith/tickets.json")
    assert (own / "tickets.json").exists() and "undone" not in out
