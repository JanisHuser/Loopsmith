import pytest

from app.workspace import branches, gitview

from ..gitrepo import commit, git, init, story

STORY = branches.feature_branch(1, "add")


@pytest.fixture
def ws(tmp_path):
    init(tmp_path)
    commit(tmp_path, {"app.py": "a\nb\nc\n", "old.txt": "keep me\n" * 5}, "build")
    return tmp_path


def test_branches_list_development_then_the_stories_newest_first(ws):
    branches.ensure_dev(ws)
    for n in (0, 1, 10):
        branches.finish(ws, story(ws, branches.feature_branch(n, f"goal {n}")))
    names = [b["name"] for b in gitview.branches(ws)]
    assert names == ["development", "loopsmith-ai/feature-10/goal-10", "loopsmith-ai/feature-1/goal-1",
                     "loopsmith-ai/feature-0/goal-0", "main"]
    assert [b["name"] for b in gitview.branches(ws) if b["current"]] == ["development"]


def test_log_marks_merges_and_refs(ws):
    branches.ensure_dev(ws)
    story(ws, STORY)
    commit(ws, {"app.py": "a\nB\nc\n"}, "TKT-1")
    branches.finish(ws, STORY)
    rows = gitview.log(ws, "development")
    assert rows[0]["merge"] and "development" in rows[0]["refs"]
    fix = next(r for r in rows if r["subject"] == "TKT-1")
    assert STORY in fix["refs"] and not fix["merge"]
    assert all(isinstance(r["t"], int) and r["t"] > 1_000_000_000 and r["author"] for r in rows)


def test_commit_diff_has_status_counts_and_patch(ws):
    git(ws, "mv", "old.txt", "new.txt")
    commit(ws, {"app.py": "a\nB\nc\nd\n", "added.py": "n\n"}, "change")
    c = gitview.commit(ws, "HEAD")
    files = {f["path"]: f for f in c["files"]}
    assert files["app.py"]["status"] == "M" and (files["app.py"]["add"], files["app.py"]["del"]) == (2, 1)
    assert "+B" in files["app.py"]["patch"]
    assert files["added.py"]["status"] == "A"
    assert files["new.txt"]["status"] == "R" and files["new.txt"]["old_path"] == "old.txt"
    assert (c["add"], c["del"]) == (3, 1)


def test_root_commit_diffs_against_the_empty_tree(ws):
    root = git(ws, "rev-list", "--max-parents=0", "HEAD")
    c = gitview.commit(ws, root)
    assert {f["path"] for f in c["files"]} == {"app.py", "old.txt"} and c["add"] == 8


def test_merge_commit_shows_everything_the_story_brought_in(ws):
    branches.ensure_dev(ws)
    story(ws, STORY)
    commit(ws, {"x.py": "1\n"}, "TKT-1")
    commit(ws, {"y.py": "2\n"}, "TKT-2")
    branches.finish(ws, STORY)
    c = gitview.commit(ws, "development")
    assert c["merge"] and {f["path"] for f in c["files"]} == {"x.py", "y.py"}


def test_large_patches_are_cut(ws, monkeypatch):
    monkeypatch.setattr(gitview, "MAX_FILE_PATCH", 50)
    commit(ws, {"big.txt": "line\n" * 100}, "big")
    f = gitview.commit(ws, "HEAD")["files"][0]
    assert f["truncated"] and len(f["patch"]) == 50 and f["add"] == 100


@pytest.mark.parametrize("ref", ["--output=/tmp/x", "HEAD~1", "main..development", "a b", "", "HEAD@{1}"])
def test_refs_that_are_not_plain_names_are_rejected(ws, ref):
    with pytest.raises(ValueError):
        gitview.resolve(ws, ref)


def test_unknown_ref_is_rejected(ws):
    with pytest.raises(ValueError):
        gitview.log(ws, "nope")


def test_file_history_lists_only_commits_touching_the_file(ws):
    commit(ws, {"other.py": "1\n"}, "other")
    commit(ws, {"app.py": "a\nB\nc\n"}, "change app")
    rows = gitview.log(ws, "HEAD", path="app.py")
    assert [r["subject"] for r in rows] == ["change app", "build"]
    with pytest.raises(ValueError):
        gitview.log(ws, "HEAD", path="../outside.py")
    with pytest.raises(ValueError):
        gitview.log(ws, "HEAD", path="--output=x")


def test_file_at_returns_an_older_version_and_rejects_bad_refs(ws):
    first = git(ws, "rev-parse", "HEAD").strip()
    commit(ws, {"app.py": "changed\n"}, "change")
    assert gitview.file_at(ws, first, "app.py") == "a\nb\nc\n"
    assert gitview.file_at(ws, "HEAD", "app.py") == "changed\n"
    with pytest.raises(ValueError):
        gitview.file_at(ws, "--output=x", "app.py")
    with pytest.raises(ValueError):
        gitview.file_at(ws, "HEAD", "../outside.txt")
