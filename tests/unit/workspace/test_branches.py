import pytest

from app.workspace import branches

from ..gitrepo import commit, git, init


@pytest.fixture
def ws(tmp_path):
    init(tmp_path)
    commit(tmp_path, {"app.py": "x = 1\n"}, "build")
    return tmp_path


def test_ensure_dev_creates_development_at_head(ws):
    head = branches.head(ws)
    branches.ensure_dev(ws)
    assert branches.current_branch(ws) == "development"
    assert branches.head(ws) == head


def test_ensure_dev_merges_work_committed_elsewhere(ws):
    branches.ensure_dev(ws)
    git(ws, "checkout", "-q", "main")
    commit(ws, {"plan.md": "p"}, "replan")
    branches.ensure_dev(ws)
    assert branches.current_branch(ws) == "development"
    assert (ws / "plan.md").exists()


def test_ensure_dev_on_empty_repo_is_a_no_op(tmp_path):
    init(tmp_path)
    branches.ensure_dev(tmp_path)
    assert not branches.exists(tmp_path, "development")


def test_each_fix_is_one_commit_and_the_iteration_merges_into_development(ws):
    branches.ensure_dev(ws)
    dev_before = branches.head(ws)
    assert branches.start_iteration(ws, 1) == "iteration-1"
    assert branches.current_branch(ws) == "iteration-1"

    # fixer A commits twice on its own; squash folds both into one commit
    base = branches.head(ws)
    commit(ws, {"app.py": "x = 2\n"}, "agent wip 1")
    commit(ws, {"b.py": "y\n"}, "agent wip 2")
    branches.squash_since(ws, base)
    git(ws, "commit", "-q", "-m", "fixer:R1")
    # fixer B leaves its changes uncommitted, the caller commits them
    base = branches.head(ws)
    (ws / "c.py").write_text("z\n")
    branches.squash_since(ws, base)
    git(ws, "add", "-A")
    git(ws, "commit", "-q", "-m", "fixer:tests")

    assert git(ws, "log", "--format=%s", f"{dev_before}..iteration-1").splitlines() == ["fixer:tests", "fixer:R1"]

    branches.finish_iteration(ws, 1)
    assert branches.current_branch(ws) == "development"
    assert git(ws, "log", "-1", "--format=%s") == "Merge iteration-1 into development"
    assert (ws / "app.py").read_text() == "x = 2\n" and (ws / "c.py").exists()


def test_empty_iteration_adds_no_merge_commit(ws):
    branches.ensure_dev(ws)
    before = branches.head(ws)
    branches.start_iteration(ws, 2)
    branches.finish_iteration(ws, 2)
    assert branches.head(ws) == before


def test_stopped_iteration_is_merged_when_the_loop_resumes(ws):
    branches.ensure_dev(ws)
    branches.start_iteration(ws, 3)
    commit(ws, {"fix.py": "f\n"}, "fixer:R2")
    branches.ensure_dev(ws)  # the next start of the loop
    assert branches.current_branch(ws) == "development"
    assert (ws / "fix.py").exists()


def test_start_iteration_resets_a_leftover_branch(ws):
    branches.ensure_dev(ws)
    branches.start_iteration(ws, 1)
    commit(ws, {"old.py": "o\n"}, "stale")
    git(ws, "checkout", "-q", "development")
    branches.start_iteration(ws, 1)
    assert branches.head(ws) == git(ws, "rev-parse", "development")
