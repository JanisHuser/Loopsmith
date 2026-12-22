import pytest

from app.agents import tools
from app.agents.tools import REWRITE_MIN_LINES, REWRITE_SHARE, ToolBox, digest
from app.project.skills import Skill

BIG = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(40))


def box(tmp_path, mode="builder"):
    return ToolBox(tmp_path, mode, ["write_file", "edit_file", "allow_rewrite", "finish"])


def test_existing_code_is_not_replaced_by_a_stub_without_a_reason(tmp_path):
    (tmp_path / "mod.py").write_text(BIG)
    tb = box(tmp_path)
    for name, args in (("write_file", {"content": "class Stub:\n    pass\n"}),
                       ("edit_file", {"old": BIG[20:], "new": ""})):
        out, done = tb.execute(name, {"path": "mod.py", **args})
        assert out.startswith("error: refused") and "allow_rewrite" in out and not done  # it names the way on
        assert (tmp_path / "mod.py").read_text() == BIG


def test_with_a_reason_existing_code_may_go(tmp_path):
    (tmp_path / "mod.py").write_text(BIG)
    tb, said = box(tmp_path), []
    tb.on_rewrite = lambda paths, reason: said.append((paths, reason))
    assert tb.execute("allow_rewrite", {"paths": "mod.py", "reason": " "})[0].startswith("error: say why")
    assert tb.execute("allow_rewrite", {"paths": "nope.py", "reason": "it is a duplicate"})[0].startswith("error: nope")
    out = tb.execute("allow_rewrite", {"paths": "- mod.py", "reason": "contradicts the contract"})[0]
    assert "you may now rewrite or delete mod.py" in out and said == [(["mod.py"], "contradicts the contract")]
    assert tb.execute("write_file", {"path": "mod.py", "content": "x = 1\n"})[0].startswith("wrote")


def test_a_leaf_models_run_may_rewrite_only_its_leafs_own_files(tmp_path):
    """The recipe manager's leaf model replaced the app's main.py (543 lines) with 21 of its own for a ticket whose
    files were user/preferences.py and src/utils/unit_converter.py, with a reason: the app no longer started."""
    for name in ("main.py", "prefs.py"):
        (tmp_path / name).write_text(BIG)
    tb, said = box(tmp_path), []
    tb.on_rewrite = lambda paths, reason: said.append(paths)
    tb.own = {"prefs.py", "tests/test_prefs.py"}
    out = tb.execute("allow_rewrite", {"paths": "main.py\nprefs.py", "reason": "needs the get_preferences route"})[0]
    assert out.startswith("error: not allowed. main.py: not a file of this ticket (its files: prefs.py, tests/")
    assert "edit_file" in out and "undo_changes" in out and not tb.rewrites and not said  # the way on, same run
    assert tb.execute("write_file", {"path": "main.py", "content": "x = 1\n"})[0].startswith("error: refused")
    assert (tmp_path / "main.py").read_text() == BIG
    assert tb.execute("edit_file", {"path": "main.py", "old": BIG[:20], "new": "import prefs\n" + BIG[:20]})[0] \
        .startswith("edited")  # a small edit of another ticket's file needs no permission
    assert "you may now rewrite or delete prefs.py" in tb.execute(
        "allow_rewrite", {"paths": "prefs.py", "reason": "the stub goes, the real one comes"})[0]
    assert tb.execute("write_file", {"path": "prefs.py", "content": "x = 1\n"})[0].startswith("wrote")


def test_locked_checks_cannot_be_declared_for_a_rewrite(tmp_path):
    (tmp_path / ".loopsmith/acceptance").mkdir(parents=True)
    (tmp_path / ".loopsmith/acceptance/t.sh").write_text("x")
    tb = box(tmp_path)
    out = tb.execute("allow_rewrite", {"paths": ".loopsmith/acceptance/t.sh", "reason": "it is simply wrong"})[0]
    assert out.startswith("error:") and "locked" in out and not tb.rewrites


def test_changing_existing_code_is_free_while_most_of_it_stays(tmp_path):
    (tmp_path / "mod.py").write_text(BIG)
    tb = box(tmp_path)
    inserted = tb.execute("edit_file", {"path": "mod.py", "old": "def f0():\n",
                                        "new": "def g():\n    return 0\n\n\ndef f0():\n"})[0]
    trimmed = tb.execute("edit_file", {"path": "mod.py", "old": "def f1():\n    return 1\n\n", "new": ""})[0]
    assert inserted == trimmed == "edited mod.py" and "def g()" in (tmp_path / "mod.py").read_text()
    whole = (tmp_path / "mod.py").read_text() + "def h():\n    return 0\n"
    assert tb.execute("write_file", {"path": "mod.py", "content": whole})[0].startswith("wrote")


def test_new_and_small_files_can_be_written(tmp_path):
    tb = box(tmp_path)
    assert tb.execute("write_file", {"path": "new.py", "content": BIG})[0].startswith("wrote")
    (tmp_path / "small.py").write_text("x = 1\n" * (REWRITE_MIN_LINES - 1))
    assert tb.execute("write_file", {"path": "small.py", "content": "y = 2\n"})[0].startswith("wrote")


def test_the_verifier_is_not_limited(tmp_path):
    acc = tmp_path / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True)
    (acc / "test_req.py").write_text(BIG)
    out, _ = box(tmp_path, "verifier").execute("write_file", {"path": ".loopsmith/acceptance/test_req.py",
                                                              "content": "def test(): pass\n"})
    assert out.startswith("wrote")


def test_a_run_may_not_rewrite_a_file_in_many_small_edits(tmp_path):
    n = 40
    (tmp_path / "mod.py").write_text("".join(f"alpha{i}\n" for i in range(n)))
    tb = box(tmp_path)
    outs = [tb.execute("edit_file", {"path": "mod.py", "old": f"alpha{i}\n", "new": f"beta{i}\n"})[0]
            for i in range(n)]
    allowed = int(n * REWRITE_SHARE)
    assert outs[:allowed] == ["edited mod.py"] * allowed and outs[allowed].startswith("error: refused, 5")
    fresh = box(tmp_path).execute("edit_file", {"path": "mod.py", "old": f"alpha{n - 1}\n", "new": "y = 0\n"})
    assert fresh[0] == "edited mod.py"  # what counts is the code at the start of the run


