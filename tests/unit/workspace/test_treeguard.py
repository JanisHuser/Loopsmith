from app.workspace import treeguard
from app.workspace.treeguard import Change
from tests.unit.gitrepo import commit, git, init

CODE = "".join(f"def f{i}():\n    return {i}\n\n\n" for i in range(20))


def test_changes_between_two_snapshots_and_back_again(tmp_path):
    ws = init(tmp_path)
    commit(ws, {"a.py": CODE, "b.py": "b = 1\n", "gone.py": "g = 1\n", ".gitignore": "*.log\n"}, "start")
    (ws / "b.py").write_text("b = 2\n")  # uncommitted work is part of the snapshot
    status = git(ws, "status", "--porcelain")
    before = treeguard.snapshot(ws)
    assert git(ws, "status", "--porcelain") == status  # the real index is untouched
    (ws / "pkg").mkdir()
    (ws / "a.py").rename(ws / "pkg" / "a.py")
    (ws / "b.py").write_text("b = 3\n")
    (ws / "gone.py").unlink()
    (ws / "new [1].py").write_text("n = 1\n")
    (ws / "x.log").write_text("ignored\n")
    found = treeguard.changes(ws, before, treeguard.snapshot(ws))
    assert set(found) == {Change("R", "pkg/a.py", "a.py"), Change("M", "b.py"), Change("D", "gone.py"),
                          Change("A", "new [1].py")}
    treeguard.restore(ws, before, set().union(*(c.paths for c in found)))
    assert treeguard.snapshot(ws) == before
    assert (ws / "b.py").read_text() == "b = 2\n" and not (ws / "new [1].py").exists()


def test_loopsmiths_files_and_the_users_notes_are_not_seen(tmp_path):
    ws = init(tmp_path)
    commit(ws, {"a.py": "a = 1\n", "docs/notes/n.md": "x\n"}, "start")
    before = treeguard.snapshot(ws)
    for rel in (".loopsmith/plan.json", "docs/notes/n.md", "docs/mockups/m.html", "web/node_modules/m/index.js"):
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text("new\n")
    assert treeguard.snapshot(ws) == before


def test_a_folder_that_is_no_repository_has_no_snapshot(tmp_path):
    assert treeguard.snapshot(tmp_path) == "" and treeguard.changes(tmp_path, "", "") == []
    assert treeguard.read(tmp_path, "", "a.py") is None


def test_a_repository_without_commits_works(tmp_path):
    ws = init(tmp_path)
    (ws / "a.py").write_text("a = 1\n")
    assert treeguard.read(ws, treeguard.snapshot(ws), "a.py") == "a = 1\n"


def test_the_share_of_words_that_are_gone():
    assert treeguard.lost_share("x = {'a':1}", 'x = {\n    "a": 1,\n}') == 0  # formatting
    assert treeguard.lost_share("a b c d", "a") == 0.75


def test_the_code_state_changes_with_the_code_only(tmp_path):
    ws = init(tmp_path)
    commit(ws, {"a.py": "a = 1\n", "recipes.db": "1", "data/x.sqlite3": "1", ".loopsmith/tickets.json": "[]"}, "start")
    before = treeguard.code_state(ws)
    commit(ws, {"recipes.db": "2", "data/x.sqlite3": "2", ".loopsmith/tickets.json": "[1]"}, "a run, bookkeeping")
    assert before and treeguard.code_state(ws) == before
    (ws / "a.py").write_text("a = 2\n")  # not committed yet
    assert treeguard.code_state(ws) != before


def test_no_repository_has_no_code_state(tmp_path):
    assert treeguard.code_state(tmp_path) == ""


def test_a_code_state_of_some_files_ignores_the_others(tmp_path):
    ws = init(tmp_path)
    commit(ws, {"meal.py": "m = 1\n", "recipe.py": "r = 1\n", "gone.py": "g = 1\n"}, "start")
    mine = treeguard.code_state(ws, {"meal.py", "gone.py"})
    assert mine and mine != treeguard.code_state(ws) != treeguard.code_state(ws, {"meal.py"})
    commit(ws, {"recipe.py": "r = 2\n", "new.py": "n = 1\n"}, "another feature's work arrives")
    assert treeguard.code_state(ws, {"gone.py", "meal.py"}) == mine
    (ws / "gone.py").unlink()
    assert treeguard.code_state(ws, {"meal.py", "gone.py"}) != mine
    (ws / "gone.py").write_text("g = 1\n")
    (ws / "meal.py").write_text("m = 2\n")
    assert treeguard.code_state(ws, {"meal.py", "gone.py"}) != mine
