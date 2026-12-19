"""The work queue: chat turns and loop tasks wait in one queue, and workers pick them up.

  item kinds  chat – one turn of a chat (app/chat/sessions.py)
              task – a loop job: the build loop, a draft, the Realist, a worker on one ticket (runner.launch)

Picking order: chats before tasks, then first come, first served. An item starts only when it does not clash with
work already running on the same project:
  - a project runs one task at a time (the loop owns the repo while it works), except tasks in different lanes: a
    lane is one feature, built in its own clone and sandbox (app/workspace/clones.py), so features run side by side;
  - a chat that writes to the project (requirements, build, mockup) does not run beside the project's task, or the
    two would overwrite each other's work; it waits, and goes first as soon as the task ends. Chats that only read
    (ask, implementation) run beside it.
config.WORKERS workers run items. A task never takes the last free worker, so a chat always finds one; the model
calls themselves are ordered the same way (chats first) in core/llm.py. A running task that only waits for the jobs it
queued (a feature's job while its leaves are built, `park`) takes no worker: with three features side by side their
jobs held three of five workers, and one leaf was built at a time.

Only the engine runs the queue. The web process (app/web/) keeps a mirror of it, from the engine's snapshot
(`mirror`), so what it reads (a project's job running or queued, a chat busy, why an item waits) is the engine's
queue; it never queues work itself.
"""
import itertools
import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field

from ..core import config, store

CHAT, TASK = "chat", "task"
_PRIORITY = {CHAT: 0, TASK: 1}


@dataclass
class Item:
    pid: str
    kind: str
    label: str
    run: Callable[[threading.Event], None]  # called with the item's stop event
    writes: bool = True  # changes the project (repo, project.json): clashes with the project's task
    session: str | None = None  # the chat this turn belongs to
    on_cancel: Callable[[], None] | None = None  # called when the item is stopped before it started
    on_done: Callable[[], None] | None = None  # called after the item ran or was cancelled, once it left the queue
    id: str = ""
    lane: str = ""  # a task's feature: tasks of one project in different lanes run side by side
    state: str = "queued"  # queued | running | finishing (ended; its on_done runs, then it leaves the queue)
    queued: float = field(default_factory=time.time)
    started: float | None = None
    stop: threading.Event = field(default_factory=threading.Event)
    parked: bool = False  # running, but only waiting for jobs it queued: it takes no worker (park)


_cv = threading.Condition()
_items: list[Item] = []  # queued and running, in arrival order
_workers: list[threading.Thread] = []
_ids = itertools.count(1)
_current = threading.local()  # .item: the item the calling worker thread runs


def workers() -> int:
    return max(1, int(config.WORKERS or 1))


def park(on: bool) -> None:
    """The item the calling thread runs only waits for jobs it queued (on), or works again (off): while parked it
    counts as no worker, so the jobs it waits for can run. Outside a queue item: nothing."""
    item = getattr(_current, "item", None)
    if item is None or item.parked == on:
        return
    with _cv:
        item.parked = on
        _start_workers()
        _cv.notify_all()


def _threads() -> int:
    """Called with _cv held: the worker threads there should be, one more for every parked item."""
    return workers() + sum(1 for i in _items if i.state == "running" and i.parked)


def submit(pid: str, kind: str, label: str, run: Callable[[threading.Event], None], *, writes: bool = True,
           session: str | None = None, on_cancel: Callable[[], None] | None = None,
           on_done: Callable[[], None] | None = None, lane: str = "") -> Item:
    """Queue an item; a worker runs it when its turn comes."""
    if kind not in _PRIORITY:
        raise ValueError(f"unknown kind {kind!r}")
    store.writable()  # the web process (reads only) never queues work
    item = Item(pid, kind, label, run, writes, session, on_cancel, on_done, id=f"Q-{next(_ids)}", lane=lane)
    with _cv:
        _items.append(item)
        _start_workers()
        _cv.notify_all()
    store.emit(pid, "queue", f"queued: {label}", item=item.id, queue_kind=kind, **({"session": session} if session
                                                                                     else {}))
    return item


def cancel(item: Item) -> None:
    """Stop an item: a queued one leaves the queue (and its on_cancel runs), a running one gets its stop event."""
    with _cv:
        queued = item.state == "queued" and item in _items
        if queued:
            item.state = "finishing"
        item.stop.set()
        _cv.notify_all()
    if queued:
        if item.on_cancel:
            item.on_cancel()
        _finish(item)


def find(pid: str | None = None, kind: str | None = None, session: str | None = None,
         lane: str | None = None) -> Item | None:
    """The first queued or running item matching every given field."""
    found = find_all(pid, kind, session, lane)
    return found[0] if found else None


def find_all(pid: str | None = None, kind: str | None = None, session: str | None = None,
             lane: str | None = None) -> list[Item]:
    """Every queued or running item matching every given field, in arrival order."""
    with _cv:
        return [i for i in _items if i.state != "finishing" and (pid is None or i.pid == pid)
                and (kind is None or i.kind == kind) and (session is None or i.session == session)
                and (lane is None or i.lane == lane)]


def snapshot(pid: str | None = None) -> list[dict]:
    """The queue as the UI shows it: running items first, then the queued ones in the order they will be picked."""
    with _cv:
        running = [i for i in _items if i.state == "running"]
        waiting = sorted((i for i in _items if i.state == "queued"), key=_order)
        rows = [_row(i, n, running, workers()) for n, i in enumerate(running + waiting)]
    return [r for r in rows if pid is None or r["pid"] == pid]