def test_writable_limits_writes_to_the_listed_files_in_any_mode(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    tb = ToolBox(tmp_path, "merger", ["write_file", "edit_file"], writable={"a.py"})
    assert tb.execute("edit_file", {"path": "a.py", "old": "1", "new": "2"})[0] == "edited a.py"
    out, _ = tb.execute("write_file", {"path": "b.py", "content": "y\n"})
    assert out.startswith("error: not allowed: b.py") and "a.py" in out and not (tmp_path / "b.py").exists()
    tb.outside = " Dispute it."  # what the run can do instead (a worker on one stub)
    assert tb.execute("write_file", {"path": "b.py", "content": "y\n"})[0].endswith("a.py. Dispute it.")


def test_an_edit_that_differs_only_in_trailing_whitespace_is_applied(tmp_path):
    (tmp_path / "m.py").write_text("def f():   \n    return 1\n")
    edit = {"path": "m.py", "old": "def f():\n    return 1", "new": "def f():\n    return 2"}
    out = box(tmp_path).execute("edit_file", edit)[0]
    assert out == "edited m.py" and (tmp_path / "m.py").read_text() == "def f():\n    return 2\n"


def test_an_edit_that_does_not_match_shows_the_closest_lines(tmp_path):
    (tmp_path / "m.py").write_text("".join(f"def f{i}():\n    return {i}\n\n" for i in range(30)))
    out = box(tmp_path).execute("edit_file", {"path": "m.py", "old": "def f17():\n    return 71\n", "new": "x"})[0]
    assert out.startswith("error: `old` text not found. The closest part of the file is lines")
    assert "   52| def f17():" in out and "   53|     return 17" in out
    out = box(tmp_path).execute("edit_file", {"path": "m.py", "old": "zzz qqq", "new": "x"})[0]
    assert out == "error: `old` text not found. Re-read the file and copy the snippet exactly."


def test_an_edit_that_differs_only_in_its_indentation_is_applied_where_the_code_is(tmp_path):
    """A quarter of the recipe manager's missed edits: a method body written as if it stood at the top level."""
    code = ("class Repo:\n    def get(self, key):\n        row = self.db.get(key)\n        return row\n\n"
            "    def all(self):\n        return []\n")
    (tmp_path / "m.py").write_text(code)
    edit = {"path": "m.py", "old": "def get(self, key):\n    row = self.db.get(key)\n    return row\n",
            "new": "def get(self, key):\n    row = self.db.get(key)\n    if row is None:\n        raise KeyError(key)\n"
                   "    return row\n"}
    assert box(tmp_path).execute("edit_file", edit)[0] == "edited m.py"
    assert (tmp_path / "m.py").read_text() == (
        "class Repo:\n    def get(self, key):\n        row = self.db.get(key)\n        if row is None:\n"
        "            raise KeyError(key)\n        return row\n\n    def all(self):\n        return []\n")
    deeper = {"path": "m.py", "old": "            def all(self):\n                return []",
              "new": "            def all(self):\n                return list(self.db)"}
    assert box(tmp_path).execute("edit_file", deeper)[0] == "edited m.py"  # written deeper than it is: taken back
    assert (tmp_path / "m.py").read_text().endswith("    def all(self):\n        return list(self.db)\n")


def test_an_edit_whose_place_is_not_clear_is_not_guessed(tmp_path):
    (tmp_path / "m.py").write_text("def a():\n    return 1\n\n\nclass B:\n    def a():\n        return 1\n"
                                   "    x = 'return 10'\n")
    twice = box(tmp_path).execute("edit_file", {"path": "m.py", "old": "return 1  \n", "new": "return 2\n"})[0]
    assert twice.startswith("error: `old` text not found as written") and "matches 2 places" in twice
    uneven = {"path": "m.py", "old": "class B:\ndef a():\n    return 1\n", "new": "class B:\n    pass\n"}
    out = box(tmp_path).execute("edit_file", uneven)[0]  # the lines differ by more than one indentation
    assert out.startswith("error: `old` text not found. The whole file as it is now (8 lines):")
    assert "    5| class B:" in out and (tmp_path / "m.py").read_text().count("return 1") == 3
    one = {"path": "m.py", "old": "x = 'return 10'", "new": "x = 'return 11'"}  # exact, inside a longer line
    assert box(tmp_path).execute("edit_file", one)[0] == "edited m.py"
    assert (tmp_path / "m.py").read_text().endswith("    x = 'return 11'\n")


def test_an_edit_that_is_applied_already_says_so(tmp_path):
    """The model sends an edit again after a later step failed: `old` is gone because `new` is there."""
    (tmp_path / "m.py").write_text("def f():\n    value = load()\n    return value\n")
    edit = {"path": "m.py", "old": "def f():\n    return load()\n",
            "new": "def f():\n    value = load()\n    return value\n"}
    out = box(tmp_path).execute("edit_file", edit)[0]
    assert out == ("error: `old` text not found: the file has `new` already (lines 1-3), so this edit is applied. "
                   "Do not send it again; go on with your next step.")
    short = box(tmp_path).execute("edit_file", {"path": "m.py", "old": "return None", "new": "return value"})[0]
    assert short.startswith("error: `old` text not found. The whole file as it is now (3 lines):")  # too little to tell


def test_a_refused_finish_is_not_terminal_and_a_passed_one_reports_what_was_verified(tmp_path):
    tb = ToolBox(tmp_path, "builder", ["finish"])
    answers = [(False, "error: finish refused: REQ-2 check: FAIL"), (True, "REQ-2 check: PASS")]
    tb.finish_gate = lambda: answers.pop(0)
    out, done = tb.execute("finish", {"summary": "done", "test_results": "all green"})
    assert (out, done) == ("error: finish refused: REQ-2 check: FAIL", False) and tb.report == {}
    out, done = tb.execute("finish", {"summary": "done", "test_results": "all green"})
    assert (out, done) == ("done", True)
    assert tb.report["test_results"] == "all green\nVerified before QA (finish gate):\nREQ-2 check: PASS"


def skill(name, tools=(), body="do it"):
    return Skill(name, "when", body, tuple(tools), ("work",))


def test_a_skill_brings_its_instructions_and_tools(tmp_path):
    tb = ToolBox(tmp_path, "builder", ["read_file", "finish"], hooks={"run_quality": lambda: "clean"})
    assert tb.execute("run_quality", {})[0].startswith("error: unknown tool")  # not granted: no way around it
    tb.offer({"quality": skill("quality", ["run_quality", "write_playbook"])}, {"run_quality"})
    assert tb.names == ["read_file", "use_skill", "finish"]
    assert "Available: quality" in tb.execute("use_skill", {"name": "nope"})[0]
    out = tb.execute("use_skill", {"name": "quality"})[0]
    assert "do it" in out and out.endswith("call now: run_quality")  # write_playbook is not permitted in this run
    assert tb.names == ["read_file", "use_skill", "run_quality", "finish"]  # the tool that ends the run stays last
    assert tb.execute("run_quality", {})[0] == "clean" and "SKILL: quality" in tb.loaded_text()


def test_calling_a_skills_tool_loads_the_skill(tmp_path):
    tb = ToolBox(tmp_path, "builder", ["finish"], hooks={"run_quality": lambda: "clean"})
    tb.offer({"quality": skill("quality", ["run_quality"])}, {"run_quality"})
    assert tb.execute("run_quality", {})[0] == "clean" and "quality" in tb.loaded


def test_a_run_may_update_many_tests_of_a_unit_test_file_but_not_gut_it(tmp_path):
    n = 40  # a ticket that changes behaviour may have to update every test that pinned the old one
    (tmp_path / "tests").mkdir()
    test = tmp_path / "tests" / "test_recipes.py"
    test.write_text("".join(f"def test_{i}():\n    assert f{i}() is None\n" for i in range(n)))
    tb = box(tmp_path)
    outs = [tb.execute("edit_file", {"path": "tests/test_recipes.py", "old": f"assert f{i}() is None\n",
                                     "new": f"assert f{i}() == {i}\n"})[0] for i in range(n)]
    assert outs == ["edited tests/test_recipes.py"] * n
    gut = tb.execute("edit_file", {"path": "tests/test_recipes.py", "old": test.read_text()[40:], "new": ""})[0]
    assert gut.startswith("error: refused")


def test_a_worker_is_warned_before_its_last_refused_finish_and_then_its_run_ends(tmp_path):
    tb = ToolBox(tmp_path, "builder", ["finish"])
    tb.finish_gate = lambda: (False, "error: finish refused: tests: FAIL")
    tb.max_refusals = 3
    first = tb.execute("finish", {"summary": "done"})[0]
    assert first == "error: finish refused: tests: FAIL" and not tb.ended
    second = tb.execute("finish", {"summary": "done"})[0]
    assert "WARNING: your next refused finish ends this run" in second and not tb.ended
    third, done = tb.execute("finish", {"summary": "done"})
    assert not done and "your run ends now" in third
    assert tb.ended.startswith("finish refused 3 times") and "tests: FAIL" in tb.ended and tb.report == {}


def test_without_a_limit_finish_may_be_refused_any_number_of_times(tmp_path):
    tb = ToolBox(tmp_path, "builder", ["finish"])
    tb.finish_gate = lambda: (False, "error: finish refused: tests: FAIL")
    outs = [tb.execute("finish", {"summary": "done"})[0] for _ in range(5)]
    assert outs == ["error: finish refused: tests: FAIL"] * 5 and not tb.ended


def test_editing_loopsmiths_copy_of_the_plan_is_refused_with_the_way_out(tmp_path):
    (tmp_path / ".loopsmith").mkdir()
    (tmp_path / ".loopsmith" / "plan.json").write_text("{}")
    out = box(tmp_path).execute("edit_file", {"path": ".loopsmith/plan.json", "old": "{}", "new": "{1}"})[0]
    assert "changes nothing" in out and "set_run_commands" in out and "dispute_check" not in out


def test_a_builder_saves_sandbox_playbooks_only_through_write_playbook(tmp_path, monkeypatch):
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "always")
    tb = ToolBox(tmp_path, "builder", ["write_file"])
    book = "- hosts: localhost\n  tasks: [{npm: {}}]\n"
    out = tb.execute("write_file", {"path": "ansible/dev.yml", "content": book})[0]
    assert out.startswith("error:") and "write_playbook" in out and "skill `environment`" in out
    assert not (tmp_path / "ansible" / "dev.yml").exists()
    assert not tb.execute("write_file", {"path": "ansible/roles/x.yml", "content": "x: 1\n"})[0].startswith("error:")
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "off")  # no agent changes the environment: playbooks are plain files
    assert not tb.execute("write_file", {"path": "ansible/dev.yml", "content": "x: 1\n"})[0].startswith("error:")


