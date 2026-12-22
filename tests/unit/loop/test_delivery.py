import pytest

from app.core import store
from app.loop import delivery
from app.workspace import branches, clones, github

from ..gitrepo import commit, git


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("delivered", "test")["id"]


@pytest.fixture
def pushes(monkeypatch):
    out = []
    monkeypatch.setattr(github, "push", lambda ws, branch, src="HEAD": out.append((branch, src)) or (0, "ok"))
    return out


def remote(pid, auto_push=True):
    p = store.load(pid)
    p["repo"].update(url="https://example.invalid/x.git", auto_push=auto_push)
    store.save(p)


def test_commits_are_never_pushed_on_their_own(project, pushes):
    remote(project)
    (store.workspace(project) / "a.txt").write_text("a")
    store.git_commit(project, "work")
    assert pushes == []


def test_nothing_is_delivered_without_a_remote_or_with_auto_push_off(project, pushes):
    branches.ensure_dev(store.workspace(project))
    assert delivery.deliver(project, "Feature F1") is False
    remote(project, auto_push=False)
    assert delivery.deliver(project, "Feature F1") is False and pushes == []


def test_ending_a_feature_merges_it_into_development_and_pushes_development(project, pushes):
    remote(project)
    ws, story = store.workspace(project), branches.feature_branch(1, "login")
    (clones.ensure(project, "F1", story) / "login.py").write_text("x")
    with store.in_feature(project, "F1"):
        delivery.end_feature(project, story, "Feature F1 done")
    assert not clones.exists(project, "F1")
    assert branches.current_branch(ws) == "development"
    assert "login.py" in git(ws, "ls-tree", "--name-only", "development").split()
    assert pushes == [("main", "development")]
    texts = [e["text"] for e in store.read_events(project, 0)[0]]
    assert "Feature F1 done: merged loopsmith-ai/feature-1/login into development" in texts
    assert "Feature F1 done: pushed development to main on the remote" in texts


def test_a_failed_push_is_reported(project, monkeypatch):
    remote(project)
    branches.ensure_dev(store.workspace(project))
    warned = []
    monkeypatch.setattr(github, "push", lambda *a, **k: (1, "rejected"))
    monkeypatch.setattr(store, "emit", lambda pid, kind, text, **kw: warned.append((kind, text)))
    assert delivery.deliver(project, "Feature F1") is False
    assert warned == [("warn", "Feature F1: git push of development failed: rejected")]


def test_what_others_pushed_is_in_development_before_the_next_story(project, tmp_path):
    ws, other = store.workspace(project), tmp_path / "remote"
    branches.ensure_dev(ws)
    git(tmp_path, "clone", "-q", "--bare", str(ws), str(other))
    git(ws, "remote", "add", "origin", str(other))
    store.mutate(project, lambda p: p["repo"].update(url=str(other), branch="work", base="main"))
    assert delivery.take_in(project) == ""  # `work` is not there yet, and `main` says nothing new
    colleague = tmp_path / "colleague"
    git(tmp_path, "clone", "-q", "-b", "main", str(other), str(colleague))
    git(colleague, "config", "user.email", "c@localhost")
    git(colleague, "config", "user.name", "C")
    commit(colleague, {"fix.py": "x = 1\n"}, "a fix")
    git(colleague, "push", "-q", "origin", "main")
    (ws / "ours.py").write_text("y = 2\n")
    assert delivery.take_in(project) == "main"
    assert (ws / "fix.py").exists() and (ws / "ours.py").exists() and branches.current_branch(ws) == "development"
    assert delivery.take_in(project) == ""


def test_without_a_remote_nothing_is_taken_in(project):
    assert delivery.take_in(project) == ""
