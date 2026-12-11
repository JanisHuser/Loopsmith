from app.agents.tools import (EDIT_MAX_CHANGED, REWRITE_MIN_LINES, REWRITE_SHARE, SHRINK_MIN_LINES, ToolBox,
                             changed_lines)

BIG = "".join(f"def f{i}():\n    return {i}\n\n" for i in range(SHRINK_MIN_LINES))


def box(tmp_path, mode="builder"):
    return ToolBox(tmp_path, mode, ["write_file", "edit_file"])


def test_builder_cannot_replace_an_existing_module_with_a_stub(tmp_path):
    (tmp_path / "mod.py").write_text(BIG)
    out, done = box(tmp_path).execute("write_file", {"path": "mod.py", "content": "class Stub:\n    pass\n"})
    assert out.startswith("error: refused") and "edit_file" in out and not done
    assert (tmp_path / "mod.py").read_text() == BIG


def test_builder_cannot_gut_a_module_with_one_edit(tmp_path):
    (tmp_path / "mod.py").write_text(BIG)
    out, _ = box(tmp_path).execute("edit_file", {"path": "mod.py", "old": BIG[20:], "new": ""})
    assert out.startswith("error: refused")
    assert (tmp_path / "mod.py").read_text() == BIG


def test_a_worker_never_writes_an_existing_module_again_as_a_whole(tmp_path):
    (tmp_path / "mod.py").write_text(BIG)
    tb = box(tmp_path)
    out = tb.execute("write_file", {"path": "mod.py", "content": BIG + "def g():\n    return 0\n"})[0]
    assert out.startswith("error: refused, mod.py already exists") and "edit_file" in out
    assert (tmp_path / "mod.py").read_text() == BIG


def test_inserting_and_updating_with_small_edits_is_fine(tmp_path):
    (tmp_path / "mod.py").write_text(BIG)
    tb = box(tmp_path)
    inserted = tb.execute("edit_file", {"path": "mod.py", "old": "def f0():\n",
                                        "new": "def g():\n    return 0\n\n\ndef f0():\n"})[0]
    trimmed = tb.execute("edit_file", {"path": "mod.py", "old": "def f1():\n    return 1\n\n", "new": ""})[0]
    assert inserted == trimmed == "edited mod.py" and "def g()" in (tmp_path / "mod.py").read_text()


def test_one_edit_may_not_replace_most_of_a_module(tmp_path):
    (tmp_path / "mod.py").write_text(BIG)
    out = box(tmp_path).execute("edit_file", {"path": "mod.py", "old": BIG[:-10], "new": BIG[:-10] + "# x\n"})[0]
    assert out.startswith("error: refused, this edit replaces") and (tmp_path / "mod.py").read_text() == BIG


def test_new_and_small_files_can_be_written(tmp_path):
    tb = box(tmp_path)
    assert tb.execute("write_file", {"path": "new.py", "content": BIG})[0].startswith("wrote")
    (tmp_path / "small.py").write_text("x = 1\n" * (REWRITE_MIN_LINES - 1))
    assert tb.execute("write_file", {"path": "small.py", "content": "x = 2\n"})[0].startswith("wrote")


def test_the_verifier_is_not_limited(tmp_path):
    acc = tmp_path / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True)
    (acc / "test_req.py").write_text(BIG)
    out, _ = box(tmp_path, "verifier").execute("write_file", {"path": ".loopsmith/acceptance/test_req.py",
                                                              "content": "def test(): pass\n"})
    assert out.startswith("wrote")


def test_changed_lines_counts_only_existing_lines_that_change_or_go():
    old = "a\nb\nc\n"
    assert changed_lines(old, "a\nnew\nb\nc\n") == 0  # an insertion next to an anchor
    assert changed_lines(old, "a\nB\nc\n") == 1
    assert changed_lines(old, "a\n") == 2


def test_one_edit_may_not_change_more_than_a_few_dozen_lines(tmp_path):
    body = "".join(f"x{i} = {i}\n" for i in range(EDIT_MAX_CHANGED * 4))
    (tmp_path / "mod.py").write_text(body)
    chunk = "".join(f"x{i} = {i}\n" for i in range(EDIT_MAX_CHANGED + 1))
    out = box(tmp_path).execute("edit_file", {"path": "mod.py", "old": chunk, "new": chunk.replace(" = ", " = -")})[0]
    assert out.startswith(f"error: refused, this edit changes {EDIT_MAX_CHANGED + 1} existing lines")
    assert (tmp_path / "mod.py").read_text() == body


def test_a_large_insertion_is_not_a_large_change(tmp_path):
    (tmp_path / "mod.py").write_text(BIG)
    added = "".join(f"def g{i}():\n    return {i}\n\n" for i in range(EDIT_MAX_CHANGED))
    out = box(tmp_path).execute("edit_file", {"path": "mod.py", "old": "def f0():\n", "new": added + "def f0():\n"})[0]
    assert out == "edited mod.py"


def test_a_run_may_not_rewrite_a_file_in_many_small_edits(tmp_path):
    n = 40
    (tmp_path / "mod.py").write_text("".join(f"x{i} = {i}\n" for i in range(n)))
    tb = box(tmp_path)
    outs = [tb.execute("edit_file", {"path": "mod.py", "old": f"x{i} = {i}\n", "new": f"x{i} = -{i}\n"})[0]
            for i in range(n)]
    allowed = int(n * REWRITE_SHARE)
    assert outs[:allowed] == ["edited mod.py"] * allowed
    assert outs[allowed].startswith("error: refused, your edits would change") and "small steps" in outs[allowed]
    fresh = box(tmp_path).execute("edit_file", {"path": "mod.py", "old": f"x{n - 1} = {n - 1}\n", "new": "y = 0\n"})
    assert fresh[0] == "edited mod.py"  # the budget is per run


def test_small_existing_files_may_still_be_written_whole_but_not_ten_lines(tmp_path):
    (tmp_path / "cfg.py").write_text("x = 1\n" * REWRITE_MIN_LINES)
    out = box(tmp_path).execute("write_file", {"path": "cfg.py", "content": "x = 2\n"})[0]
    assert out.startswith("error: refused, cfg.py already exists")


def test_writable_limits_writes_to_the_listed_files_in_any_mode(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    tb = ToolBox(tmp_path, "merger", ["write_file", "edit_file"], writable={"a.py"})
    assert tb.execute("edit_file", {"path": "a.py", "old": "1", "new": "2"})[0] == "edited a.py"
    out, _ = tb.execute("write_file", {"path": "b.py", "content": "y\n"})
    assert out.startswith("error: not allowed: b.py") and "a.py" in out and not (tmp_path / "b.py").exists()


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


def test_a_refused_finish_is_not_terminal_and_a_passed_one_reports_what_was_verified(tmp_path):
    tb = ToolBox(tmp_path, "builder", ["finish"])
    answers = [(False, "error: finish refused: REQ-2 check: FAIL"), (True, "REQ-2 check: PASS")]
    tb.finish_gate = lambda: answers.pop(0)
    out, done = tb.execute("finish", {"summary": "done", "test_results": "all green"})
    assert (out, done) == ("error: finish refused: REQ-2 check: FAIL", False) and tb.report == {}
    out, done = tb.execute("finish", {"summary": "done", "test_results": "all green"})
    assert (out, done) == ("done", True)
    assert tb.report["test_results"] == "all green\nVerified before QA (finish gate):\nREQ-2 check: PASS"