def test_a_package_installed_by_hand_is_said_to_last_only_as_long_as_the_sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "always")
    tb = ToolBox(tmp_path, "builder", ["run_command"])
    for command in ("echo pip install sqlalchemy", "echo python3 -m pip install -r requirements.txt",
                    "echo apt-get install -y jq", "echo npm install --save-dev -g eslint"):
        assert "dependency file (requirements.txt" in tb.execute("run_command", {"command": command})[0], command
    for command in ("echo npm install", "echo pip list", "false pip install x"):  # the workspace's own; failed
        assert "installed in this sandbox only" not in tb.execute("run_command", {"command": command})[0], command
    assert tb.hand_installed == ["sqlalchemy"]  # by name, and only what succeeded (finish checks them: deps.undeclared)



def test_a_command_in_a_sandbox_gets_the_declared_dependencies_first(tmp_path, monkeypatch):
    from app.agents import tools
    ran = []
    monkeypatch.setattr(tools, "run_shell", lambda cmd, root, limit: ran.append(cmd) or (0, "ok"))
    monkeypatch.setattr(tools.deps, "command", lambda ws: "test -f /tmp/stamp || install")
    tb = ToolBox(tmp_path, "builder", ["run_command"])
    tb.execute("run_command", {"command": "python -m pytest -q"})
    assert ran == ["test -f /tmp/stamp || install; python -m pytest -q"]
    monkeypatch.setattr(tools.deps, "command", lambda ws: "")  # no sandbox, or nothing declared
    tb.execute("run_command", {"command": "ls"})
    assert ran[-1] == "ls"


