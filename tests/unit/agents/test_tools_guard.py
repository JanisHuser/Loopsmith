"""ToolBox(guard=True): what shell commands may change, for builders and for reviewers."""
import pytest

from app.agents.tools import ToolBox
from app.workspace import ticketwork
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


def test_the_file_of_a_tickets_own_test_is_never_moved_or_deleted(ws):
    """The recipe manager's TKT-66 is done by recipes/test_import_service.py::test_partial_import_failure. Its worker
    moved the file to tests/unit/, with a reason, and worked 80 minutes on the copy: every finish was refused for a
    test that "does not exist", and the ticket was FAILED for the user."""
    commit(ws, {"recipes/test_imp.py": CODE, "recipes/test_small.py": "def test_b():\n    assert True\n"}, "tests")
    tb = box(ws)
    tb.done_by = {"recipes/test_imp.py": ["recipes/test_imp.py::test_a"],
                  "recipes/test_small.py": ["recipes/test_small.py::test_b"]}
    out = tb.execute("allow_rewrite", {"paths": "recipes/test_imp.py", "reason": "moving it to tests/unit"})[0]
    assert "you may now rewrite or delete recipes/test_imp.py" in out
    assert "stays at its path" in out and "recipes/test_imp.py::test_a" in out  # said before it is tried
    for command in ("mkdir -p tests/unit && mv recipes/test_imp.py tests/unit/test_imp.py", "rm recipes/test_imp.py",
                    "git rm -q recipes/test_small.py",  # a short file too
                    "git mv recipes/test_imp.py tests_imp.py && echo 'x = 1' > tests_imp.py"):
        out = run(tb, command)
        assert "error: undone: recipes/test_" in out and "QA runs it at that path" in out, command
        assert "edit_file" in out and "allow_rewrite" not in out  # the way on, and not the one that does not help
        assert (ws / "recipes/test_imp.py").read_text() == CODE and (ws / "recipes/test_small.py").exists()
        assert not (ws / "tests/unit/test_imp.py").exists()  # the move is undone; a changed copy is a file of its own
    assert "undone" not in run(tb, "echo 'def test_a(): assert 1' > recipes/test_imp.py")  # its content may change
    assert "undone" not in run(tb, "cp recipes/test_imp.py tests/test_more.py")  # and a copy elsewhere is its own
    out = run(tb, "rm recipes/test_imp.py; rm mod.py")  # both rules in one command, each with its own way on
    assert "error: undone: recipes/test_imp.py stays" in out and "mod.py (deleted)" in out and "allow_rewrite" in out
    assert (ws / "mod.py").read_text() == CODE and (ws / "recipes/test_imp.py").exists()


def test_a_file_that_is_not_there_is_answered_with_what_to_do_next(ws):
    """TKT-66's worker read the test file it had moved away three times: "[Errno 2] No such file or directory:
    '/data/projects/…'"."""
    tb = ToolBox(ws, "builder", ["read_file", "write_file"], guard=True)
    tb.done_by = {"tests/test_calc.py": ["tests/test_calc.py::test_add"]}
    out = tb.execute("read_file", {"path": "nope/calc.py"})[0]
    assert out.startswith("error: nope/calc.py does not exist. list_files shows what does; search without path")
    out = tb.execute("read_file", {"path": "tests/test_calc.py"})[0]
    assert "does not exist. It is where this ticket's own test goes (tests/test_calc.py::test_add)" in out
    assert "write_file" in out and "Errno" not in out
    (ws / "pkg").mkdir()
    assert "is a directory. list_files" in tb.execute("read_file", {"path": "pkg"})[0]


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


STUB = "".join(f"def f{i}():\n    raise Todo('not implemented yet (F4)')\n\n\n" for i in range(10))


@pytest.fixture
def later_run(tmp_path):
    """The second run of TKT-2, whose first one filled in the placeholders of another feature."""
    ws = init(tmp_path)
    commit(ws, {"vendor.py": STUB}, "TKT-1: skeleton")
    commit(ws, {"vendor.py": CODE}, "TKT-2: too much")

    def make():
        tb = ToolBox(ws, "builder", ["write_file", "edit_file", "run_command", "undo_changes"], guard=True)
        tb.ticket, tb.ticket_start = "TKT-2", ticketwork.start(ws, "TKT-2")
        return tb
    return ws, make


