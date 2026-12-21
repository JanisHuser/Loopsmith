import json
import subprocess

import pytest

from app.workspace import branches

from ..gitrepo import commit, git, init

IT1 = "loopsmith-ai/iteration-1/fixes"
LEGACY_TICKET = "loopsmith-ai/ticket-1/form"  # older projects had a branch per ticket


@pytest.fixture
def ws(tmp_path):
    init(tmp_path)
    commit(tmp_path, {"app.py": "x = 1\n"}, "build")
    return tmp_path


def test_branch_names_carry_the_kind_number_and_a_short_description():
    assert branches.feature_branch(2, "Users can log in!") == "loopsmith-ai/feature-2/users-can-log-in"
    assert branches.feature_branch(3) == "loopsmith-ai/feature-3/feature"
    assert branches.iteration_branch(4) == "loopsmith-ai/iteration-4/fixes"
    long = branches.feature_branch(1, "x" * 30 + " " + "y" * 30)
    assert long == "loopsmith-ai/feature-1/" + "x" * 30 + "-" + "y" * 9
    assert branches.is_feature(long) and not branches.is_feature(IT1)
    assert branches.is_ticket(LEGACY_TICKET) and not branches.is_ticket(long)  # no new ticket branches are made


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


def test_tickets_merge_into_their_feature_and_the_feature_reaches_development_only_when_it_ends(ws):
    branches.ensure_dev(ws)
    dev = branches.head(ws)
    feature = branches.start(ws, branches.feature_branch(1, "login"))
    ticket = branches.start(ws, LEGACY_TICKET, feature)
    commit(ws, {"form.py": "f\n"}, "builder:TKT-1")
    branches.finish(ws, ticket)  # back into the branch it came from
    assert branches.current_branch(ws) == feature
    assert git(ws, "log", "-1", "--format=%s") == f"Merge {ticket} into {feature}"
    assert branches.head(ws) != dev and git(ws, "rev-parse", "development") == dev  # development untouched
    branches.finish(ws, feature, "development")
    assert branches.current_branch(ws) == "development" and (ws / "form.py").exists()


def test_a_stopped_ticket_stays_on_its_branch_and_its_feature_stays_open(ws):
    branches.ensure_dev(ws)
    dev = branches.head(ws)
    feature = branches.start(ws, branches.feature_branch(1, "login"))
    branches.start(ws, LEGACY_TICKET, feature)
    commit(ws, {"form.py": "f\n"}, "builder:TKT-1 (stopped)")
    branches.ensure_dev(ws)  # the next run of the loop
    assert branches.current_branch(ws) == "development" and branches.head(ws) == dev
    ticket = LEGACY_TICKET
    assert "form.py" not in git(ws, "ls-tree", "--name-only", feature)  # QA has not passed it: not merged
    assert "form.py" in git(ws, "ls-tree", "--name-only", ticket)
    # the feature resumes on its branch, and picks up what reached development meanwhile; the ticket continues
    commit(ws, {"queued.md": "q\n"}, "queued change")
    assert branches.start(ws, feature) == feature and (ws / "queued.md").exists()
    assert branches.start(ws, ticket, feature) == ticket and (ws / "form.py").exists()


def test_switch_leaves_the_current_branch_unmerged(ws):
    branches.ensure_dev(ws)
    branches.start(ws, "loopsmith-ai/ticket-2/x")
    commit(ws, {"x.py": "x\n"}, "unverified")
    branches.switch(ws, "development")
    assert branches.current_branch(ws) == "development" and not (ws / "x.py").exists()


def test_published_is_development_once_it_exists(ws):
    assert branches.published(ws) == "HEAD"
    branches.ensure_dev(ws)
    assert branches.published(ws) == "development"


def test_a_conflict_only_in_the_bookkeeping_mirror_does_not_stop_a_merge(ws):
    commit(ws, {".loopsmith/tickets.json": "[]\n", ".loopsmith/REPORT.md": "# r\n"}, "mirror")
    branches.ensure_dev(ws)
    feature = branches.start(ws, branches.feature_branch(1))
    commit(ws, {".loopsmith/tickets.json": "[1]\n", ".loopsmith/REPORT.md": "# r1\n", "s.py": "s\n"}, "feature work")
    git(ws, "checkout", "-q", "development")
    commit(ws, {".loopsmith/tickets.json": "[2]\n", ".loopsmith/REPORT.md": "# r2\n"}, "bookkeeping on development")
    branches.finish(ws, feature, "development")  # the caller writes the mirror again afterwards
    assert branches.current_branch(ws) == "development" and (ws / "s.py").exists()
    assert not git(ws, "status", "--porcelain")


def test_a_conflict_in_the_code_aborts_the_merge(ws):
    branches.ensure_dev(ws)
    feature = branches.start(ws, branches.feature_branch(1))
    commit(ws, {"app.py": "x = 2\n"}, "feature")
    git(ws, "checkout", "-q", "development")
    commit(ws, {"app.py": "x = 3\n"}, "other")
    with pytest.raises(RuntimeError, match="failed"):
        branches.finish(ws, feature, "development")
    assert not git(ws, "status", "--porcelain") and (ws / "app.py").read_text() == "x = 3\n"