def test_search_in_one_file_finds_its_lines(tmp_path):
    """QA searched "class RecipeRepository" with the file as path six times and got "no matches" each time, while
    grep found it: a file has nothing below it to walk."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "repo.py").write_text("import logging\n\nclass RecipeRepository:\n    pass\n")
    (tmp_path / "src" / "other.py").write_text("class RecipeRepository2:\n    pass\n")
    tb = ToolBox(tmp_path, "reviewer", ["search"])
    assert tb.t_search("class RecipeRepository", "src/repo.py") == "src/repo.py:3: class RecipeRepository:"
    assert tb.t_search("nothing like it", "src/repo.py") == "no matches"
    assert len(tb.t_search("class RecipeRepository", "src").splitlines()) == 2


def test_search_in_a_path_that_does_not_exist_says_so(tmp_path):
    tb = ToolBox(tmp_path, "reviewer", ["search"])
    out = tb.t_search("x", "src/missing.py")
    assert out.startswith("error: src/missing.py does not exist") and "list_files" in out


def test_listing_a_directory_that_does_not_exist_says_so_and_where_to_look(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/a.md").write_text("x\n")
    tb = ToolBox(tmp_path, "reviewer", ["list_files"])
    out = tb.t_list_files("docs/requirements/cook")
    assert out.startswith("error: there is no directory docs/requirements/cook yet") and 'path="docs"' in out
    assert "write_file creates it" in out and 'read_file(path="docs/a.md")' in tb.t_list_files("docs/a.md")
    assert tb.t_list_files("docs") == "a.md"


def test_asking_for_a_skill_the_run_started_with_says_it_is_loaded(tmp_path):
    """An 8B leaf called use_skill("implement") four times in one run: "no skill 'implement'" each time."""
    tb = ToolBox(tmp_path, "builder", ["use_skill", "write_file", "finish"])
    tb.start_with(["implement"])
    out = tb.t_use_skill("implement")
    assert "loaded already" in out and "write_file" in out and not out.startswith("error")
    assert tb.t_use_skill("nonsense").startswith("error: no skill 'nonsense'")


def test_a_short_slice_of_a_file_is_widened(tmp_path):
    (tmp_path / "small.py").write_text("".join(f"a{i} = {i}\n" for i in range(1, 103)))
    (tmp_path / "big.py").write_text("".join(f"b{i} = {i}\n" for i in range(1, 401)))
    tb = ToolBox(tmp_path, "builder", ["read_file"])
    small = tb.t_read_file("small.py", 18, 28)
    assert "    1| a1 = 1" in small and "  102| a102 = 102" in small and "the whole file, 102 lines" in small
    assert "the whole file" in tb.t_read_file("small.py", 200, 210)  # past its end: not "(empty file)"
    part = tb.t_read_file("big.py", 100, 110)
    assert "  100| b100" in part and "  179| b179" in part and "  180|" not in part and "lines 100-179 of 400" in part
    assert "[" not in tb.t_read_file("big.py", 100, 300) and "[" not in tb.t_read_file("big.py")
    last = tb.t_read_file("big.py", 500, 520)
    assert "  400| b400" in last and "  321| b321" in last and "only 400 lines" in last


def test_the_sandboxes_path_of_the_workspace_is_the_workspace(tmp_path):
    """Commands run in /workspace and print that path; 17 file calls of the recipe manager's agents used it and got
    "path escapes workspace"."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("x = 1\n")
    tb = ToolBox(tmp_path, "builder", ["read_file", "write_file", "edit_file", "list_files"])
    assert "x = 1" in tb.execute("read_file", {"path": "/workspace/src/main.py"})[0]
    assert tb.execute("edit_file", {"path": "/workspace/src/main.py", "old": "x = 1", "new": "x = 2"})[0] == (
        "edited src/main.py")
    assert "src" in tb.execute("list_files", {"path": "/workspace"})[0]
    out = tb.execute("read_file", {"path": "/etc/passwd"})[0]
    assert "path escapes workspace: /etc/passwd" in out and "relative to the project's folder" in out
    assert "escapes workspace" in tb.execute("read_file", {"path": "/workspace/../etc/passwd"})[0]
    assert "escapes workspace" in tb.execute("read_file", {"path": "/workspaces/x.py"})[0]


def test_gits_own_data_is_never_written_by_a_tool(tmp_path):
    """A builder wrote .git/config (core.fsmonitor) and the engine's next commit ran its command (core/gitenv.py)."""
    (tmp_path / ".git" / "hooks").mkdir(parents=True)
    (tmp_path / ".git" / "config").write_text("[core]\n")
    for mode in ("builder", "verifier"):
        tb = box(tmp_path, mode)
        for path in (".git/config", ".git/hooks/pre-commit", "vendor/lib/.git/config"):
            out, _ = tb.execute("write_file", {"path": path, "content": "x"})
            assert out.startswith("error") and "git's own data" in out and ".gitignore" in out, (mode, path)
        out, _ = tb.execute("edit_file", {"path": ".git/config", "old": "[core]", "new": "[core]\n\tfsmonitor = x"})
        assert out.startswith("error") and "git's own data" in out
    assert (tmp_path / ".git" / "config").read_text() == "[core]\n"
    out, _ = box(tmp_path).execute("write_file", {"path": ".gitignore", "content": "node_modules/\n"})
    assert not out.startswith("error")


def test_a_write_that_changes_nothing_is_no_change_of_the_run(tmp_path):
    """R-151 rewrote one line of requirements.txt some fifteen times; every write counted as progress and the run
    went on to its step limit on the same failing test."""
    (tmp_path / "requirements.txt").write_text("httpx==0.28\nfastapi\n")
    tb = box(tmp_path)
    out, _ = tb.execute("edit_file", {"path": "requirements.txt", "old": "httpx==0.28", "new": "httpx==0.28"})
    assert out.startswith("error: nothing changed") and "`old` and `new` are the same text" in out and tb.changes == 0
    out, _ = tb.execute("write_file", {"path": "requirements.txt", "content": "httpx==0.28\nfastapi\n"})
    assert out.startswith("unchanged: requirements.txt has exactly this content already") and tb.changes == 0
    assert "edited" in tb.execute("edit_file", {"path": "requirements.txt", "old": "0.28", "new": "0.29"})[0]
    assert tb.changes == 1
    # back and forth between two versions: the file changes, the run gets nowhere
    for old, new in (("0.29", "0.28"), ("0.28", "0.29"), ("0.29", "0.28")):
        assert "edited" in tb.execute("edit_file", {"path": "requirements.txt", "old": old, "new": new})[0]
    assert tb.changes == 1
    assert "edited" in tb.execute("edit_file", {"path": "requirements.txt", "old": "0.28", "new": "0.27"})[0]
    assert tb.changes == 2
    tb.execute("write_file", {"path": "new.py", "content": "x = 1\n"})
    assert tb.changes == 3


def test_the_mark_of_a_shortened_call_is_not_taken_as_text(tmp_path):
    """Old calls are shortened to "[115 lines elided]" in the conversation; 57 later calls sent that back as the
    content to write, and write_file wrote it."""
    (tmp_path / "mod.py").write_text("a = 1\n")
    tb = box(tmp_path)
    for name, args in (("write_file", {"path": "mod.py", "content": "[115 lines elided]"}),
                       ("edit_file", {"path": "mod.py", "old": "a = 1", "new": " [3 lines elided]\n"})):
        out, done = tb.execute(name, args)
        assert out.startswith("error:") and "only marks where the text" in out and "read_file" in out and not done
    assert (tmp_path / "mod.py").read_text() == "a = 1\n" and tb.changes == 0
    out, _ = tb.execute("write_file", {"path": "notes.md", "content": "the log said [3 lines elided] twice\n"})
    assert out.startswith("wrote")


def test_a_tool_the_run_is_not_offered_answers_with_what_to_do_instead(tmp_path):
    tb = box(tmp_path)
    tb.withheld["split_ticket"] = "error: this run cannot split TKT-1: do one piece now"
    assert tb.execute("split_ticket", {"keep": "a", "rest": "b"}) == (tb.withheld["split_ticket"], False)
    tb.offer({}, set())
    tb.names.append("use_skill")
    assert tb.execute("use_skill", {"name": "split-ticket"})[0] == tb.withheld["split_ticket"]
    assert tb.execute("nonsense", {})[0].startswith("error: unknown tool nonsense")


