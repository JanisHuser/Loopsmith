import pytest

from app.core import store
from app.workspace import branches, clones, leafclones, sandbox

from ..gitrepo import git

BRANCH = "loopsmith-ai/feature-1/calc"


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("leaves", "test")["id"]
    branches.ensure_dev(store.main_workspace(pid))
    clones.ensure(pid, "F1", BRANCH)
    return pid


def files(ws, ref):
    return git(ws, "ls-tree", "-r", "--name-only", ref).split()


def build(project, tid, name, text="x\n"):
    """A worker writes a file in the leaf's clone (committed by the merge, as store.git_commit does in a leaf)."""
    (leafclones.ensure(project, "F1", tid) / name).write_text(text)


def green(ws):
    return True, ""


def test_a_leaf_gets_its_own_clone_off_the_feature_branch(project):
    hub = clones.path(project, "F1")
    (hub / "base.py").write_text("x")  # pending in the feature's clone: committed before the leaf is cloned
    clone = leafclones.ensure(project, "F1", "TKT-7")
    assert clone == store.project_dir(project) / "features" / "F1" / "leaves" / "TKT-7" / "workspace"
    assert leafclones.exists(project, "F1", "TKT-7") and leafclones.listing(project, "F1") == ["TKT-7"]
    assert branches.current_branch(clone) == "leaf/TKT-7" and branches.current_branch(hub) == BRANCH
    assert git(clone, "remote") == leafclones.REMOTE and (clone / "base.py").exists()
    assert git(clone, "config", "user.name") == "Loopsmith"
    (clone / "half.py").write_text("x")  # a leaf that failed continues in its clone
    assert leafclones.ensure(project, "F1", "TKT-7") == clone and (clone / "half.py").exists()


def test_inside_a_leaf_the_project_works_in_its_clone(project):
    clone = leafclones.ensure(project, "F1", "TKT-7")
    with store.in_leaf(project, "F1", "TKT-7"):
        assert store.workspace(project) == clone and store.lane(project) == "F1" and store.leaf(project) == "TKT-7"
        assert store.workspace("other") == store.main_workspace("other") and store.leaf("other") == ""
        with store.in_feature(project, "F1"):
            assert store.workspace(project) == clones.path(project, "F1") and store.leaf(project) == ""
        with store.on_main(project):
            assert store.workspace(project) == store.main_workspace(project) and store.lane(project) == ""
        (clone / "calc.py").write_text("x")
        store.git_commit(project, "TKT-7: calc")
    assert store.leaf(project) == "" and store.workspace(project) == store.main_workspace(project)
    assert "calc.py" in files(clone, "leaf/TKT-7") and "calc.py" not in files(clones.path(project, "F1"), BRANCH)
    with pytest.raises(ValueError), store.in_leaf(project, "F1", "../x"):
        pass


def test_the_locked_checks_are_synced_into_a_leafs_clone(project):
    main = store.main_workspace(project)
    (main / clones.CHECKS / "req_1.sh").write_text("exit 0  # locked\n")
    clones.publish_checks(project, "acceptance checks")
    clone = leafclones.ensure(project, "F1", "TKT-7")
    (clone / clones.CHECKS / "req_1.sh").write_text("exit 0  # weakened\n")
    with store.in_leaf(project, "F1", "TKT-7"):
        assert clones.sync_checks(project) is True and clones.sync_checks(project) is False
    assert (clone / clones.CHECKS / "req_1.sh").read_text() == "exit 0  # locked\n"


def test_two_disjoint_leaves_merge_into_the_feature_branch_and_refresh_brings_one_into_the_other(project):
    hub = clones.path(project, "F1")
    build(project, "TKT-7", "add.py")
    build(project, "TKT-8", "sub.py")
    seen = []
    assert leafclones.merge(project, "F1", "TKT-7", lambda ws: seen.append(ws) or (True, "")) == (True, "")
    assert seen == [hub] and "add.py" in files(hub, BRANCH) and branches.current_branch(hub) == BRANCH
    assert leafclones.merge(project, "F1", "TKT-8", green) == (True, "")
    assert {"add.py", "sub.py"} <= set(files(hub, BRANCH))
    other = leafclones.path(project, "F1", "TKT-8")
    assert leafclones.refresh(project, "F1", "TKT-8") is True and (other / "add.py").exists()
    assert leafclones.refresh(project, "F1", "TKT-8") is False


