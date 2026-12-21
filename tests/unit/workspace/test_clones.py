import threading

import pytest

from app.core import store
from app.workspace import branches, clones

from ..gitrepo import git

BRANCH = "loopsmith-ai/feature-1/login"


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("cloned", "test")["id"]
    branches.ensure_dev(store.main_workspace(pid))
    return pid


def files(ws, ref):
    return git(ws, "ls-tree", "-r", "--name-only", ref).split()


def test_a_feature_gets_its_own_clone_on_its_branch_off_development(project):
    main = store.main_workspace(project)
    clone = clones.ensure(project, "F1", BRANCH)
    assert clone == clones.path(project, "F1") and clones.exists(project, "F1")
    assert branches.current_branch(clone) == BRANCH and branches.current_branch(main) == "development"
    assert branches.exists(main, BRANCH) and branches.base_of(main, BRANCH) == "development"
    assert git(clone, "remote") == clones.REMOTE and git(clone, "config", "user.name") == "Loopsmith"
    (clone / "half.txt").write_text("x")  # a stopped feature: the next run continues in the same clone
    assert clones.ensure(project, "F1", BRANCH) == clone and (clone / "half.txt").exists()


def test_inside_the_lane_the_project_works_in_the_clone_and_chats_stay_in_main(project):
    clones.ensure(project, "F1", BRANCH)
    main = store.main_workspace(project)
    with store.in_feature(project, "F1"):
        assert store.workspace(project) == clones.path(project, "F1") and store.lane(project) == "F1"
        assert store.lane("other") == "" and store.workspace("other") == store.main_workspace("other")
        with store.on_main(project):
            assert store.workspace(project) == main
        s = store.create_session(project, "ask")
        assert (main / ".loopsmith" / "sessions" / f"{s['id']}.json").exists()
        (store.workspace(project) / "login.py").write_text("x")
        store.git_commit(project, "TKT-1: login")
    assert store.workspace(project) == main and store.lane(project) == ""
    assert "login.py" in files(clones.path(project, "F1"), BRANCH) and not (main / "login.py").exists()


def test_collect_merges_the_feature_into_development_and_close_throws_the_clone_away(project):
    clone = clones.ensure(project, "F1", BRANCH)
    (clone / "login.py").write_text("x")
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "TKT-1")
    assert clones.collect(project, "F1", BRANCH) is True
    main = store.main_workspace(project)
    assert "login.py" in files(main, "development") and branches.current_branch(main) == "development"
    assert clones.collect(project, "F1", BRANCH) is False  # nothing new
    clones.close(project, "F1")
    assert not clones.exists(project, "F1") and not store.feature_dir(project, "F1").exists()


def test_refresh_brings_features_finished_meanwhile_into_the_clone(project):
    one, two = clones.ensure(project, "F1", BRANCH), clones.ensure(project, "F2", "loopsmith-ai/feature-2/x")
    (one / "a.txt").write_text("a")
    git(one, "add", "-A")
    git(one, "commit", "-q", "-m", "F1 work")
    clones.collect(project, "F1", BRANCH)
    assert not (two / "a.txt").exists()
    assert clones.refresh(project, "F2") is True and (two / "a.txt").exists()
    assert clones.refresh(project, "F2") is False


def test_checks_are_the_locked_ones_whatever_a_sandbox_did_to_them(project):
    main = store.main_workspace(project)
    (main / clones.CHECKS / "req_1.sh").write_text("exit 0  # locked\n")
    clones.publish_checks(project, "acceptance checks")  # the Verifier wrote it in main
    assert (clones.checks_dir(project) / "req_1.sh").exists()
    clone = clones.ensure(project, "F1", BRANCH)
    (clone / clones.CHECKS / "req_1.sh").write_text("exit 0  # weakened\n")
    (clone / clones.CHECKS / "extra.sh").write_text("exit 0\n")
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "a command in the sandbox committed it")
    with store.in_feature(project, "F1"):
        assert clones.sync_checks(project) is True
        assert (clone / clones.CHECKS / "req_1.sh").read_text() == "exit 0  # locked\n"
        assert not (clone / clones.CHECKS / "extra.sh").exists()
        assert clones.sync_checks(project) is False
        (clone / clones.CHECKS / "req_2.sh").write_text("exit 0  # the Verifier's new check\n")
        clones.publish_checks(project, "acceptance checks F1")
    assert (main / clones.CHECKS / "req_2.sh").exists() and (clones.checks_dir(project) / "req_2.sh").exists()
    assert "acceptance checks F1" in git(main, "log", "-1", "--format=%s")
    (main / clones.CHECKS / "req_2.sh").write_text("exit 0  # weakened in main\n")  # e.g. a chat's command
    assert clones.sync_checks(project) is True  # main is restored too
    assert "Verifier" in (main / clones.CHECKS / "req_2.sh").read_text()