def test_a_skill_loaded_on_the_way_is_not_sent_a_second_time(tmp_path):
    tb = box(tmp_path)
    tb.offer({"debugging": skill("debugging", body="Find the root cause. " * 40)}, set())
    first, _ = tb.execute("use_skill", {"name": "debugging"})
    again, _ = tb.execute("use_skill", {"name": "`debugging`"})
    assert first.startswith("=== SKILL: debugging ===") and "Find the root cause" not in again
    assert "loaded already" in again and "take the next step it describes" in again


LONG = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(40))  # 120 lines: not shown whole on a miss


def reading(tmp_path, text=LONG, name="m.py"):
    (tmp_path / name).write_text(text)
    return ToolBox(tmp_path, "builder", ["read_file", "write_file", "edit_file", "replace_lines", "allow_rewrite",
                                         "finish"])


def test_replacing_lines_is_a_tool_of_its_own_with_every_field_required(tmp_path):
    """As two optional fields of edit_file, the 8B sent 9 of 14 edits of a run with neither `old` nor the numbers and
    the whole file in `new`, three of them with read_file's line numbers in front of every line."""
    from app.agents.tools import DEFS
    assert DEFS["replace_lines"]["function"]["parameters"]["required"] == ["path", "start_line", "end_line", "new"]
    assert DEFS["edit_file"]["function"]["parameters"]["required"] == ["path", "old", "new"]
    assert "start_line" not in DEFS["edit_file"]["function"]["parameters"]["properties"]
    tb = reading(tmp_path, "a = 1\nb = 2\nc = 3\n")
    tb.execute("read_file", {"path": "m.py"})
    out = tb.execute("replace_lines", {"path": "m.py", "start_line": 2, "end_line": 2, "new": "b = 20"})[0]
    assert out.startswith("edited m.py: lines 2-2") and (tmp_path / "m.py").read_text() == "a = 1\nb = 20\nc = 3\n"
    assert tb.changes == 1
    out = tb.execute("replace_lines", {"path": "nope.py", "start_line": 1, "end_line": 1, "new": "x"})[0]
    assert out == "error: nope.py does not exist: create it with write_file."
    assert tb.execute("replace_lines", {"path": ".git/config", "start_line": 1, "end_line": 1, "new": "x"})[0] \
        .startswith("error")
    # the whole file in `new` and nothing else: what the 8B sent; the answer names the three calls that do it
    out = tb.execute("edit_file", {"path": "m.py", "new": "    1| a = 1\n    2| b = 2\n"})[0]
    assert out.startswith("error: nothing was replaced: edit_file needs `old`")
    assert "replace_lines(path, start_line, end_line, new)" in out and "write_file(path, content)" in out
    assert (tmp_path / "m.py").read_text() == "a = 1\nb = 20\nc = 3\n"


def test_a_file_written_with_the_line_numbers_of_read_file_is_written_without_them(tmp_path):
    tb = reading(tmp_path, "a = 1\n")
    tb.execute("write_file", {"path": "n.py", "content": "    1| a = 1\n    2| \n    3| b = 2\n"})
    assert (tmp_path / "n.py").read_text() == "a = 1\n\nb = 2\n"
    tb.execute("write_file", {"path": "t.md", "content": "| a | b |\n| 1 | 2 |\n"})  # a table is not numbered lines
    assert (tmp_path / "t.md").read_text() == "| a | b |\n| 1 | 2 |\n"


def test_a_role_without_the_tool_is_not_sent_to_it(tmp_path):
    (tmp_path / "m.py").write_text(LONG)
    tb = ToolBox(tmp_path, "builder", ["read_file", "write_file", "edit_file", "finish"])
    out = tb.execute("edit_file", {"path": "m.py", "old": "def f17():\n    return 71\n", "new": "x"})[0]
    assert "   52| def f17():" in out and "replace_lines" not in out
    (tmp_path / "x.py").write_text("x = 1\nx = 1\n")
    assert "replace_lines" not in tb.execute("edit_file", {"path": "x.py", "old": "x = 1", "new": "x = 2"})[0]


def test_an_edit_by_line_number_replaces_the_lines_read_file_showed(tmp_path):
    """200 of the 8B's 509 edits missed their `old` text: it cannot repeat a text letter for letter, a number it can."""
    tb = reading(tmp_path, "a = 1\nb = 2\nc = 3\n")
    assert "    2| b = 2" in tb.execute("read_file", {"path": "m.py"})[0]
    out = tb.execute("edit_file", {"path": "m.py", "start_line": 2, "end_line": 2, "new": "b = 20\nbb = 21"})[0]
    assert (tmp_path / "m.py").read_text() == "a = 1\nb = 20\nbb = 21\nc = 3\n"
    assert out.startswith("edited m.py: lines 2-2 replaced with 2 lines. The file now:")
    assert "    3| bb = 21" in out and "    4| c = 3" in out and tb.changes == 1
    # the answer showed the whole file, so its numbers are good for the next edit
    out = tb.execute("edit_file", {"path": "m.py", "start_line": 4, "end_line": 4, "new": ""})[0]
    assert (tmp_path / "m.py").read_text() == "a = 1\nb = 20\nbb = 21\n" and "replaced with 0 lines" in out


def test_an_edit_by_line_number_needs_the_file_as_it_was_read(tmp_path):
    tb = reading(tmp_path)
    out = tb.execute("edit_file", {"path": "m.py", "start_line": 2, "end_line": 2, "new": "    return 999"})[0]
    assert out.startswith("error: not replaced: m.py is not as you last read it") and 'read_file(path="m.py")' in out
    assert (tmp_path / "m.py").read_text() == LONG
    tb.execute("read_file", {"path": "m.py"})
    assert tb.execute("edit_file", {"path": "m.py", "old": "return 5\n", "new": "return 55\n"})[0] == "edited m.py"
    # the file changed after the read: the numbers may have moved, so they are not taken
    out = tb.execute("edit_file", {"path": "m.py", "start_line": 2, "end_line": 2, "new": "    return 999"})[0]
    assert out.startswith("error: not replaced") and "return 999" not in (tmp_path / "m.py").read_text()
    tb.execute("read_file", {"path": "m.py", "start_line": 1, "end_line": 90})
    out = tb.execute("edit_file", {"path": "m.py", "start_line": 2, "end_line": 2, "new": "    return 999"})[0]
    assert out.startswith("edited m.py: lines 2-2 replaced with 1 line. It reads there now")
    assert (tmp_path / "m.py").read_text().startswith("def f0():\n    return 999\n\ndef f1():")
    assert "    2|     return 999" in out and "   40|" not in out  # the lines around the edit, not the file