def test_a_conflict_leaves_the_feature_branch_as_it_was(project):
    hub = clones.path(project, "F1")
    build(project, "TKT-7", "calc.py", "a\n")
    build(project, "TKT-8", "calc.py", "b\n")
    assert leafclones.merge(project, "F1", "TKT-7", green)[0] is True
    before = branches.head(hub)
    ok, why = leafclones.merge(project, "F1", "TKT-8", green)
    assert not ok and why.startswith("conflict:") and "calc.py" in why
    assert branches.head(hub) == before and (hub / "calc.py").read_text() == "a\n"
    assert not (hub / ".git" / "MERGE_HEAD").exists() and git(hub, "status", "--porcelain") == ""


def test_a_refresh_takes_the_features_playbooks_in_a_conflict(project):
    """TKT-11's refresh conflicted in ansible/dev.yml, and the merge agent went round in circles over it."""
    for tid, text in (("TKT-7", "# the feature's\n"), ("TKT-8", "# the leaf's own\n")):
        (leafclones.ensure(project, "F1", tid) / "ansible").mkdir()
        build(project, tid, "ansible/dev.yml", text)
    build(project, "TKT-8", "calc.py", "mine\n")
    assert leafclones.merge(project, "F1", "TKT-7", green)[0] is True
    assert leafclones.refresh(project, "F1", "TKT-8") is True
    leaf = leafclones.path(project, "F1", "TKT-8")
    assert (leaf / "ansible" / "dev.yml").read_text() == "# the feature's\n" and (leaf / "calc.py").exists()
    assert git(leaf, "status", "--porcelain") == ""


def test_a_leaf_gets_the_features_playbooks_back(project):
    """TKT-11's leaf broke base.yml and neither model put it back: the supervisor's step does it for them."""
    (leafclones.ensure(project, "F1", "TKT-7") / "ansible").mkdir()
    build(project, "TKT-7", "ansible/base.yml", "# works\n")
    assert leafclones.merge(project, "F1", "TKT-7", green)[0] is True
    leaf = leafclones.ensure(project, "F1", "TKT-8")
    assert (leaf / "ansible" / "base.yml").read_text() == "# works\n"
    build(project, "TKT-8", "ansible/base.yml", "# broken\n")
    build(project, "TKT-8", "ansible/extra.yml", "# new\n")
    build(project, "TKT-8", "calc.py", "mine\n")
    assert leafclones.feature_playbooks(project, "F1", "TKT-8") == ["ansible/base.yml", "ansible/extra.yml"]
    assert (leaf / "ansible" / "base.yml").read_text() == "# works\n" and not (leaf / "ansible" / "extra.yml").exists()
    assert (leaf / "calc.py").read_text() == "mine\n" and git(leaf, "status", "--porcelain") == ""
    assert leafclones.feature_playbooks(project, "F1", "TKT-8") == []  # the same now: nothing to put back


