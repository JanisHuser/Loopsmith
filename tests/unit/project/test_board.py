import pytest

from app.project import board, tickets
from app.loop import sprints
from app.core import store
from app.loop import actions
from app.loop import runner
from app.project import sprint_plan


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("boardy", "test")
    p["requirements"] = [{"id": "REQ-1", "title": "a", "description": "", "acceptance_criteria": [],
                          "verification": "automated", "priority": "must"}]
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [],
                 "sprints": [{"id": "F1", "goal": "a", "requirements": ["REQ-1"]}]}
    sprint_plan.normalize(p["plan"], ["REQ-1"])
    store.save(p)
    return p["id"]


def activate(pid, sid):
    p = store.load(pid)
    for s in p["plan"]["sprints"]:
        s["status"] = "active" if s["id"] == sid else "todo"
    store.save(p)


def test_new_tickets_go_to_the_active_sprint_and_sub_tasks_to_their_parents(project):
    with pytest.raises(ValueError, match="no active feature"):
        board.add_ticket(project, "loose")
    activate(project, "F1")
    top = board.add_ticket(project, "Export", "story")["tickets"][-1]
    assert (top["sprint"], top["status"], top["created_by"]) == ("F1", "ready", "user")
    sub = board.add_ticket(project, "CSV", parent=top["id"], sprint="F0")["tickets"][-1]
    assert (sub["parent"], sub["sprint"]) == (top["id"], "F1")  # the parent's sprint wins
    assert board.add_ticket(project, "x", sprint="F0")["tickets"][-1]["sprint"] == "F0"
    for bad in ({"parent": "TKT-99"}, {"sprint": "F9"}):
        with pytest.raises(ValueError):
            board.add_ticket(project, "x", **bad)
    with pytest.raises(ValueError):
        board.add_ticket(project, "  ")


def test_tree_links_and_comments_are_saved(project):
    activate(project, "F1")
    board.add_ticket(project, "a")
    board.add_ticket(project, "b")
    p = board.set_parent(project, "TKT-2", "TKT-1")
    assert tickets.get(p, "TKT-2")["parent"] == "TKT-1"
    with pytest.raises(ValueError, match="cycle"):
        board.set_parent(project, "TKT-1", "TKT-2")
    with pytest.raises(ValueError, match="unknown ticket TKT-9"):
        board.set_parent(project, "TKT-9", "")
    p = board.link(project, "TKT-1", "relates_to", "TKT-2")
    assert tickets.get(p, "TKT-1")["links"] == [{"type": "relates_to", "ticket": "TKT-2"}]
    p = board.unlink(project, "TKT-1", "relates_to", "TKT-2")
    assert tickets.get(p, "TKT-1")["links"] == []
    p = board.comment(project, "TKT-1", "why this order?")
    assert tickets.get(p, "TKT-1")["comments"][0]["by"] == "user"
    events, _ = store.read_events(project, 0)
    assert events[-1]["kind"] == "comment" and events[-1]["text"] == "TKT-1 · you: why this order?"
    with pytest.raises(ValueError):
        board.comment(project, "TKT-1", " ")


def test_edit_ticket(project):
    activate(project, "F1")
    board.add_ticket(project, "a")
    p = board.edit_ticket(project, "TKT-1", title="A", description="what", acceptance=["x"], kind="bug")
    t = tickets.get(p, "TKT-1")
    assert (t["title"], t["description"], t["acceptance"], t["type"]) == ("A", "what", ["x"], "bug")
    with pytest.raises(ValueError, match="unknown ticket TKT-9"):
        board.edit_ticket(project, "TKT-9", title="x")


def test_give_to_worker_hands_the_ticket_over_and_starts_a_job(project, monkeypatch):
    started = []
    monkeypatch.setattr(runner, "launch", lambda pid, fn, *a: started.append((pid, fn, a)))
    activate(project, "F1")
    board.add_ticket(project, "parent")
    board.add_ticket(project, "leaf", parent="TKT-1")
    with pytest.raises(ValueError, match="has sub-tasks"):
        actions.give_to_worker(project, "TKT-1")
    p = actions.give_to_worker(project, "TKT-2", "  use Decimal ")
    t = tickets.get(p, "TKT-2")
    assert (t["status"], t["assignee"], t["comments"][-1]["text"]) == ("assigned", "worker-1", "use Decimal")
    assert started == [(project, sprints.work_on, ("TKT-2",))]
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    with pytest.raises(RuntimeError, match="already running"):
        actions.give_to_worker(project, "TKT-2")


def test_give_to_worker_needs_a_ticket_in_a_planned_sprint(project, monkeypatch):
    monkeypatch.setattr(runner, "launch", lambda *a: pytest.fail("must not start"))
    with pytest.raises(ValueError, match="unknown ticket TKT-9"):
        actions.give_to_worker(project, "TKT-9")
    p = store.load(project)
    tickets.add(p, "F7", "stray")
    store.save(p)
    with pytest.raises(ValueError, match="no feature in the plan"):
        actions.give_to_worker(project, "TKT-1")