def test_a_file_shown_in_the_bundle_can_be_edited_by_its_numbers(tmp_path):
    tb = reading(tmp_path, "a = 1\nb = 2\n")
    tb.known = {"m.py": digest("a = 1\nb = 2\n")}
    out = tb.execute("edit_file", {"path": "m.py", "start_line": 1, "end_line": 1, "new": "a = 10"})[0]
    assert out.startswith("edited m.py") and (tmp_path / "m.py").read_text() == "a = 10\nb = 2\n"


def test_an_edit_that_missed_can_be_sent_again_with_the_numbers_it_was_shown(tmp_path):
    tb = reading(tmp_path)
    out = tb.execute("edit_file", {"path": "m.py", "old": "def f17():\n    return 71\n", "new": "x"})[0]
    assert "   52| def f17():" in out and "   53|     return 17" in out
    assert 'replace_lines(path="m.py", start_line=N, end_line=M, new=...)' in out
    out = tb.execute("replace_lines", {"path": "m.py", "start_line": 53, "end_line": 53, "new": "    return 71"})[0]
    assert out.startswith("edited m.py: lines 53-53")
    assert "def f17():\n    return 71\n" in (tmp_path / "m.py").read_text()


def test_an_old_text_that_misses_does_not_stop_an_edit_that_also_names_its_lines(tmp_path):
    tb = reading(tmp_path, "a = 1\nb = 2\nc = 3\n")
    tb.execute("read_file", {"path": "m.py"})
    edit = {"path": "m.py", "old": "b=2", "new": "b = 20", "start_line": 2, "end_line": 2}
    assert tb.execute("edit_file", edit)[0].startswith("edited m.py: lines 2-2")
    assert (tmp_path / "m.py").read_text() == "a = 1\nb = 20\nc = 3\n"
    # an `old` that is there once says where: it wins over numbers that may be off by one
    edit = {"path": "m.py", "old": "c = 3", "new": "c = 30", "start_line": 1, "end_line": 1}
    assert tb.execute("edit_file", edit)[0] == "edited m.py"
    assert (tmp_path / "m.py").read_text() == "a = 1\nb = 20\nc = 30\n"


def test_an_old_text_copied_with_its_line_numbers_is_found(tmp_path):
    tb = reading(tmp_path)
    edit = {"path": "m.py", "old": "   52| def f17():\n   53|     return 17",
            "new": "   52| def f17():\n   53|     return 71"}
    assert tb.execute("edit_file", edit)[0] == "edited m.py"
    now = (tmp_path / "m.py").read_text()
    assert "def f17():\n    return 71\n" in now and "52|" not in now


def test_an_edit_by_line_number_says_what_is_wrong_with_it(tmp_path):
    tb = reading(tmp_path, "a = 1\nb = 2\n")
    tb.execute("read_file", {"path": "m.py"})
    out = tb.execute("edit_file", {"path": "m.py", "start_line": 3, "end_line": 4, "new": "c = 3"})[0]
    assert out.startswith("error: m.py has lines 1 to 2; start_line 3 to end_line 4 is not a part of it")
    assert "replace it with itself plus the new lines" in out
    out = tb.execute("edit_file", {"path": "m.py", "start_line": 2, "end_line": 1, "new": "c = 3"})[0]
    assert out.startswith("error: m.py has lines 1 to 2")
    out = tb.execute("edit_file", {"path": "m.py", "start_line": 2, "end_line": 2, "new": "b = 2"})[0]
    assert out.startswith("error: nothing changed: lines 2-2 of m.py are exactly that already") and tb.changes == 0
    assert tb.execute("edit_file", {"path": "m.py", "start_line": 2, "new": "b = 3"})[0].startswith("edited m.py")
    assert (tmp_path / "m.py").read_text() == "a = 1\nb = 3\n"  # one number: that line
    out = tb.execute("edit_file", {"path": "m.py", "new": "b = 4"})[0]
    assert out.startswith("error: nothing was replaced: edit_file needs `old`") and "replace_lines(" in out
    out = tb.execute("edit_file", {"path": "nope.py", "start_line": 1, "end_line": 1, "new": "x"})[0]
    assert out == "error: nope.py does not exist: create it with write_file."


def test_an_edit_by_line_number_keeps_the_rules_of_every_write(tmp_path):
    tb = reading(tmp_path, BIG, "mod.py")
    tb.execute("read_file", {"path": "mod.py"})
    last = len(BIG.splitlines())
    out = tb.execute("edit_file", {"path": "mod.py", "start_line": 1, "end_line": last, "new": "pass"})[0]
    assert out.startswith("error") and "allow_rewrite" in out and (tmp_path / "mod.py").read_text() == BIG
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[core]\n")
    out = tb.execute("edit_file", {"path": ".git/config", "start_line": 1, "end_line": 1, "new": "x"})[0]
    assert out.startswith("error") and (tmp_path / ".git" / "config").read_text() == "[core]\n"


def test_an_old_text_that_is_there_several_times_names_the_line_numbers(tmp_path):
    tb = reading(tmp_path, "x = 1\nx = 1\n")
    out = tb.execute("edit_file", {"path": "m.py", "old": "x = 1", "new": "x = 2"})[0]
    assert out.startswith("error: `old` text occurs 2 times") and "replace_lines(path, start_line" in out


BROKEN = 'def test_x():\n    content = b"""\n    Title\n    assert run(content) == 1\n'


def test_a_write_that_leaves_a_file_unparseable_says_so_with_the_line(tmp_path):
    """One 8B run edited its test file 14 times and ran the test after each: the same unterminated string every
    time, which pytest reports after ten of its own frames."""
    tb = reading(tmp_path, "x = 1\n")
    out = tb.execute("write_file", {"path": "tests/test_x.py", "content": BROKEN})[0]
    assert out.startswith("wrote tests/test_x.py (4 lines)\nBUT tests/test_x.py DOES NOT PARSE as it is now (line 2: ")
    assert '    2|     content = b"""' in out and "No test of it can pass like this" in out
    assert (tmp_path / "tests/test_x.py").read_text() == BROKEN  # the write stands: a long file comes in parts
    # the lines it showed are good for the edit that corrects them, without another read
    fix = {"path": "tests/test_x.py", "start_line": 2, "end_line": 3, "new": '    content = b"Title"'}
    out = tb.execute("edit_file", fix)[0]
    assert out.startswith("edited tests/test_x.py: lines 2-3 replaced with 1 line.") and "DOES NOT PARSE" not in out
    out = tb.execute("edit_file", {"path": "tests/test_x.py", "old": 'b"Title"', "new": 'b"Title'})[0]
    assert out.startswith("edited tests/test_x.py\nBUT tests/test_x.py DOES NOT PARSE") and "    2|" in out


