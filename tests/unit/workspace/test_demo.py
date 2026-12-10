import pytest

from app.core import store
from app.workspace import branches, clones, demo, sandbox

from ..gitrepo import git

BRANCH = "loopsmith-ai/feature-1/login"


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("demoed", "test")["id"]
    branches.ensure_dev(store.main_workspace(pid))
    return pid


def commit(ws, name, text, msg):
    (ws / name).write_text(text)
    git(ws, "add", "-A")
    git(ws, "commit", "-qm", msg)


def test_the_demo_is_a_checkout_of_its_own_with_the_latest_verified_code(project):
    main = store.main_workspace(project)
    commit(main, "app.py", "v1\n", "verified work")
    now = demo.prepare(project)
    ws = demo.path(project)
    assert demo.ready(project) and ws != main and (ws / "app.py").read_text() == "v1\n"
    assert now["source"] == "main" and now["subject"] == "verified work"
    assert store.load(project)["demo"]["commit"] == now["commit"]
    assert sandbox.key_for(ws) == (project, sandbox.DEMO)
    assert sandbox.subpath(project, sandbox.DEMO) == f"projects/{project}/demo/workspace"


def test_copy_into_my_demo_takes_a_features_work_in_progress_and_back(project):
    main = store.main_workspace(project)
    commit(main, "app.py", "v1\n", "verified")
    clone = clones.ensure(project, "F1", BRANCH)
    commit(clone, "app.py", "v2 wip\n", "work in progress")
    demo.prepare(project, "F1")
    ws = demo.path(project)
    assert (ws / "app.py").read_text() == "v2 wip\n"
    (ws / "scratch.txt").write_text("the user's mess")
    assert demo.prepare(project, demo.MAIN)["source"] == "main"
    assert (ws / "app.py").read_text() == "v1\n" and not (ws / "scratch.txt").exists()
    assert branches.current_branch(main) == "development"  # the demo never moves main


def test_a_feature_without_a_clone_has_nothing_to_copy(project):
    with pytest.raises(ValueError, match="F3"):
        demo.prepare(project, "F3")
