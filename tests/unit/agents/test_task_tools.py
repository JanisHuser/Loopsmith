import pytest

from app.core import store
from app.agents import task_tools
from app.project import ticket_thread, tickets


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("calc", "a calculator")["id"]
    p = store.load(pid)
    top = tickets.add(p, "S1", "Calculator", "story", "Add and subtract", ["2+2 is 4"])
    tickets.add(p, "S1", "Parser", parent=top["id"])
    ticket_thread.comment(p, top["id"], "user", "use Decimal")
    store.save(p)
    return pid


def test_read_task_reads_the_own_ticket_or_another_one(project):
    h = task_tools.hooks(project, "builder:TKT-1", "TKT-1")
    own = h["read_task"]()
    assert own.startswith("TICKET TKT-1 (story, priority B): Calculator") and "- TKT-2 [backlog] Parser" in own
    assert "Comments: 1 — read them with read_comments." in own
    assert h["read_task"]("tkt-2").startswith("TICKET TKT-2 (task, priority B): Parser\nPart of: TKT-1 Calculator")
    assert h["read_task"]("TKT-9").startswith("error:")


def test_read_comments_shows_the_thread(project):
    h = task_tools.hooks(project, "builder:TKT-1", "TKT-1")
    head, *rows = h["read_comments"]().splitlines()
    assert head.startswith("COMMENTS ON TKT-1 (oldest first; ") and rows == ["[1] user: use Decimal"]
    assert h["read_comments"]("TKT-2") == "TKT-2 has no comments yet."
    assert h["read_comments"]("nope").startswith("error:")


def test_write_comment_goes_on_the_own_ticket(project):
    h = task_tools.hooks(project, "builder:TKT-2", "TKT-2")
    assert h["write_comment"]("done, see parse.py") == "comment 1 added to TKT-2"
    c = tickets.get(store.load(project), "TKT-2")["comments"][0]
    assert (c["by"], c["text"]) == ("builder:TKT-2", "done, see parse.py")
    assert h["write_comment"]("  ").startswith("error:")


def test_a_status_update_is_due_every_n_minutes_and_a_comment_resets_the_clock(project):
    now = [0.0]
    clock = task_tools.StatusClock(5, now=lambda: now[0])
    remind = clock.reminder("TKT-1")
    now[0] = 299
    assert remind() is None
    now[0] = 300
    assert remind().startswith("STATUS UPDATE DUE: 5 minute(s) have passed since your last comment on TKT-1")
    assert remind() is None  # asked once per period
    now[0] = 590
    h = task_tools.hooks(project, "builder:TKT-1", "TKT-1", clock)
    h["write_comment"]("Status: parser done, wiring the CLI next")
    now[0] = 880
    assert remind() is None and clock.last == 590
    assert task_tools.StatusClock(0, now=lambda: 10 ** 6).due() is False  # 0 = off


def test_a_comment_takes_nothing_back_that_another_lane_changed_meanwhile(project, monkeypatch):
    """F2, F4 and F6 ran side by side: a worker's write_comment saved the project as it had loaded it, and another
    lane's ticket transition in between was gone."""
    import threading
    other = []
    comment = tickets.comment

    def slow_comment(p, tid, by, text):  # another lane moves TKT-1 while this one is in the middle of its comment
        t = threading.Thread(target=lambda: store.mutate(
            project, lambda q: tickets.get(q, "TKT-1").update(status="review")))
        t.start()
        other.append(t)
        t.join(0.3)  # it waits for this lane's step to end
        return comment(p, tid, by, text)

    monkeypatch.setattr(tickets, "comment", slow_comment)
    h = task_tools.hooks(project, "builder:TKT-2", "TKT-2")
    assert h["write_comment"]("done") == "comment 1 added to TKT-2"
    other[0].join(5)
    p = store.load(project)
    assert tickets.get(p, "TKT-1")["status"] == "review" and len(tickets.get(p, "TKT-2")["comments"]) == 1