def test_a_write_that_parses_or_is_of_another_kind_gets_no_note(tmp_path):
    tb = reading(tmp_path, "x = 1\n")
    assert tb.execute("write_file", {"path": "a.py", "content": "y = 2\n"})[0] == "wrote a.py (1 lines)"
    assert tb.execute("write_file", {"path": "notes.md", "content": "def (:\n"})[0] == "wrote notes.md (1 lines)"
    out = tb.execute("write_file", {"path": "data.json", "content": '{"a": 1,}\n'})[0]
    assert out.startswith("wrote data.json (1 lines)\nBUT data.json DOES NOT PARSE as it is now (")
    assert tb.execute("edit_file", {"path": "data.json", "old": "1,}", "new": "1}"})[0] == "edited data.json"


def test_a_file_locked_for_the_run_is_not_written_but_can_be_put_back(tmp_path):
    tb = reading(tmp_path, "a==1\n", "requirements.txt")
    tb.locked = {"requirements.txt": "error: not for this run: ask the next one"}
    out = tb.execute("write_file", {"path": "requirements.txt", "content": "b==2\n"})[0]
    assert out == "error: not for this run: ask the next one"
    assert (tmp_path / "requirements.txt").read_text() == "a==1\n"
    tb._check_write(tmp_path / "requirements.txt", restoring=True)  # undo_changes puts a version back
    assert tb.execute("write_file", {"path": "other.txt", "content": "x\n"})[0].startswith("wrote other.txt")


NOISY = ("/usr/local/lib/python3.12/site-packages/pytest_asyncio/plugin.py:306: PytestDeprecationWarning: The "
         "configuration option \"asyncio_default_fixture_loop_scope\" is unset.\n" + "The event loop scope. " * 30 +
         "\n\n  warnings.warn(PytestDeprecationWarning(_DEFAULT_FIXTURE_LOOP_SCOPE_UNSET))\n"
         "============================= test session starts ==============================\n"
         "platform linux -- Python 3.12.8, pytest-8.3.4\ncollected 12 items\n\n" + "tests/test_a.py ....\n" * 400 +
         "=================================== FAILURES ===================================\n"
         "_________________________________ test_search __________________________________\n\n"
         "    def test_search():\n>       assert search('x') == [1]\nE       assert [] == [1]\n\n"
         "tests/test_a.py:9: AssertionError\n"
         "=========================== short test summary info ============================\n"
         "FAILED tests/test_a.py::test_search - assert [] == [1]\n"
         "========================= 1 failed, 11 passed in 0.52s =========================\n")


@pytest.mark.parametrize("command", [
    "cd /workspace && python3 -m pytest -q -rA .loopsmith/acceptance/test_req_2.py",
    "python -m pytest tests/test_a.py::test_search -v --tb=short",
    "node --test tests/",
    "npm test",
])
def test_a_test_run_through_the_shell_says_what_failed_as_run_tests_does(tmp_path, monkeypatch, command):
    """The acceptance check is run with run_command: its answer began with a plugin's warning and was cut in the
    middle, where the failing assertion was."""
    monkeypatch.setattr(tools, "run_shell", lambda cmd, root, limit: (1, NOISY))
    monkeypatch.setattr(tools.config, "TOOL_OUTPUT_LIMIT", 1500, raising=False)
    out = ToolBox(tmp_path, "builder", ["run_command", "finish"]).execute("run_command", {"command": command})[0]
    assert out.startswith("exit code: 1\n") and "PytestDeprecationWarning" not in out
    assert "E       assert [] == [1]" in out and "1 failed, 11 passed" in out and len(out) < 1700


def test_another_shell_command_keeps_its_start_and_its_end(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "run_shell", lambda cmd, root, limit: (0, "first\n" + "x" * 5000 + "\nlast"))
    monkeypatch.setattr(tools.config, "TOOL_OUTPUT_LIMIT", 1500, raising=False)
    out = ToolBox(tmp_path, "builder", ["run_command", "finish"]).execute("run_command", {"command": "cat big.txt"})[0]
    assert out.startswith("exit code: 0\nfirst") and out.endswith("last") and "chars truncated" in out


