import threading

import pytest

from app.core import config, store
from app.loop import runner, workqueue
from app.loop.workqueue import CHAT, TASK, Item


def item(pid, kind, n, state="queued", writes=True, lane=""):
    return Item(pid, kind, f"{kind}-{n}", lambda ev: None, writes, id=f"Q-{n}", state=state, queued=float(n),
                lane=lane)


def test_chats_go_before_tasks_then_first_come_first_served():
    items = [item("a", TASK, 1), item("b", CHAT, 2), item("c", CHAT, 3)]
    assert workqueue.pick(items, 3).label == "chat-2"


def test_one_worker_stays_free_for_chats():
    items = [item("a", TASK, 1, "running"), item("b", TASK, 2), item("c", CHAT, 3)]
    assert workqueue.pick(items, 2).label == "chat-3"
    assert workqueue.pick(items[:2], 2) is None  # the last free worker is not given to a task
    assert workqueue.pick([item("a", TASK, 1)], 1).label == "task-1"  # with one worker a task may use it


def test_a_project_runs_one_task_and_writing_chats_wait_for_it():
    running = item("a", TASK, 1, "running")
    assert workqueue.pick([running, item("a", TASK, 2)], 5) is None
    assert workqueue.pick([running, item("a", CHAT, 3)], 5) is None
    assert workqueue.pick([running, item("a", CHAT, 4, writes=False)], 5).label == "chat-4"
    assert workqueue.pick([running, item("b", CHAT, 5)], 5).label == "chat-5"  # another project
    # and a task waits while a writing chat of its project runs
    assert workqueue.pick([item("a", CHAT, 6, "running"), item("a", TASK, 7)], 5) is None
    assert workqueue.pick([item("a", CHAT, 6, "running", writes=False), item("a", TASK, 7)], 5).label == "task-7"


def test_features_of_one_project_run_side_by_side_in_their_lanes():
    f1 = item("a", TASK, 1, "running", lane="F1")
    assert workqueue.pick([f1, item("a", TASK, 2, lane="F2")], 5).label == "task-2"  # another feature
    assert workqueue.pick([f1, item("a", TASK, 3, lane="F1")], 5) is None  # the same feature waits
    assert workqueue.pick([f1, item("a", TASK, 4)], 5) is None  # a job without a lane waits for every lane
    assert workqueue.pick([item("a", TASK, 4, "running"), item("a", TASK, 5, lane="F2")], 5) is None
    assert workqueue.pick([f1, item("a", CHAT, 6)], 5) is None  # writing chats still wait for the project's tasks
    assert workqueue.pick([f1, item("a", TASK, 7, lane="F2")], 2) is None  # one worker stays free for chats


def test_all_workers_busy_picks_nothing():
    assert workqueue.pick([item("a", CHAT, 1, "running"), item("b", CHAT, 2)], 1) is None


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("calc", "a calculator")["id"]


def test_workers_run_items_in_priority_order(project, monkeypatch):
    monkeypatch.setattr(config, "WORKERS", 1, raising=False)
    gate, order = threading.Event(), []
    workqueue.submit(project, TASK, "blocker", lambda ev: gate.wait(5))
    workqueue.submit(project, TASK, "task", lambda ev: order.append("task"))
    chat = workqueue.submit(project, CHAT, "chat", lambda ev: order.append("chat"), writes=False)
    assert workqueue.note(chat) == "next in the queue"
    rows = workqueue.snapshot(project)
    assert [r["label"] for r in rows] == ["blocker", "chat", "task"] and rows[0]["state"] == "running"
    gate.set()
    assert workqueue.wait_idle(pid=project) and order == ["chat", "task"]


def test_cancel_removes_a_queued_item_and_stops_a_running_one(project, monkeypatch):
    monkeypatch.setattr(config, "WORKERS", 1, raising=False)
    started, cancelled = threading.Event(), []
    running = workqueue.submit(project, CHAT, "running", lambda ev: (started.set(), ev.wait(5)), writes=False)
    queued = workqueue.submit(project, CHAT, "queued", lambda ev: None, on_cancel=lambda: cancelled.append(1))
    assert started.wait(5)
    workqueue.cancel(queued)
    assert cancelled == [1] and workqueue.find(session=None, pid=project).label == "running"
    workqueue.cancel(running)
    assert workqueue.wait_idle(pid=project) and running.stop.is_set()


