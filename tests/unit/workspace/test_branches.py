import pytest

from app.workspace import branches

from ..gitrepo import commit, git, init

IT1 = "loopsmith-ai/iteration-1/fixes"


@pytest.fixture
def ws(tmp_path):
    init(tmp_path)
    commit(tmp_path, {"app.py": "x = 1\n"}, "build")
    return tmp_path


def test_branch_names_carry_the_kind_number_and_a_short_description():
    assert branches.ticket_branch("TKT-12", "Add the login form!") == "loopsmith-ai/ticket-12/add-the-login-form"
    assert branches.ticket_branch("TKT-3", "") == "loopsmith-ai/ticket-3/work"
    assert branches.sprint_branch(2, "Users can log in") == "loopsmith-ai/feature-2/users-can-log-in"
    assert branches.iteration_branch(4) == "loopsmith-ai/iteration-4/fixes"
    long = branches.ticket_branch("TKT-1", "x" * 30 + " " + "y" * 30)
    assert long == "loopsmith-ai/ticket-1/" + "x" * 30 + "-" + "y" * 9
    assert branches.is_sprint(branches.sprint_branch(1)) and not branches.is_sprint(long)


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
    assert branches.start(ws, IT1) == IT1
    assert branches.current_branch(ws) == IT1 and branches.base_of(ws, IT1) == "development"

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

    assert git(ws, "log", "--format=%s", f"{dev_before}..{IT1}").splitlines() == ["fixer:tests", "fixer:R1"]

    branches.finish(ws, IT1)
    assert branches.current_branch(ws) == "development"
    assert git(ws, "log", "-1", "--format=%s") == f"Merge {IT1} into development"
    assert (ws / "app.py").read_text() == "x = 2\n" and (ws / "c.py").exists()


def test_empty_branch_adds_no_merge_commit(ws):
    branches.ensure_dev(ws)
    before = branches.head(ws)
    branches.start(ws, IT1)
    branches.finish(ws, IT1)
    assert branches.head(ws) == before


def test_stopped_iteration_is_merged_when_the_loop_resumes(ws):
    branches.ensure_dev(ws)
    branches.start(ws, IT1)
    commit(ws, {"fix.py": "f\n"}, "fixer:R2")
    branches.ensure_dev(ws)  # the next start of the loop
    assert branches.current_branch(ws) == "development"
    assert (ws / "fix.py").exists()


def test_start_resets_a_leftover_branch_whose_work_is_merged(ws):
    branches.ensure_dev(ws)
    branches.start(ws, IT1)
    commit(ws, {"old.py": "o\n"}, "fix")
    branches.finish(ws, IT1)
    commit(ws, {"later.py": "l\n"}, "later on development")
    branches.start(ws, IT1)
    assert branches.head(ws) == git(ws, "rev-parse", "development")


def test_tickets_merge_into_their_sprint_and_the_sprint_reaches_development_only_when_it_ends(ws):
    branches.ensure_dev(ws)
    dev = branches.head(ws)
    sprint = branches.start(ws, branches.sprint_branch(1, "login"))
    ticket = branches.start(ws, branches.ticket_branch("TKT-1", "form"), sprint)
    commit(ws, {"form.py": "f\n"}, "builder:TKT-1")
    branches.finish(ws, ticket)  # back into the branch it came from
    assert branches.current_branch(ws) == sprint
    assert git(ws, "log", "-1", "--format=%s") == f"Merge {ticket} into {sprint}"
    assert branches.head(ws) != dev and git(ws, "rev-parse", "development") == dev  # development untouched
    branches.finish(ws, sprint, "development")
    assert branches.current_branch(ws) == "development" and (ws / "form.py").exists()


def test_a_stopped_ticket_stays_on_its_branch_and_its_feature_stays_open(ws):
    branches.ensure_dev(ws)
    dev = branches.head(ws)
    sprint = branches.start(ws, branches.sprint_branch(1, "login"))
    branches.start(ws, branches.ticket_branch("TKT-1", "form"), sprint)
    commit(ws, {"form.py": "f\n"}, "builder:TKT-1 (stopped)")
    branches.ensure_dev(ws)  # the next run of the loop
    assert branches.current_branch(ws) == "development" and branches.head(ws) == dev
    ticket = branches.ticket_branch("TKT-1", "form")
    assert "form.py" not in git(ws, "ls-tree", "--name-only", sprint)  # QA has not passed it: not merged
    assert "form.py" in git(ws, "ls-tree", "--name-only", ticket)
    # the feature resumes on its branch, and picks up what reached development meanwhile; the ticket continues
    commit(ws, {"queued.md": "q\n"}, "queued change")
    assert branches.start(ws, sprint) == sprint and (ws / "queued.md").exists()
    assert branches.start(ws, ticket, sprint) == ticket and (ws / "form.py").exists()


def test_switch_leaves_the_current_branch_unmerged(ws):
    branches.ensure_dev(ws)
    branches.start(ws, branches.ticket_branch("TKT-2", "x"))
    commit(ws, {"x.py": "x\n"}, "unverified")
    branches.switch(ws, "development")
    assert branches.current_branch(ws) == "development" and not (ws / "x.py").exists()


def test_published_is_development_once_it_exists(ws):
    assert branches.published(ws) == "HEAD"
    branches.ensure_dev(ws)
    assert branches.published(ws) == "development"


def test_a_conflict_only_in_the_bookkeeping_mirror_does_not_stop_a_merge(ws):
    commit(ws, {".loopsmith/tickets.json": "[]\n"}, "mirror")
    branches.ensure_dev(ws)
    sprint = branches.start(ws, branches.sprint_branch(1))
    commit(ws, {".loopsmith/tickets.json": "[1]\n", "s.py": "s\n"}, "sprint work")
    git(ws, "checkout", "-q", "development")
    commit(ws, {".loopsmith/tickets.json": "[2]\n"}, "bookkeeping on development")
    branches.finish(ws, sprint, "development")  # the caller writes the mirror again afterwards
    assert branches.current_branch(ws) == "development" and (ws / "s.py").exists()
    assert not git(ws, "status", "--porcelain")


def test_a_conflict_in_the_code_aborts_the_merge(ws):
    branches.ensure_dev(ws)
    sprint = branches.start(ws, branches.sprint_branch(1))
    commit(ws, {"app.py": "x = 2\n"}, "sprint")
    git(ws, "checkout", "-q", "development")
    commit(ws, {"app.py": "x = 3\n"}, "other")
    with pytest.raises(RuntimeError, match="failed"):
        branches.finish(ws, sprint, "development")
    assert not git(ws, "status", "--porcelain") and (ws / "app.py").read_text() == "x = 3\n"