def test_what_a_role_adds_to_a_tools_answer_is_part_of_it(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    tb = ToolBox(tmp_path, "builder", ["read_file", "finish"])
    tb.after = lambda name, out: f"\n[{name}]"
    assert tb.execute("read_file", {"path": "a.py"})[0].endswith("x = 1\n[read_file]")
    assert tb.execute("finish", {"summary": "done"}) == ("done\n[finish]", True)


def test_a_second_module_of_an_existing_name_is_refused_once(tmp_path):
    (tmp_path / "src" / "models").mkdir(parents=True)
    (tmp_path / "src" / "models" / "vendor.py").write_text("class Vendor: ...\n")
    tb = box(tmp_path)
    out = tb.t_write_file("src/app/models/vendor.py", "class Vendor: ...\n")
    assert out.startswith("error: not written. src/app/models/vendor.py would be a second module named like "
                          "src/models/vendor.py") and "call write_file for src/app/models/vendor.py again" in out
    assert not (tmp_path / "src/app/models/vendor.py").exists()
    assert tb.t_write_file("src/app/models/vendor.py", "class Vendor: ...\n").startswith("wrote ")  # it is meant
    assert tb.t_write_file("src/models/vendor.py", "class Vendor:\n    x = 1\n").startswith("wrote ")  # no new file
    assert tb.t_write_file("src/app/models/__init__.py", "").startswith("wrote ")
    assert tb.t_write_file("src/app/models/discount.py", "x = 1\n").startswith("wrote ")


def test_a_leaf_models_run_never_creates_a_second_module_of_an_existing_name(tmp_path):
    """The recipe manager's TKT-83: its ticket named recipes/import_service.py, the app's is
    src/app/services/import_service.py. Refused once, the leaf model wrote the second one: 15 lines nothing imports.
    Its own test passed on them, QA passed it, and the ticket was done."""
    (tmp_path / "src" / "app" / "services").mkdir(parents=True)
    (tmp_path / "src" / "app" / "services" / "import_service.py").write_text(BIG)
    tb = box(tmp_path)
    tb.own = {"recipes/import_service.py", "tests/test_units.py"}
    for _ in range(3):  # however often it asks
        out = tb.t_write_file("recipes/import_service.py", "class ImportService: ...\n")
        assert out.startswith("error: not written. recipes/import_service.py would be a second module named like "
                              "src/app/services/import_service.py")
        assert "edit_file" in out and "again" not in out and not (tmp_path / "recipes").exists()
    assert tb.t_write_file("tests/test_units.py", "def test_x(): assert True\n").startswith("wrote ")
    assert tb.t_write_file("src/app/services/unit_service.py", "x = 1\n").startswith("wrote ")  # a new name is free
    assert tb.execute("edit_file", {"path": "src/app/services/import_service.py", "old": BIG[:20],
                                    "new": "import units\n" + BIG[:20]})[0].startswith("edited")


def test_an_acceptance_check_run_by_hand_is_run_as_the_gate_runs_it(tmp_path, monkeypatch):
    """The recipe manager's TKT-132 ran `pytest .loopsmith/acceptance/test_req_4.py` 13 times in two runs, against a
    server left running in its sandbox: 500 each time, whatever it had changed."""
    ran = []
    monkeypatch.setattr(tools, "run_shell", lambda cmd, ws, limit: (ran.append(cmd), (0, "1 passed"))[1])
    monkeypatch.setattr(tools.deps, "command", lambda root: "")
    tb = ToolBox(tmp_path, "builder", ["run_command", "run_checks", "finish"],
                 hooks={"run_checks": lambda: "REQ-4 check: FAIL\nPOST /api/v1/vendors/ -> 500"})
    out = tb.t_run_command("cd /workspace && python -m pytest .loopsmith/acceptance/test_req_4.py -v")
    assert out.startswith(tools.CHECK_BY_HAND) and out.endswith("POST /api/v1/vendors/ -> 500") and not ran
    assert tb.t_run_command("python -m pytest tests/test_vendors.py").startswith("exit code: 0") and len(ran) == 1
    assert tb.t_run_command("cat .loopsmith/acceptance/test_req_4.py").startswith("exit code: 0")  # reading it is fine
    plain = ToolBox(tmp_path, "builder", ["run_command", "finish"])  # no gate to run (not a ticket's run)
    assert plain.t_run_command("python -m pytest .loopsmith/acceptance/test_req_4.py").startswith("exit code: 0")


def test_an_acceptance_check_asked_of_run_tests_is_run_as_the_gate_runs_it(tmp_path):
    """The supervisor on the recipe manager's vendor lane called run_tests with the REQ-4 check as its target: run
    without the app it said "connection refused", and the diagnosis named another cause than the app's own log."""
    asked, ran = [], []
    hooks = {"run_tests": lambda target="": (ran.append(target), "tests: PASS")[1],
             tools.CHECK_NAMED: lambda named: (asked.append(named), "REQ-4 check: FAIL\nno such table: vendors")[1]}
    tb = ToolBox(tmp_path, "reviewer", ["run_tests"], hooks=hooks)
    out, _ = tb.execute("run_tests", {"target": ".loopsmith/acceptance/test_req_4.py"})
    assert out.startswith("(Not run as typed.") and tools.AS_NAMED in out and out.endswith("no such table: vendors")
    assert asked == [".loopsmith/acceptance/test_req_4.py"] and not ran
    assert tb.execute("run_tests", {"target": "tests/test_vendors.py"})[0] == "tests: PASS"
    assert tb.execute("run_tests", {})[0] == "tests: PASS" and ran == ["tests/test_vendors.py", ""]
    plain = ToolBox(tmp_path, "reviewer", ["run_tests"], hooks={"run_tests": hooks["run_tests"]})  # no gate to ask
    assert plain.execute("run_tests", {"target": ".loopsmith/acceptance/test_req_4.py"})[0] == "tests: PASS"
    # the check it names is run, not the ticket's own gate: a repair ticket's gate does not hold that check at all
    asked = []
    named = ToolBox(tmp_path, "builder", ["run_command", "run_checks", "finish"], hooks={
        "run_checks": lambda: "tests: PASS",
        tools.CHECK_NAMED: lambda cmd: (asked.append(cmd), "REQ-2 check: FAIL")[1]})
    out = named.t_run_command("python -m pytest .loopsmith/acceptance/test_req_2.py::test_req_2_1 -v")
    assert out.endswith("REQ-2 check: FAIL") and tools.AS_NAMED in out and "tests: PASS" not in out
    assert asked == ["python -m pytest .loopsmith/acceptance/test_req_2.py::test_req_2_1 -v"]
    named.hooks[tools.CHECK_NAMED] = lambda cmd: ""  # it names no requirement's check: the ticket's gate, as before
    assert named.t_run_command("pytest .loopsmith/acceptance/").endswith("tests: PASS")


def test_new_code_outside_the_source_tree_is_refused_once(tmp_path):
    """The recipe manager's leaves were given recipes/import_service.py while the app is in src/app/."""
    for d in ("api", "db"):
        (tmp_path / "src/app" / d).mkdir(parents=True)
        for n in ("a", "b"):
            (tmp_path / "src/app" / d / f"{n}.py").write_text("x = 1\n")
    tb = box(tmp_path)
    out = tb.t_write_file("recipes/import_service.py", "x = 1\n")
    assert out.startswith("error: not written. recipes/import_service.py would start `recipes/`") and "src/app/" in out
    assert "call write_file for recipes/import_service.py again" in out and not (tmp_path / "recipes").exists()
    assert tb.t_write_file("src/app/services/import_service.py", "x = 1\n").startswith("wrote ")
    assert tb.t_write_file("recipes/import_service.py", "x = 1\n").startswith("wrote ")  # it is meant
    assert tb.t_write_file("static/js/view.js", "x = 1\n").startswith("wrote ")  # no tree of that language yet


def test_a_write_is_told_of_the_route_it_added_that_is_never_reached(tmp_path):
    """The recipe manager's leaves added GET /api/v1/recipes/import below /api/v1/recipes/{recipe_id}: their tests
    got that route's 500 and none of their workers found out why."""
    main = ('@app.get("/recipes/{recipe_id}")\ndef read(recipe_id): ...\n\n\n'
            '@app.get("/recipes/search")\ndef search(): ...\n')
    (tmp_path / "main.py").write_text(main)
    tb = box(tmp_path)
    page = '\n\n@app.get("/recipes/import")\ndef page(): ...\n'
    out = tb.execute("edit_file", {"path": "main.py", "old": "def search(): ...\n",
                                   "new": "def search(): ...\n" + page})[0]
    assert out.startswith("edited main.py\nBUT main.py:9: GET /recipes/import is never reached.")
    assert "above line 1" in out and "/recipes/search is never" not in out  # its own, not what was there before
    out = tb.execute("edit_file", {"path": "main.py", "old": "def page(): ...", "new": "def page(): return 1"})[0]
    assert out == "edited main.py"  # said once a run
    out = tb.execute("write_file", {"path": "other.py", "content": main})[0]
    assert "BUT other.py:5: GET /recipes/search is never reached" in out  # a new file: all of it is the run's