def test_undo_changes_in_a_leaf_puts_a_playbook_back_as_the_feature_has_it(project, monkeypatch):
    """TKT-11 was told to put base.yml back with undo_changes, and the playbook rule refused it. Back to the ticket's
    start would also have dropped what DevOps fixed in the feature's playbooks since."""
    from app.agents.tools import ToolBox
    from app.workspace import ticketwork
    monkeypatch.setenv("SANDBOX_ENV_AGENT", "always")
    (leafclones.ensure(project, "F1", "TKT-7") / "ansible").mkdir()
    build(project, "TKT-7", "ansible/base.yml", "# v1\n")
    assert leafclones.merge(project, "F1", "TKT-7", green)[0] is True
    leaf = leafclones.ensure(project, "F1", "TKT-8")
    with store.in_leaf(project, "F1", "TKT-8"):
        (leaf / "calc.py").write_text("x\n")
        store.git_commit(project, "TKT-8: calc")  # the ticket starts at v1
    build(project, "TKT-9", "ansible/base.yml", "# v2, fixed by DevOps\n")
    assert leafclones.merge(project, "F1", "TKT-9", green)[0] is True
    assert leafclones.refresh(project, "F1", "TKT-8") is True
    with store.in_leaf(project, "F1", "TKT-8"):
        (leaf / "ansible" / "base.yml").write_text("# broken\n")
        store.git_commit(project, "TKT-8: oops")
    tb = ToolBox(leaf, "builder", ["write_file", "undo_changes"])
    tb.ticket, tb.ticket_start = "TKT-8", ticketwork.start(leaf, "TKT-8")
    assert tb.execute("write_file", {"path": "ansible/base.yml", "content": "# new\n"})[0].startswith("error:")
    out = tb.execute("undo_changes", {"paths": "ansible/base.yml"})[0]
    assert out == "ansible/base.yml: back as the feature branch has it"
    assert (leaf / "ansible" / "base.yml").read_text() == "# v2, fixed by DevOps\n" and (leaf / "calc.py").exists()
    assert tb.execute("undo_changes", {"paths": "ansible/base.yml"})[0].endswith("already as the feature branch has it")
    assert leafclones.is_leaf(leaf) and not leafclones.is_leaf(clones.path(project, "F1"))


def test_a_refresh_still_refuses_a_conflict_in_code(project):
    build(project, "TKT-7", "calc.py", "a\n")
    build(project, "TKT-8", "calc.py", "b\n")
    assert leafclones.merge(project, "F1", "TKT-7", green)[0] is True
    with pytest.raises(RuntimeError, match=r"calc\.py"):
        leafclones.refresh(project, "F1", "TKT-8")


def test_a_red_test_after_the_merge_undoes_it(project):
    hub = clones.path(project, "F1")
    build(project, "TKT-7", "calc.py")
    before = branches.head(hub)
    assert leafclones.merge(project, "F1", "TKT-7", lambda ws: (False, "FAILED tests/test_calc.py::test_add")) == (
        False, "FAILED tests/test_calc.py::test_add")
    assert branches.head(hub) == before and not (hub / "calc.py").exists()

    def broken(ws):
        raise OSError("no pytest")
    ok, why = leafclones.merge(project, "F1", "TKT-7", broken)
    assert not ok and "no pytest" in why and branches.head(hub) == before
    assert leafclones.merge(project, "F1", "TKT-7", green) == (True, "")  # its next try, unchanged here


def test_a_tampered_check_in_a_leaf_never_reaches_the_feature_branch(project):
    main = store.main_workspace(project)
    (main / clones.CHECKS / "req_1.sh").write_text("exit 0  # locked\n")
    clones.publish_checks(project, "acceptance checks")
    with store.in_feature(project, "F1"):
        clones.sync_checks(project)
        store.git_commit(project, "checks")
    build(project, "TKT-7", f"{clones.CHECKS}/req_1.sh", "exit 0  # weakened\n")
    hub = clones.path(project, "F1")
    assert leafclones.merge(project, "F1", "TKT-7", lambda ws: (
        (ws / clones.CHECKS / "req_1.sh").read_text() == "exit 0  # locked\n", "weakened")) == (True, "")
    assert git(hub, "show", f"{BRANCH}:{clones.CHECKS}/req_1.sh") == "exit 0  # locked"


