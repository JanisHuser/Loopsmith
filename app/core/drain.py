"""Holding back new agent runs before a restart of the engine (an update), so that the restart interrupts none.

While a drain is on, the runs in flight go on to their end and no new one starts: a run that would start waits here.
Once none is in flight, whoever restarts the engine does so (GET /engine/drain says when), and a build that
RESUME_ON_START continues loses nothing. Five builder runs were in flight at every moment of the recipe manager's
build: every update stopped them, 11 runs and 2.7 hours of them in two days.

The state is the engine's memory only: a restart ends a drain, and so does MAX_SECONDS, so that a drain nobody ends
cannot hold a build for good. So does IDLE_SECONDS with nothing in flight: the restart was due and did not come (the
first drained update's script failed one line before it, and five runs waited until someone looked). Chats do not
wait (HOLD is the caller's), they are only counted as in flight. Nor does a run that a run in flight starts itself
(a worker's dispute asks the Verifier, in the worker's thread): the worker cannot end before it, so holding it back
would hold the drain. The recipe manager's TKT-137 and the Verifier it had asked waited for each other.
"""
import itertools
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

MAX_SECONDS = 3600
IDLE_SECONDS = 300
POLL = 1.0

_lock = threading.Lock()
_since: float | None = None
_idle: float | None = None  # since when nothing is in flight, while a drain is on
_active: dict[int, dict] = {}
_waiting: dict[int, dict] = {}
_ids = itertools.count(1)
_here = threading.local()  # depth: how many runs this thread is inside of


def begin() -> dict:
    """No agent run starts from now on."""
    global _since, _idle
    with _lock:
        if _since is None:
            _since, _idle = time.time(), None
    return state()


def end() -> dict:
    """Runs start again; the ones that waited go on."""
    global _since, _idle
    with _lock:
        _since = _idle = None
    return state()


def draining() -> bool:
    global _since, _idle
    now = time.time()
    with _lock:
        if _since is None:
            return False
        _idle = None if _active else _idle or now
        if now - _since > MAX_SECONDS or (_idle is not None and now - _idle > IDLE_SECONDS):
            _since = _idle = None
        return _since is not None


def state() -> dict:
    """{"draining", "since", "active": the runs in flight, "waiting": the runs held back}, each run as
    {"pid", "role", "since"}. Safe to restart: draining and nothing active."""
    on = draining()
    with _lock:
        return {"draining": on, "since": _since, "active": [dict(r) for r in _active.values()],
                "waiting": [dict(r) for r in _waiting.values()]}


@contextmanager
def run(pid: str, role: str, should_stop: Callable[[], bool] | None = None, hold: bool = True,
        on_hold: Callable[[], None] | None = None) -> Iterator[None]:
    """Around one agent run: it is in flight while the block runs. With `hold`, it first waits while a drain is on
    (until the drain ends or `should_stop` says so); `on_hold` is called once when it starts to wait. A run started
    inside a run of the same thread never waits."""
    key = next(_ids)
    entry = {"pid": pid, "role": role, "since": time.time()}
    depth = getattr(_here, "depth", 0)
    if hold and not depth and draining():
        with _lock:
            _waiting[key] = entry
        try:
            if on_hold is not None:
                on_hold()
            while draining() and not (should_stop is not None and should_stop()):
                time.sleep(POLL)
        finally:
            with _lock:
                _waiting.pop(key, None)
    with _lock:
        _active[key] = {**entry, "since": time.time()}
    _here.depth = depth + 1
    try:
        yield
    finally:
        _here.depth = depth
        with _lock:
            _active.pop(key, None)
