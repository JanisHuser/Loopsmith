import pytest

from app.core import store
from app.workspace import branches, clones, demo, leases, sandbox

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


@pytest.fixture
def boxes(monkeypatch):
    """Sandboxes on, with sandbox.reset / app_start recorded instead of run."""
    calls: list[tuple] = []
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "reset", lambda pid, sid="", images=False, profiles=(): calls.append(
        ("reset", sid, profiles)))
    monkeypatch.setattr(sandbox, "app_start", lambda pid, cmd, url="", ready="", wait=300, box="": calls.append(
        ("start", box, cmd, (demo.path(pid) / "app.py").read_text())))
    return calls


def test_every_start_app_is_a_new_instance_with_the_code_fresh_from_its_source(project, boxes):
    main = store.main_workspace(project)
    commit(main, "app.py", "v1\n", "verified")
    now = demo.start_app(project, "python app.py")
    assert now["source"] == "main"
    assert boxes == [("reset", sandbox.DEMO, ("dev",)), ("start", sandbox.DEMO, "python app.py", "v1\n")]
    commit(main, "app.py", "v2\n", "more verified work")
    (demo.path(project) / "left.txt").write_text("from the last run")
    boxes.clear()
    demo.start_app(project, "python app.py")
    assert boxes[0][0] == "reset" and boxes[1][3] == "v2\n"  # a new sandbox, the latest code
    assert not (demo.path(project) / "left.txt").exists()


def test_start_app_keeps_the_demos_source_until_its_clone_is_gone(project, boxes):
    main = store.main_workspace(project)
    commit(main, "app.py", "v1\n", "verified")
    clone = clones.ensure(project, "F1", BRANCH)
    commit(clone, "app.py", "wip\n", "work in progress")
    assert demo.start_app(project, "run", src="F1")["source"] == "F1"
    assert demo.start_app(project, "run")["source"] == "F1" and boxes[-1][3] == "wip\n"
    clones.close(project, "F1")
    assert demo.source(project) == demo.MAIN
    assert demo.start_app(project, "run")["source"] == "main" and boxes[-1][3] == "v1\n"


def test_stop_app_removes_the_demo_sandbox(project, boxes):
    demo.stop_app(project)
    assert boxes == [("reset", sandbox.DEMO, ("dev",))]


@pytest.mark.parametrize("url,expected", [
    ("http://localhost:8000/", (8000, "/")),
    ("http://0.0.0.0:3000/app?x=1", (3000, "/app?x=1")),
    ("http://localhost", (80, "/")),
    ("", None), ("https://localhost:8443/", None), ("http://example.com/", None), ("http://localhost:nope/", None),
])
def test_the_web_ui_is_the_url_inside_the_sandbox_the_app_was_started_with(url, expected):
    assert demo.web_target(url) == expected


def test_start_app_remembers_the_url_for_the_web_ui(project, boxes):
    commit(store.main_workspace(project), "app.py", "v1\n", "verified")
    demo.start_app(project, "python app.py", "http://localhost:8000/")
    assert store.load(project)["demo"]["url"] == "http://localhost:8000/"


def test_a_console_command_is_recorded_as_yours_with_its_output(project, monkeypatch):
    leases._boxes.clear()
    monkeypatch.setattr(sandbox, "run_in_running", lambda pid, cmd, timeout, sid: (0, "\x1b[1mhi\x1b[0m\n"))
    assert demo.run_command(project, "echo hi")[0] == 0
    (e,) = leases.transcript(sandbox.name(project, sandbox.DEMO))
    assert (e["by"], e["cmd"], e["exit"], e["out"]) == ("you", "echo hi", 0, "hi\n")
    (row,) = leases.snapshot(project)
    assert not row["holders"] and "out" not in row["history"][0]  # the page polls the snapshot: no outputs in it
    leases._boxes.clear()
