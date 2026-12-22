import pytest

from app.workspace import ticketwork
from tests.unit.gitrepo import commit, git, init


@pytest.fixture
def ws(tmp_path):
    """TKT-2 was worked on in two runs; the first one filled in a placeholder of another feature."""
    ws = init(tmp_path)
    commit(ws, {"vendor.py": "stub\n", "recipe.py": "a\n", ".loopsmith/plan.json": "{}"}, "TKT-1: the skeleton")
    commit(ws, {"vendor.py": "built\n", "new.py": "n\n"}, "TKT-2: import recipes")
    commit(ws, {"recipe.py": "a\nb\n", ".loopsmith/plan.json": "{1}"}, "TKT-2: import recipes")
    return ws


def test_a_ticket_started_before_its_first_run(ws):
    base = ticketwork.start(ws, "TKT-2")
    assert ticketwork.changed(ws, base) == ["A new.py (+1 -0)", "M recipe.py (+1 -0)", "M vendor.py (+1 -1)"]
    (ws / "vendor.py").write_text("stub\n")  # what is not committed yet counts
    assert "vendor.py" not in " ".join(ticketwork.changed(ws, base))
    assert ticketwork.changed(ws, ticketwork.start(ws, "TKT-3")) == ["M vendor.py (+1 -1)"]  # no run yet: since HEAD


def test_a_file_goes_back_to_before_the_ticket(ws):
    base = ticketwork.start(ws, "TKT-2")
    assert ticketwork.undo(ws, "TKT-2", base, "vendor.py") == "vendor.py: back as it was before your ticket"
    assert (ws / "vendor.py").read_text() == "stub\n"
    assert "already" in ticketwork.undo(ws, "TKT-2", base, "vendor.py")
    assert "removed" in ticketwork.undo(ws, "TKT-2", base, "new.py") and not (ws / "new.py").exists()
    for path in ("nope.py", ".loopsmith/plan.json"):
        assert ticketwork.undo(ws, "TKT-2", base, path).startswith("error:")


def test_another_tickets_work_on_the_file_stays(ws):
    commit(ws, {"vendor.py": "built\nmore\n"}, "TKT-3: more")
    out = ticketwork.undo(ws, "TKT-2", ticketwork.start(ws, "TKT-2"), "vendor.py")
    assert out.startswith("error: TKT-3 changed vendor.py too") and "edit_file" in out
    assert (ws / "vendor.py").read_text() == "built\nmore\n"


def test_without_a_repository_there_is_nothing_to_compare(tmp_path):
    assert ticketwork.start(tmp_path, "TKT-1") == "" and ticketwork.changed(tmp_path, "") == []
    assert ticketwork.undo(tmp_path, "TKT-1", "", "a.py").startswith("error:")


def test_the_files_of_tickets_include_those_merged_from_another_branch(ws):
    git(ws, "checkout", "-q", "-b", "other")
    commit(ws, {"meal.py": "m\n", ".loopsmith/tickets.json": "[]"}, "TKT-7: meal plans")
    git(ws, "checkout", "-q", "main")
    git(ws, "merge", "-q", "--no-ff", "-m", "Merge other", "other")
    assert ticketwork.files(ws, {"TKT-2"}) == {"vendor.py", "new.py", "recipe.py"}
    assert ticketwork.files(ws, {"TKT-7", "TKT-9"}) == {"meal.py"}  # Loopsmith's own are left out
    assert ticketwork.files(ws, set()) == set()


def test_what_an_undo_takes_away_is_counted_in_lines(ws):
    base = ticketwork.start(ws, "TKT-2")
    assert ticketwork.lost(ws, base, "vendor.py") == 2 and ticketwork.lost(ws, base, "recipe.py") == 1
    (ws / "recipe.py").write_text("a\nb\n" + "more\n" * 12)  # what is not committed yet counts
    assert ticketwork.lost(ws, base, "recipe.py") == 13 and ticketwork.lost(ws, base, "new.py") == 1
    assert ticketwork.lost(ws, "", "recipe.py") == ticketwork.lost(ws, base, "gone.py") == 0
