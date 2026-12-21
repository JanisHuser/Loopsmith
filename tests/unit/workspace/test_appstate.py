from app.workspace import appstate

from ..gitrepo import git, init


def repo(tmp_path):
    init(tmp_path)
    (tmp_path / ".gitignore").write_text("*.db\n*.db-journal\n*.sqlite3\nnode_modules/\n.env\n*.log\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    (tmp_path / "seed.db").write_text("committed")
    git(tmp_path, "add", "-A")
    git(tmp_path, "add", "-f", "seed.db")
    git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def test_the_database_files_git_ignores_are_removed_and_nothing_else(tmp_path):
    """The recipe manager's vendor bug passed in its own clone on the tables an earlier run had left in recipes.db."""
    ws = repo(tmp_path)
    (ws / "data").mkdir()
    (ws / "node_modules" / "pkg").mkdir(parents=True)
    for f in ("recipes.db", "recipes.db-journal", "data/cache.sqlite3", "node_modules/pkg/index.db", ".env", "app.log",
              "notes.txt"):
        (ws / f).write_text("x")
    assert appstate.files(ws) == ["data/cache.sqlite3", "recipes.db", "recipes.db-journal"]
    assert appstate.clear(ws) == ["data/cache.sqlite3", "recipes.db", "recipes.db-journal"]
    left = sorted(f for p in ws.rglob("*") if p.is_file() and not (f := str(p.relative_to(ws))).startswith(".git/"))
    assert left == [".env", ".gitignore", "app.log", "app.py", "node_modules/pkg/index.db", "notes.txt", "seed.db"]
    assert appstate.clear(ws) == []


def test_a_folder_that_is_no_repository_has_none(tmp_path):
    (tmp_path / "recipes.db").write_text("x")
    assert appstate.files(tmp_path) == [] and (tmp_path / "recipes.db").exists()
