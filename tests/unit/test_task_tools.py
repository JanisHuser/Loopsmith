import pytest

from app.core import store
from app.agents import task_tools
from app.project import tickets


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("calc", "a calculator")["id"]
    p = store.load(pid)
    top = tickets.add(p, "S1", "Calculator", "story", "Add and subtract", ["2+2 is 4"])
    tickets.add(p, "S1", "Parser", parent=top["id"])
    tickets.comment(p, top["id"], "user", "use Decimal")
    store.save(p)
    return pid


def test_read_task_reads_the_own_ticket_or_another_one(project):
    h = task_tools.hooks(project, "builder:TKT-1", "TKT-1")
    own = h["read_task"]()
    assert own.startswith("TICKET TKT-1 (story): Calculator") and "- TKT-2 [backlog] Parser" in own
    assert "Comments: 1 — read them with read_comments." in own
    assert h["read_task"]("tkt-2").startswith("TICKET TKT-2 (task): Parser\nPart of: TKT-1 Calculator")
    assert h["read_task"]("TKT-9").startswith("error:")


def test_read_comments_shows_the_thread(project):
    h = task_tools.hooks(project, "builder:TKT-1", "TKT-1")
    assert h["read_comments"]() == "COMMENTS ON TKT-1 (oldest first):\n[1] user: use Decimal"
    assert h["read_comments"]("TKT-2") == "TKT-2 has no comments yet."
    assert h["read_comments"]("nope").startswith("error:")


def test_write_comment_goes_on_the_own_ticket(project):
    h = task_tools.hooks(project, "builder:TKT-2", "TKT-2")
    assert h["write_comment"]("done, see parse.py") == "comment 1 added to TKT-2"
    c = tickets.get(store.load(project), "TKT-2")["comments"][0]
    assert (c["by"], c["text"]) == ("builder:TKT-2", "done, see parse.py")
    assert h["write_comment"]("  ").startswith("error:")