def test_a_leaf_runs_its_commands_in_a_sandbox_of_its_own_and_close_removes_both(project, monkeypatch):
    from app.workspace import shell
    ran, removed = [], []
    monkeypatch.setattr(sandbox, "enabled", lambda: True)
    monkeypatch.setattr(sandbox, "run", lambda pid, cmd, timeout, sid="": ran.append((pid, sid, cmd)) or (0, ""))
    monkeypatch.setattr(sandbox, "reset", lambda pid, sid="": removed.append((pid, sid)))
    clone = leafclones.ensure(project, "F1", "TKT-7")
    shell.run_shell("pytest", clone, 10)
    shell.run_shell("pytest", clones.path(project, "F1"), 10)
    assert ran == [(project, "F1.TKT-7", "pytest"), (project, "F1", "pytest")]
    assert leafclones.box("F1", "TKT-7") == "F1.TKT-7" and sandbox.split_leaf("F1.TKT-7") == ("F1", "TKT-7")
    assert sandbox.split_leaf("F1") is None and sandbox.split_leaf("attack-F1") is None
    assert sandbox.name(project, "F1.TKT-7") == f"loopsmith-sbx-{project}-f1.tkt-7"
    assert sandbox.name(project, "F1") == f"loopsmith-sbx-{project}-f1"  # the feature's stays as it was
    assert sandbox.workspace_dir(project, "F1.TKT-7") == clone
    assert sandbox.key_for(clone) == (project, "F1.TKT-7")
    assert sandbox.key_for(store.leaf_dir(project, "F1", "TKT-7")) is None
    assert sandbox.subpath(project, "F1.TKT-7") == f"projects/{project}/features/F1/leaves/TKT-7/workspace"
    leafclones.merge(project, "F1", "TKT-7", green)
    leafclones.close(project, "F1", "TKT-7")
    assert removed == [(project, "F1.TKT-7")] and not store.leaf_dir(project, "F1", "TKT-7").exists()
    assert not branches.exists(clones.path(project, "F1"), "leaf/TKT-7") and clones.exists(project, "F1")
    leafclones.ensure(project, "F1", "TKT-8")  # a leaf left over when its feature ends goes with it
    clones.close(project, "F1")
    assert removed[1:] == [(project, "F1.TKT-8"), (project, "F1")]


def test_a_leaf_needs_its_features_clone(project):
    with pytest.raises(RuntimeError, match="F2 has no clone"):
        leafclones.ensure(project, "F2", "TKT-1")


def test_a_fresh_sandbox_for_a_leaf_removes_only_its_own(project, monkeypatch):
    from app.workspace import sandbox
    gone = []
    monkeypatch.setattr(sandbox, "remove_feature", lambda pid, box: gone.append(box))
    leafclones.fresh_sandbox(project, "F1", "TKT-7")
    assert gone == ["F1.TKT-7"]


def test_a_database_git_ignores_answers_for_no_check(project, monkeypatch):
    """The recipe manager's vendor bug passed in its own clone on the tables an earlier run had left in recipes.db and
    failed on the feature branch, whose recipes.db was empty: the app never created them."""
    monkeypatch.setattr(sandbox, "remove_feature", lambda pid, box: None)
    hub = clones.path(project, "F1")
    (hub / ".gitignore").write_text("*.db\n")
    git(hub, "add", "-A")
    git(hub, "commit", "-q", "-m", "ignore databases")
    leaf = leafclones.ensure(project, "F1", "TKT-7")
    (leaf / "recipes.db").write_text("tables of an earlier run")
    (leaf / "calc.py").write_text("x\n")
    (hub / "recipes.db").write_text("")
    leafclones.fresh_sandbox(project, "F1", "TKT-7")
    assert not (leaf / "recipes.db").exists() and (leaf / "calc.py").exists()
    seen = []

    def verify(ws):
        seen.append((ws / "recipes.db").exists())
        return True, ""
    assert leafclones.merge(project, "F1", "TKT-7", verify) == (True, "")
    assert seen == [False]
    said = [e["text"] for e in store.read_events(project, 0)[0] if "removed from" in e.get("text", "")]
    assert len(said) == 2 and "recipes.db removed from TKT-7's clone" in said[0] and "feature's clone" in said[1]
    leafclones.fresh_sandbox(project, "F1", "TKT-99")  # no clone: nothing to clear