def test_a_ticket_may_take_back_what_its_earlier_run_did(later_run):
    ws, make = later_run
    for act in (lambda tb: tb.execute("write_file", {"path": "vendor.py", "content": STUB})[0],
                lambda tb: run(tb, "git show HEAD~1:vendor.py > vendor.py"),
                lambda tb: tb.execute("undo_changes", {"paths": "vendor.py"})[0]):
        (ws / "vendor.py").write_text(CODE)
        assert "error" not in act(make()) and (ws / "vendor.py").read_text() == STUB


def test_a_ticket_may_not_drop_its_earlier_work_for_something_new(later_run):
    ws, make = later_run
    out = make().execute("write_file", {"path": "vendor.py", "content": "class Other: pass\n"})[0]
    assert out.startswith("error: refused") and "undo_changes" in out
    assert "undo_changes" in run(make(), "echo 'class Other: pass' > vendor.py")
    assert (ws / "vendor.py").read_text() == CODE


def test_undo_changes_keeps_to_what_the_builder_may_write(later_run):
    _, make = later_run
    assert make().execute("undo_changes", {"paths": ".loopsmith/plan.json"})[0].startswith("error")
    assert make().execute("undo_changes", {"paths": ""})[0].startswith("error: give the files")


def test_undo_changes_may_put_a_playbook_back(later_run, monkeypatch):
    """A version that was there is no new playbook: the rule that sends writes to write_playbook does not stop it."""
    ws, make = later_run
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "always")
    commit(ws, {"ansible/base.yml": "# broken\n"}, "TKT-2: a playbook")
    tb = make()
    assert tb.execute("write_file", {"path": "ansible/base.yml", "content": "# x\n"})[0].startswith("error:")
    assert "removed" in tb.execute("undo_changes", {"paths": "ansible/base.yml"})[0]
    assert not (ws / "ansible" / "base.yml").exists()


def test_a_ticket_may_drop_what_it_only_added(later_run):
    ws, make = later_run
    commit(ws, {"vendor.py": STUB + CODE}, "TKT-2: more than asked")
    assert edit(make(), "vendor.py", CODE, "").startswith("edited")


def test_undo_changes_says_first_what_it_takes_away_from_a_file_the_run_edited(later_run):
    """The recipe manager's TKT-137 and TKT-21 each had REQ-2's check at 10 of 11 criteria, broke a file with one
    edit and called undo_changes "to revert my changes": the file went back to before the ticket, and the check to 1
    of 11."""
    ws, make = later_run
    tb = make()
    first = CODE.splitlines()[0]
    assert "edited" in tb.execute("edit_file", {"path": "vendor.py", "old": first, "new": first + "  # broken"})[0]
    edited = (ws / "vendor.py").read_text()
    out = tb.execute("undo_changes", {"paths": "vendor.py"})[0]
    assert out.startswith("not undone yet") and "BEFORE YOUR TICKET" in out and "not only your last edit" in out
    assert "edit_file" in out and "call undo_changes again" in out and (ws / "vendor.py").read_text() == edited
    assert "back as it was before your ticket" in tb.execute("undo_changes", {"paths": "vendor.py"})[0]  # it is meant
    assert (ws / "vendor.py").read_text() == STUB


@pytest.mark.parametrize("command", ["git checkout HEAD -- vendor.py", "cd . && git restore vendor.py", "git stash",
                                     "git reset --hard", "git -C . commit -am x"])
def test_a_worker_on_a_ticket_never_changes_gits_state_in_the_shell(later_run, command):
    """The recipe manager's TKT-115 was refused undo_changes on a file other tickets had changed too, ran
    `git checkout HEAD -- src/app/main.py`, and six criteria of REQ-2 that had passed failed again."""
    ws, make = later_run
    (ws / "vendor.py").write_text(CODE + "# this run's work\n")
    out = run(make(), command)
    assert out.startswith("error: not run: `git ") and "undo_changes" in out and "edit_file" in out
    assert (ws / "vendor.py").read_text() == CODE + "# this run's work\n"
    assert "error: not run" not in run(make(), "git log --oneline -1") + run(make(), "git diff --stat")
    plain = ToolBox(ws, "builder", ["run_command"], guard=True)  # no ticket (the merge agent, a setup): as before
    assert "error: not run" not in run(plain, "git status --short")

