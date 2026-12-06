from app.agents.tools import SHRINK_MIN_LINES, ToolBox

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


def test_growing_or_trimming_a_module_is_fine(tmp_path):
    (tmp_path / "mod.py").write_text(BIG)
    tb = box(tmp_path)
    grown = tb.execute("write_file", {"path": "mod.py", "content": BIG + "def g():\n    return 0\n"})[0]
    trimmed = tb.execute("edit_file", {"path": "mod.py", "old": "def f0():\n    return 0\n\n", "new": ""})[0]
    assert grown.startswith("wrote") and trimmed == "edited mod.py"


def test_new_and_small_files_can_be_overwritten(tmp_path):
    tb = box(tmp_path)
    assert tb.execute("write_file", {"path": "new.py", "content": BIG})[0].startswith("wrote")
    (tmp_path / "small.py").write_text("x = 1\n" * (SHRINK_MIN_LINES - 1))
    assert tb.execute("write_file", {"path": "small.py", "content": "x = 2\n"})[0].startswith("wrote")


def test_the_verifier_is_not_limited(tmp_path):
    acc = tmp_path / ".loopsmith" / "acceptance"
    acc.mkdir(parents=True)
    (acc / "test_req.py").write_text(BIG)
    out, _ = box(tmp_path, "verifier").execute("write_file", {"path": ".loopsmith/acceptance/test_req.py",
                                                              "content": "def test(): pass\n"})
    assert out.startswith("wrote")