def test_a_tampered_check_committed_in_a_clone_never_reaches_development(project):
    main = store.main_workspace(project)
    (main / clones.CHECKS / "req_1.sh").write_text("exit 1  # locked\n")
    clones.publish_checks(project, "acceptance checks")
    clone = clones.ensure(project, "F1", BRANCH)
    (clone / clones.CHECKS / "req_1.sh").write_text("exit 0  # weakened\n")
    git(clone, "add", "-A")
    git(clone, "commit", "-q", "-m", "weaken")
    clones.collect(project, "F1", BRANCH)
    assert git(main, "show", "development:.loopsmith/acceptance/req_1.sh") == "exit 1  # locked"


def test_a_bad_feature_id_is_refused(project):
    with pytest.raises(ValueError, match="bad feature id"):
        store.feature_dir(project, "../x")


def test_mutate_keeps_every_change_of_features_running_side_by_side(project):
    def bump(n):
        for _ in range(n):
            store.mutate(project, lambda p: p.update(counter=p.get("counter", 0) + 1))

    threads = [threading.Thread(target=bump, args=(10,)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert store.load(project)["counter"] == 40


def test_a_clone_runs_its_commands_in_the_features_own_sandbox(project, monkeypatch):
    from app.workspace import sandbox, shell
    ran, removed = [], []
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "run", lambda pid, cmd, timeout, sid="": ran.append((pid, sid, cmd)) or (0, ""))
    monkeypatch.setattr(sandbox, "reset", lambda pid, sid="": removed.append((pid, sid)))
    clone = clones.ensure(project, "F1", BRANCH)
    shell.run_shell("pytest", clone, 10)
    shell.run_shell("ls", store.main_workspace(project), 10)
    assert ran == [(project, "F1", "pytest"), (project, "", "ls")]
    assert sandbox.name(project, "F1") == f"loopsmith-sbx-{project}-f1"
    assert sandbox.key_for(store.feature_dir(project, "F1")) is None  # only the clone itself is a workspace
    clones.close(project, "F1")
    assert removed == [(project, "F1")]


def test_a_sandbox_mounts_only_its_workspace_read_write(monkeypatch):
    from app.workspace import sandbox
    monkeypatch.setattr(sandbox, "DATA_VOLUME", "loopsmith-data")
    (m,) = sandbox._mounts("p", "F2")
    assert m["target"] == "/workspace" and m["subpath"] == "projects/p/features/F2/workspace"
    assert not m.get("read_only")


def test_the_code_tab_can_show_main_or_a_features_clone_while_it_exists(project):
    main = store.main_workspace(project)
    features = [{"id": "F1", "goal": "Login", "status": "active"}, {"id": "F2", "goal": "Later", "status": "planned"}]
    store.mutate(project, lambda p: p.update(plan={"contract": "", "features": features}))
    assert clones.code_workspace(project) == main and clones.code_workspace(project, "main") == main
    with pytest.raises(FileNotFoundError):
        clones.code_workspace(project, "F1")  # no clone yet
    assert [w["id"] for w in clones.listing(project)] == ["main"]
    clone = clones.ensure(project, "F1", BRANCH)
    assert clones.code_workspace(project, "F1") == clone
    ws = clones.listing(project)
    assert [w["id"] for w in ws] == ["main", "F1"]  # F2 has no clone
    assert ws[1] == {"id": "F1", "label": "F1 · Login", "branch": BRANCH, "feature": True,
                     "base": f"{clones.REMOTE}/development", "status": "active"}
    clones.close(project, "F1")
    assert [w["id"] for w in clones.listing(project)] == ["main"]


def test_lanes_that_write_checks_side_by_side_keep_each_other_s(project):
    """A publish used to copy the lane's whole folder over the locked copy: the check another lane had published in
    the meantime was gone again, its command kept and its file nowhere."""
    main = store.main_workspace(project)
    for name in ("req_1.test.mjs", "req_2.test.mjs"):
        (main / clones.CHECKS / name).write_text("// old\n")
    clones.publish_checks(project, "acceptance checks")
    one, two = clones.ensure(project, "F1", BRANCH), clones.ensure(project, "F2", "loopsmith-ai/feature-2/x")
    for sid in ("F1", "F2"):
        with store.in_feature(project, sid):
            clones.sync_checks(project)
    (one / clones.CHECKS / "test_req_1.py").write_text("def test_REQ_1_1():\n    assert False\n")
    (one / clones.CHECKS / "req_1.test.mjs").unlink()  # its Verifier wrote the check again, for pytest
    (two / clones.CHECKS / "test_req_2.py").write_text("def test_REQ_2_1():\n    assert False\n")
    with store.in_feature(project, "F1"):
        clones.publish_checks(project, "acceptance checks")
    with store.in_feature(project, "F2"):
        clones.publish_checks(project, "acceptance checks")  # F2 never saw what F1 wrote
        (two / clones.CHECKS / "test_req_2.py").write_text("def test_REQ_2_1():\n    assert 1 == 2\n")
    with store.in_feature(project, "F1"):
        (one / clones.CHECKS / "test_req_3.py").write_text("def test_REQ_3_1():\n    assert False\n")
        clones.publish_checks(project, "dispute review")
    with store.in_feature(project, "F2"):
        clones.publish_checks(project, "dispute review")  # again without a sync: only what changed since its last
    for folder in (clones.checks_dir(project), main / clones.CHECKS):
        names = {f.name for f in folder.iterdir()}
        assert {"req_2.test.mjs", "test_req_1.py", "test_req_2.py", "test_req_3.py"} <= names, folder
        assert "req_1.test.mjs" not in names  # what a Verifier deleted stays deleted
        assert "1 == 2" in (folder / "test_req_2.py").read_text()
    assert f"{clones.CHECKS}/test_req_1.py" in files(main, "development")
    assert "dispute review" in git(main, "log", "-1", "--format=%s")
    with store.in_feature(project, "F1"):
        assert clones.sync_checks(project) is True and (one / clones.CHECKS / "test_req_2.py").exists()
        assert clones.sync_checks(project) is False


def test_what_nobody_published_is_gone_with_the_next_sync(project):
    main = store.main_workspace(project)
    (main / clones.CHECKS / "req_1.sh").write_text("exit 1\n")
    clones.publish_checks(project, "acceptance checks")
    (main / clones.CHECKS / "req_2.sh").write_text("exit 1  # written, never published\n")
    assert clones.sync_checks(project) is True and not (main / clones.CHECKS / "req_2.sh").exists()
    (main / clones.CHECKS / "req_2.sh").write_text("exit 1\n")
    clones.publish_checks(project, "acceptance checks")
    assert clones.sync_checks(project) is False and (main / clones.CHECKS / "req_2.sh").exists()


def test_what_a_test_run_leaves_behind_is_no_check(tmp_path):
    """The recipe manager's authoritative checks had __pycache__/ in them: published to every lane, and every run
    of a check changed the mark that says whether the checks changed."""
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "test_req_1.cpython-312.pyc").write_bytes(b"\x00")
    (tmp_path / ".pytest_cache" / "v").mkdir(parents=True)
    (tmp_path / ".pytest_cache" / "v" / "lastfailed").write_text("{}")
    (tmp_path / "stray.pyc").write_bytes(b"\x00")
    (tmp_path / "test_req_1.py").write_text("def test_REQ_1_1(): assert f()\n")
    (tmp_path / "helpers").mkdir()
    (tmp_path / "helpers" / "data.json").write_text("{}")
    assert sorted(clones._tree(tmp_path)) == ["helpers/data.json", "test_req_1.py"]


def test_a_clone_lacks_a_branch_of_main_until_it_is_merged_in(project):
    one, two = clones.ensure(project, "F1", BRANCH), clones.ensure(project, "F2", "loopsmith-ai/feature-2/x")
    (one / "login.py").write_text("x")
    git(one, "add", "-A")
    git(one, "commit", "-q", "-m", "TKT-1")
    clones.collect(project, "F1", BRANCH)
    assert not clones.lacks(project, BRANCH)  # main has it
    with store.in_feature(project, "F2"):
        assert clones.lacks(project, BRANCH) and not clones.lacks(project, "loopsmith-ai/feature-9/never")
        clones.refresh(project, "F2")
        assert not clones.lacks(project, BRANCH)
    with store.in_feature(project, "F1"):
        assert not clones.lacks(project, BRANCH)  # its own branch
    assert two.exists()