def test_a_crashing_item_is_reported_and_frees_its_worker(project):
    def boom(ev):
        raise ValueError("boom")
    workqueue.submit(project, CHAT, "crash", boom)
    assert workqueue.wait_idle(pid=project)
    events, _ = store.read_events(project, 0)
    assert any(e["kind"] == "error" and "crash: boom" in e["text"] for e in events)


def test_runner_jobs_are_queue_tasks(project, monkeypatch):
    monkeypatch.setattr(config, "WORKERS", 1, raising=False)
    gate = threading.Event()
    workqueue.submit(project, CHAT, "a chat", lambda ev: gate.wait(5))
    runner.launch(project, lambda pid, ev: None)
    assert runner.is_running(project) and runner.is_queued(project)
    assert runner.queue_note(project) == "waits for a chat"  # a chat that writes to the project
    with pytest.raises(RuntimeError, match="already running"):
        runner.launch(project, lambda pid, ev: None)
    runner.stop(project)  # still queued: it leaves the queue
    assert not runner.is_running(project)
    events, _ = store.read_events(project, 0)
    assert any(e["kind"] == "phase" and "left the queue" in e["text"] for e in events)
    gate.set()
    assert workqueue.wait_idle(pid=project)


def test_runner_lanes(project, monkeypatch):
    monkeypatch.setattr(config, "WORKERS", 1, raising=False)
    gate, done = threading.Event(), []
    workqueue.submit(project, CHAT, "a chat", lambda ev: gate.wait(5))  # keeps both jobs queued
    runner.launch(project, lambda pid, ev: None, lane="F1", on_done=lambda: done.append("F1"))
    runner.launch(project, lambda pid, ev: None, lane="F2")
    assert runner.lanes_running(project) == {"F1", "F2"} and runner.is_running(project, "F1")
    with pytest.raises(RuntimeError, match="feature F1"):
        runner.launch(project, lambda pid, ev: None, lane="F1")
    with pytest.raises(RuntimeError, match="this project"):
        runner.launch(project, lambda pid, ev: None)
    runner.stop(project)  # stops every lane
    assert not runner.is_running(project) and done == ["F1"]
    gate.set()
    assert workqueue.wait_idle(pid=project)


def test_a_lane_reports_its_own_step(project):
    with store.in_feature(project, "F1"):
        runner.step(project, "worker", "Worker: TKT-1")
        runner.phase(project, "verifying", "QA of TKT-1")
    p = store.load(project)
    assert p["lanes"]["F1"]["step"] == "worker" and p["lanes"]["F1"]["status"] == "verifying"
    assert not p.get("orch") and p["status"] == "draft"  # the project's own status is untouched


def test_a_task_held_back_for_chats_says_so(project, monkeypatch):
    monkeypatch.setattr(config, "WORKERS", 2, raising=False)
    gate = threading.Event()
    runner.launch(project, lambda pid, ev: gate.wait(5), lane="F1")
    runner.launch(project, lambda pid, ev: None, lane="F2")
    assert workqueue.wait_idle(0.2, pid=project) is False  # F1 runs, F2 waits
    why = "waits for a free worker (1 of 2 busy, the last one is kept free for chats)"
    assert runner.lane_notes(project) == {"F2": why}
    row = next(r for r in workqueue.snapshot(project) if r["lane"] == "F2")
    assert row["state"] == "queued" and row["waits_for"] == why.removeprefix("waits for ")
    gate.set()
    assert workqueue.wait_idle(pid=project) and runner.lane_notes(project) == {}


def test_a_clash_names_the_work_it_waits_for():
    running = [item("a", TASK, 1, "running", lane="F1")]
    assert workqueue._waits_for(item("a", TASK, 2, lane="F1"), running, 5) == "task-1"
    assert workqueue._waits_for(item("a", TASK, 3, lane="F2"), running, 5) == ""  # only waits its turn
    assert workqueue._waits_for(item("a", CHAT, 4, writes=False), running, 2) == ""  # chats may take the last one