def test_a_conflict_in_a_python_test_file_keeps_the_tests_of_both_sides(ws):
    """Each leaf adds its repository's tests to tests/test_repositories.py; the merge agent spent 18 minutes on one
    such conflict and left markers."""
    head = "import pytest\n\n\ndef test_base():\n    assert True\n"
    commit(ws, {"tests/test_repos.py": head}, "base")
    branches.ensure_dev(ws)
    feature = branches.start(ws, branches.feature_branch(1))
    commit(ws, {"tests/test_repos.py": head + "\n\ndef test_shopping():\n    assert 1\n"}, "shopping")
    git(ws, "checkout", "-q", "development")
    commit(ws, {"tests/test_repos.py": head + "\n\ndef test_meal_plan():\n    assert 2\n"}, "meal plan")
    branches.finish(ws, feature, "development")
    merged = (ws / "tests" / "test_repos.py").read_text()
    assert "def test_shopping" in merged and "def test_meal_plan" in merged and "def test_base" in merged
    assert not branches.MARKER.search(merged) and not git(ws, "status", "--porcelain")


def test_a_python_union_takes_whole_tests_from_two_rewrites_of_the_same_lines():
    """TKT-13 turned the recipe tests into shopping list tests, the feature into meal plan tests: a line union
    interleaved the two dicts and did not parse."""
    base = "import pytest\n\n\ndef test_recipe():\n    data = {\n        'id': 1,\n    }\n    assert data\n"
    ours = ('"""Shopping."""\nimport pytest\nfrom app import Shop\n\n\n@pytest.mark.slow\ndef test_shop():\n'
            "    data = {\n        'items': [],\n    }\n    assert Shop(data)\n\n\nLIMIT = 3\n\n\n"
            "def test_recipe():\n    assert False  # ours: theirs keeps its own\n")
    theirs = ("import pytest\nfrom app import Meal\n\n\ndef test_meal():\n    data = {\n        'days': 7,\n    }\n"
              "    assert Meal(data)\n\n\ndef test_recipe():\n    assert True\n")
    out = branches.py_union(ours, theirs)
    assert out is not None and out.startswith(theirs.split("\n\n\n")[0])  # theirs first, its imports kept
    assert "from app import Shop\n" in out and out.index("from app import Shop") < out.index("def test_meal")
    assert "@pytest.mark.slow\ndef test_shop():" in out and "LIMIT = 3" in out and '"""Shopping."""' not in out
    assert "assert True" in out and "assert False" not in out  # a name both have: theirs
    assert out.count("import pytest") == 1
    assert branches.py_union(ours, theirs.replace("days': 7,", "days': 7,,")) is None  # a side that does not parse
    assert branches.py_union(base, base) == base


def test_a_test_file_whose_union_does_not_parse_still_aborts_the_merge(ws):
    commit(ws, {"tests/test_x.py": "def test_a():\n    x = (\n        1,\n    )\n"}, "base")
    branches.ensure_dev(ws)
    feature = branches.start(ws, branches.feature_branch(1))
    commit(ws, {"tests/test_x.py": "def test_a():\n    x = (\n        2,\n    )\n"}, "one")
    git(ws, "checkout", "-q", "development")
    commit(ws, {"tests/test_x.py": "def test_a():\n    x = [\n        3,\n    )\n"}, "other")
    with pytest.raises(RuntimeError, match="failed"):
        branches.finish(ws, feature, "development")
    assert not git(ws, "status", "--porcelain")


def _session(updated: float, text: str) -> str:
    return json.dumps({"id": "s1", "updated": updated, "messages": [{"role": "user", "content": text}]})


def _diverged(ws, ours: dict, theirs: dict) -> str:
    """A feature branch with `theirs`, development moved on with `ours`; returns the feature's name."""
    branches.ensure_dev(ws)
    feature = branches.start(ws, branches.feature_branch(1))
    commit(ws, theirs, "feature work")
    git(ws, "checkout", "-q", "development")
    commit(ws, ours, "development work")
    return feature


@pytest.mark.parametrize("ours_t, theirs_t, kept", [(200.0, 100.0, "ours"), (100.0, 200.0, "theirs")])
def test_a_conflicting_chat_keeps_the_side_saved_last(ws, ours_t, theirs_t, kept):
    path = ".loopsmith/sessions/20261208-185739-3ce3.json"
    commit(ws, {path: _session(1.0, "start")}, "chat")
    feature = _diverged(ws, {path: _session(ours_t, "ours")}, {path: _session(theirs_t, "theirs"), "s.py": "s\n"})
    assert branches.finish(ws, feature, "development")
    assert f'"{kept}"' in (ws / path).read_text()
    assert (ws / "s.py").exists() and not git(ws, "status", "--porcelain")


def test_latest_prefers_a_chat_that_still_exists_and_the_incoming_side_on_a_tie():
    a, b = _session(5.0, "a").encode(), _session(5.0, "b").encode()
    assert branches.latest(a, b) == b
    assert branches.latest(None, a) == a and branches.latest(a, None) == a
    assert branches.latest(b"not json", a) == a


