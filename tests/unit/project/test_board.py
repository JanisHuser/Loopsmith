import pytest

from app.project import board, tickets
from app.loop import features
from app.core import store
from app.loop import actions
from app.loop import runner
from app.project import feature_plan


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("boardy", "test")
    p["requirements"] = [{"id": "REQ-1", "title": "a", "description": "", "acceptance_criteria": [],
                          "verification": "automated", "priority": "must"}]
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [],
                 "features": [{"id": "F1", "goal": "a", "requirements": ["REQ-1"]}]}
    feature_plan.normalize(p["plan"], ["REQ-1"])
    store.save(p)
    return p["id"]


def activate(pid, sid):
    p = store.load(pid)
    for s in p["plan"]["features"]:
        s["status"] = "active" if s["id"] == sid else "todo"
    store.save(p)


def test_new_tickets_go_to_the_active_feature_and_sub_tasks_to_their_parents(project):
    with pytest.raises(ValueError, match="no active feature"):
        board.add_ticket(project, "loose")
    activate(project, "F1")
    top = board.add_ticket(project, "Export", "story")["tickets"][-1]
    assert (top["feature"], top["status"], top["created_by"]) == ("F1", "ready", "user")
    sub = board.add_ticket(project, "CSV", parent=top["id"], feature="F0")["tickets"][-1]
    assert (sub["parent"], sub["feature"]) == (top["id"], "F1")  # the parent's feature wins
    assert board.add_ticket(project, "x", feature="F0")["tickets"][-1]["feature"] == "F0"
    for bad in ({"parent": "TKT-99"}, {"feature": "F9"}):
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
    ends = []

    def launch(pid, fn, *a, lane="", on_done=None):
        started.append((pid, fn, a, lane))
        ends.append(on_done)
    monkeypatch.setattr(runner, "launch", launch)
    activate(project, "F1")
    board.add_ticket(project, "parent")
    board.add_ticket(project, "leaf", parent="TKT-1")
    with pytest.raises(ValueError, match="has sub-tasks"):
        actions.give_to_worker(project, "TKT-1")
    p = actions.give_to_worker(project, "TKT-2", "  use Decimal ")
    t = tickets.get(p, "TKT-2")
    assert (t["status"], t["assignee"], t["comments"][-1]["text"]) == ("assigned", "worker-F1", "use Decimal")
    assert started == [(project, features.work_on, ("TKT-2",), "F1")]  # in its feature's lane
    scheduled = []  # its end lets the build start the lane it kept out (F0 never started, the project said building)
    monkeypatch.setattr(features, "schedule", scheduled.append)
    for status, again in (("stopped", []), ("building", [project])):
        store.update(project, status=status)
        ends[0]()
        assert scheduled == again, status
    monkeypatch.setattr(runner, "is_running", lambda pid, lane=None: lane == "F1")
    with pytest.raises(RuntimeError, match="F1 is being built right now and TKT-2 is assigned"):
        actions.give_to_worker(project, "TKT-2")


def test_a_failed_ticket_given_to_the_worker_joins_its_features_running_lane(project, monkeypatch):
    """TKT-15 failed on a false "no progress" while F0 was being built: giving it to a worker meant stopping F0."""
    monkeypatch.setattr(runner, "launch", lambda *a, **k: pytest.fail("the running lane takes it"))
    monkeypatch.setattr(runner, "is_running", lambda pid, lane=None: lane == "F1")
    activate(project, "F1")
    board.add_ticket(project, "main entry point")
    store.mutate(project, lambda p: tickets.give_up(p, "TKT-1", "scrum-master", "failed 4 times on the ladder"))
    p = actions.give_to_worker(project, "TKT-1", "serve /health too")
    t = tickets.get(p, "TKT-1")
    assert t["status"] in ("ready", "backlog") and t["priority"] == "A"
    assert t["comments"][-1]["text"] == "serve /health too" and t["budget"]["grants"][-1]["by"] == "user"


def test_give_to_worker_needs_a_ticket_in_a_planned_feature(project, monkeypatch):
    monkeypatch.setattr(runner, "launch", lambda *a, **k: pytest.fail("must not start"))
    with pytest.raises(ValueError, match="unknown ticket TKT-9"):
        actions.give_to_worker(project, "TKT-9")
    p = store.load(project)
    tickets.add(p, "F7", "stray")
    store.save(p)
    with pytest.raises(ValueError, match="no feature in the plan"):
        actions.give_to_worker(project, "TKT-1")