def test_on_done_runs_before_the_item_leaves_the_queue(project):
    seen = []

    def done():
        seen.append(workqueue.find(pid=project) is None)  # lookups no longer see it
        workqueue.submit(project, CHAT, "follow-up", lambda ev: seen.append("follow-up"))
    workqueue.submit(project, CHAT, "first", lambda ev: None, on_done=done)
    assert workqueue.wait_idle(pid=project)  # never idle between the item and the work on_done queued
    assert seen == [True, "follow-up"]


def test_a_cancelled_queued_item_still_runs_on_done(project):
    gate, seen = threading.Event(), []
    first = workqueue.submit(project, TASK, "busy", lambda ev: gate.wait(5))
    blocked = workqueue.submit(project, TASK, "second", lambda ev: None, on_done=lambda: seen.append("done"))
    workqueue.cancel(blocked)
    gate.set()
    assert workqueue.wait_idle(pid=project) and seen == ["done"] and first.state == "finishing"


def test_the_web_process_mirrors_the_engines_queue(monkeypatch):
    rows = [{"id": "Q-7", "pid": "calc", "kind": TASK, "label": "the loop", "session": None, "state": "running",
             "lane": "F1", "writes": True, "queued": 1.0, "started": 2.0},
            {"id": "Q-8", "pid": "calc", "kind": CHAT, "label": "chat", "session": "s1", "state": "queued",
             "lane": "", "writes": True, "queued": 3.0, "started": None}]
    monkeypatch.setattr(workqueue, "_items", [])
    workqueue.mirror(rows)
    assert runner.is_running("calc") and runner.is_running("calc", "F1") and not runner.is_running("other")
    assert workqueue.note(workqueue.find(session="s1")) == "waits for the loop"  # a writing chat waits for the task
    assert [r["id"] for r in workqueue.snapshot()] == ["Q-7", "Q-8"] and workqueue.snapshot()[0]["writes"] is True
    workqueue.mirror([])
    assert not runner.is_running("calc")


def test_nothing_is_queued_while_only_reading(monkeypatch):
    monkeypatch.setattr(workqueue, "_items", [])
    with store.reads_only(), pytest.raises(RuntimeError, match="only reads"):
        workqueue.submit("calc", TASK, "x", lambda ev: None)
    assert workqueue.find_all() == []


def test_a_parked_item_takes_no_worker():
    """Three features side by side: their jobs held three of five workers while they only waited for their leaves, so
    one leaf was built at a time."""
    lanes = [item("a", TASK, n, "running", lane=f"F{n}") for n in (1, 2, 3)]
    leaves = [item("a", TASK, n, lane=f"F{n - 3}/TKT-{n}") for n in (4, 5, 6)]
    one = item("a", TASK, 7, "running", lane="F1/TKT-7")
    assert workqueue.pick([*lanes, one, *leaves], 5) is None  # 4 of 5 busy, the last one is for chats
    for lane in lanes:
        lane.parked = True
    assert workqueue.pick([*lanes, one, *leaves], 5).label == "task-4"
    busy = [*lanes, one, *[item("a", TASK, n, "running", lane=f"L{n}") for n in (8, 9, 10)]]
    assert workqueue.pick([*busy, *leaves], 5) is None  # four working tasks: full again
    assert "4 of 5 busy" in workqueue._waits_for(leaves[0], busy, 5)


def test_a_job_that_parks_lets_the_jobs_it_queued_run(project, monkeypatch):
    monkeypatch.setattr(config, "WORKERS", 2, raising=False)  # one for chats, one for tasks: the parent would starve its own child
    done = threading.Event()
    seen = []

    def child(ev):
        seen.append("child")
        done.set()

    def parent(ev):
        workqueue.submit(project, TASK, "child", child, lane="F1/TKT-1")
        seen.append("waited in vain" if not done.wait(0.3) else "ran beside its parent")
        workqueue.park(True)
        seen.append("child ran" if done.wait(5) else "child starved")
        workqueue.park(False)

    workqueue.submit(project, TASK, "parent", parent, lane="F1")
    assert workqueue.wait_idle(10, project)
    assert seen == ["waited in vain", "child", "child ran"]
    workqueue.park(True)  # outside a queue item: nothing happens