def test_a_code_conflict_goes_to_the_resolver_and_the_merge_is_committed(ws):
    feature = _diverged(ws, {"app.py": "x = 3\n"}, {"app.py": "x = 2\n"})
    seen = {}

    def resolve(path, source, files):
        seen.update(source=source, files=files, text=(path / "app.py").read_text())
        (path / "app.py").write_text("x = 2 + 3\n")
        assert not branches.ready_to_commit(path)  # nothing else commits while it works

    with branches.resolving(resolve):
        assert branches.finish(ws, feature, "development")
    assert seen["source"] == feature and seen["files"] == ["app.py"] and "<<<<<<<" in seen["text"]
    assert (ws / "app.py").read_text() == "x = 2 + 3\n"
    assert not git(ws, "status", "--porcelain") and branches.merged(ws, feature, "development")
    assert branches.ready_to_commit(ws)


def test_the_resolver_only_sees_what_the_automatic_rules_leave(ws):
    chat = ".loopsmith/sessions/a.json"
    commit(ws, {chat: _session(1.0, "x")}, "chat")
    feature = _diverged(ws, {"app.py": "x = 3\n", chat: _session(3.0, "ours")},
                        {"app.py": "x = 2\n", chat: _session(2.0, "theirs")})
    seen = []

    def resolve(path, source, files):
        seen.extend(files)
        (path / "app.py").write_text("x = 5\n")

    with branches.resolving(resolve):
        branches.finish(ws, feature, "development")
    assert seen == ["app.py"] and '"ours"' in (ws / chat).read_text()


def test_markers_left_by_the_resolver_abort_the_merge(ws):
    feature = _diverged(ws, {"app.py": "x = 3\n"}, {"app.py": "x = 2\n"})
    with branches.resolving(lambda path, source, files: None), \
            pytest.raises(RuntimeError, match=r"conflicts left in app\.py"):
        branches.finish(ws, feature, "development")
    assert not git(ws, "status", "--porcelain") and (ws / "app.py").read_text() == "x = 3\n"


def test_a_failing_resolver_aborts_the_merge_and_its_error_surfaces(ws):
    feature = _diverged(ws, {"app.py": "x = 3\n"}, {"app.py": "x = 2\n"})

    def resolve(path, source, files):
        raise ValueError("stopped")

    with branches.resolving(resolve), pytest.raises(ValueError, match="stopped"):
        branches.finish(ws, feature, "development")
    assert not git(ws, "status", "--porcelain") and branches.ready_to_commit(ws)


def test_a_merge_left_half_done_is_aborted_before_the_next_commit(ws):
    feature = _diverged(ws, {"app.py": "x = 3\n"}, {"app.py": "x = 2\n"})
    before = git(ws, "rev-parse", "HEAD")
    subprocess.run(["git", "merge", feature], cwd=ws, capture_output=True)  # conflicts, as a crash would leave it
    assert (ws / ".git" / "MERGE_HEAD").exists()
    assert branches.ready_to_commit(ws)
    assert not (ws / ".git" / "MERGE_HEAD").exists() and git(ws, "rev-parse", "HEAD") == before
    assert (ws / "app.py").read_text() == "x = 3\n"


def test_an_empty_directory_gets_a_gitkeep_so_other_clones_have_it(ws):
    (ws / "docs").mkdir()
    (ws / "src" / "api" / "v1").mkdir(parents=True)
    (ws / "src" / "app.py").write_text("x = 1\n")
    (ws / "build").mkdir()
    (ws / ".gitignore").write_text("build/\n")
    (ws / "app.py").write_text("x = 2\n")
    assert sorted(branches.keep_empty_dirs(ws)) == ["docs", "src/api/v1"]  # an ignored one gets none
    assert (ws / "docs" / ".gitkeep").exists() and not (ws / "build" / ".gitkeep").exists()
    assert not (ws / "src" / ".gitkeep").exists()  # it holds a file
    assert branches.keep_empty_dirs(ws) == []  # once


def test_the_code_of_a_branch_stays_the_same_over_a_commit_of_loopsmiths_own_records(ws, tmp_path_factory):
    """The recipe manager's F6: every "save before leaf/..." commit of tickets.json moved the branch's head, and what
    is run once per state of the branch (lanehalt) ran four times in three minutes for the same code."""
    was, head = branches.code(ws), branches.head(ws)
    commit(ws, {".loopsmith/tickets.json": "[]", ".loopsmith/sessions/a.json": "{}"}, "save before leaf/TKT-1")
    assert branches.code(ws) == was and branches.head(ws) != head
    commit(ws, {".loopsmith/acceptance/test_req_1.py": "def test_x(): assert True\n"}, "a check")
    assert (checked := branches.code(ws)) != was  # a check is not bookkeeping: what runs is another thing now
    commit(ws, {"app.py": "x = 2\n"}, "code")
    assert branches.code(ws) not in (was, checked)
    assert branches.code(init(tmp_path_factory.mktemp("empty"))) == ""  # no commit yet