def note(item: Item) -> str:
    """Why a queued item has not started yet, in words."""
    with _cv:
        running = [i for i in _items if i.state == "running"]
        if item.state == "running":
            return "running"
        why = _waits_for(item, running, workers())
        if why:
            return f"waits for {why}"
        ahead = sum(1 for i in _items if i.state == "queued" and _order(i) < _order(item))
        return f"{ahead} ahead in the queue" if ahead else "next in the queue"


def wait_idle(timeout: float = 5.0, pid: str | None = None) -> bool:
    """Block until nothing (of this project) is queued or running. For tests and shutdown."""
    end = time.time() + timeout
    with _cv:
        while any(pid is None or i.pid == pid for i in _items):
            left = end - time.time()
            if left <= 0:
                return False
            _cv.wait(left)
    return True


# --------------------------------------------------------------------------- picking
def _order(i: Item) -> tuple:
    return _PRIORITY[i.kind], i.queued, int(i.id[2:])


def _waits_for(i: Item, running: list[Item], limit: int) -> str:
    """What a queued item waits for, in words: work it clashes with, or the worker pick keeps free for chats; ''
    when it only waits its turn."""
    blocker = next((r for r in running if _clash(i, r)), None)
    if blocker:
        return blocker.label
    busy = [r for r in running if not r.parked]
    if i.kind == TASK and limit > 1 and len(busy) == limit - 1:
        return f"a free worker ({len(busy)} of {limit} busy, the last one is kept free for chats)"
    return ""


def _row(i: Item, n: int, running: list[Item], limit: int) -> dict:
    return {"id": i.id, "pid": i.pid, "kind": i.kind, "label": i.label, "session": i.session, "state": i.state,
            "lane": i.lane, "writes": i.writes, "parked": i.parked, "queued": round(i.queued, 1),
            "started": i.started and round(i.started, 1), "position": n,
            "waits_for": _waits_for(i, running, limit) if i.state == "queued" else ""}


def _idle(_stop: threading.Event) -> None:
    """What a mirrored item would run: nothing, the engine runs it."""


def mirror(rows: list[dict]) -> None:
    """Become a mirror of the engine's queue: its snapshot rows replace this process's items. Only for the web
    process, which runs no work: in the engine they would replace the real items."""
    items = [Item(r["pid"], r["kind"], r["label"], _idle, bool(r.get("writes", True)), r.get("session"), id=r["id"],
                  lane=r.get("lane") or "", state=r["state"], queued=r["queued"], started=r.get("started"),
                  parked=bool(r.get("parked")))
             for r in rows if r.get("kind") in _PRIORITY]
    with _cv:
        _items[:] = items


def _clash(a: Item, b: Item) -> bool:
    """True when a cannot run while b runs."""
    if a.pid != b.pid or a is b:
        return False
    if a.kind == TASK and b.kind == TASK:
        return not (a.lane and b.lane and a.lane != b.lane)
    return (a.kind == TASK and b.kind == CHAT and b.writes) or (a.kind == CHAT and a.writes and b.kind == TASK)


def pick(items: list[Item], limit: int) -> Item | None:
    """The next queued item to run, or None (pure: the rules above, over the given items)."""
    running = [i for i in items if i.state == "running"]
    busy = [i for i in running if not i.parked]  # a parked item only waits for the jobs it queued
    if len(busy) >= limit:
        return None
    tasks_allowed = limit == 1 or len(busy) < limit - 1  # keep one worker free for chats
    for i in sorted((i for i in items if i.state == "queued"), key=_order):
        if i.kind == TASK and not tasks_allowed:
            continue
        if not any(_clash(i, r) for r in running):
            return i
    return None


def _start_workers() -> None:
    """Called with _cv held: start workers up to config.WORKERS (and one more for every parked item)."""
    _workers[:] = [t for t in _workers if t.is_alive()]
    for _ in range(_threads() - len(_workers)):
        t = threading.Thread(target=_work, name=f"queue-worker-{len(_workers) + 1}", daemon=True)
        _workers.append(t)
        t.start()


def _work() -> None:
    while True:
        with _cv:
            while True:
                if len([t for t in _workers if t.is_alive()]) > _threads():
                    _workers.remove(threading.current_thread())  # WORKERS was lowered, or an item works again
                    return
                item = pick(_items, workers())
                if item:
                    item.state, item.started = "running", time.time()
                    break
                _cv.wait(5)
        _current.item = item
        try:
            item.run(item.stop)
        except Exception as e:  # the runners report their own errors; this is the last safety net
            store.emit(item.pid, "error", f"{item.label}: {e}\n{traceback.format_exc()[-1500:]}")
        finally:
            _current.item = None
            with _cv:
                item.parked = False
                item.state = "finishing"
                _cv.notify_all()
            _finish(item)


def _finish(item: Item) -> None:
    """Run the item's on_done, then let it leave the queue. Until then wait_idle still counts it, so work that
    on_done queues (a chat's waiting messages) never leaves a moment in which the project looks idle."""
    try:
        if item.on_done:
            item.on_done()
    except Exception as e:  # a listener must not stop the worker
        store.emit(item.pid, "error", f"after {item.label}: {e}")
    finally:
        with _cv:
            if item in _items:
                _items.remove(item)
            _cv.notify_all()
