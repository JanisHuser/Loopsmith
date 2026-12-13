"""Sandbox leases (no LLM): an agent requests a sandbox when it needs one, and gives it back when it is done.

An agent run (app/agents/runtime.py) acts as a holder ("builder:TKT-4", "reviewer:REQ-15", a chat). Nothing is
leased while it only reads; its first shell command (shell.run_shell) requests the sandbox of the workspace it works in
(the project's main workspace, a feature's clone, the user's demo; dev or prod profile), and the lease stays with
the holder until its run ends, so the Sandboxes page can show who works where. A command outside an agent run (the
loop's own setup, checks and run gate) holds a lease for that command only.

At most SANDBOX_MAX sandboxes are in use at once, over all projects (0 = no limit). A holder that would take one more
waits until one is given back: it is shown as waiting, and its run's stop ends the wait. A holder that already holds a
lease never waits for a second one (the run gate inside a worker's run), so two holders can never wait for each
other. The limit applies only when sandboxes are on; the leases are recorded either way.

Each sandbox keeps its latest commands (who, what, exit code), the steps the page lists.

A sandbox nobody holds can be removed while idle (app/workspace/idle.py): claim_idle marks it, and a holder that
requests it meanwhile waits until removed() says it is gone, then gets a new one. hold() keeps a sandbox leased for a
whole block (a prod sandbox from its creation to its removal), so nothing removes it in between.
"""
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from ..core import config

HISTORY = 8
OUTPUT_CHARS = 8000  # how much of a command's output is kept for the console view


class Stopped(Exception):
    """The holder's run was stopped while it waited for a sandbox."""


@dataclass
class Holder:
    pid: str
    label: str
    should_stop: Callable[[], bool] = lambda: False
    since: float = field(default_factory=time.time)
    boxes: set[str] = field(default_factory=set)  # the sandboxes it leased


@dataclass
class Box:
    """A sandbox in use or used lately: pid, the workspace (box: '' main, a feature id, 'demo') and profile."""
    pid: str
    box: str
    profile: str
    holders: dict[int, Holder] = field(default_factory=dict)  # id(holder) -> holder
    waiting: dict[int, Holder] = field(default_factory=dict)
    history: deque = field(default_factory=lambda: deque(maxlen=HISTORY))
    last_used: float = 0.0
    removing: bool = False  # being removed as idle: holders wait until it is gone


_cv = threading.Condition()
_boxes: dict[str, Box] = {}  # sandbox name -> what it holds
_holder: ContextVar[Holder | None] = ContextVar("sandbox_holder", default=None)


def limit() -> int:
    return max(0, int(config.SANDBOX_MAX or 0))


def _in_use() -> int:
    return sum(1 for b in _boxes.values() if b.holders)


def in_use() -> int:
    """How many sandboxes are leased right now, over all projects."""
    with _cv:
        return _in_use()


@contextmanager
def acting_as(pid: str, label: str, should_stop: Callable[[], bool] = lambda: False) -> Iterator[Holder]:
    """Commands inside the block lease their sandbox for `label` (an agent run) until the block ends. A run inside
    another run of the same project keeps the outer holder."""
    outer = _holder.get()
    if outer is not None and outer.pid == pid:
        yield outer
        return
    h = Holder(pid, label, should_stop)
    token = _holder.set(h)
    try:
        yield h
    finally:
        _holder.reset(token)
        _release(h)


def _release(h: Holder) -> None:
    with _cv:
        for name in h.boxes:
            box = _boxes.get(name)
            if box:
                box.holders.pop(id(h), None)
                box.last_used = time.time()
        h.boxes.clear()
        _cv.notify_all()


def _acquire(name: str, box: Box, h: Holder, capped: bool) -> None:
    """Lease `box` to h, waiting while the limit is reached (not for a holder that holds one already)."""
    with _cv:
        if id(h) in box.holders:
            return
        box.waiting[id(h)] = h
        try:
            while box.removing:
                if h.should_stop():
                    raise Stopped(f"stopped while waiting for a sandbox ({name})")
                _cv.wait(1)
            while capped and limit() and not box.holders and not h.boxes and _in_use() >= limit():
                if h.should_stop():
                    raise Stopped(f"stopped while waiting for a sandbox ({name})")
                _cv.wait(1)
        finally:
            box.waiting.pop(id(h), None)
        box.holders[id(h)] = h
        h.boxes.add(name)
        box.last_used = time.time()


@contextmanager
def use(name: str, pid: str, box: str, profile: str, command: str, capped: bool = True) -> Iterator[None]:
    """Around one command in sandbox `name`: the current holder leases it (and keeps it), or a holder for just this
    command is made ("run gate" for the prod profile, else "loop"). capped: the SANDBOX_MAX limit applies."""
    cur = _holder.get()
    own = cur is None or cur.pid != pid
    h = Holder(pid, "run gate" if profile == "prod" else "loop") if cur is None or own else cur
    with _cv:
        b = _boxes.setdefault(name, Box(pid, box, profile))
    _acquire(name, b, h, capped)
    entry = {"t": round(time.time(), 1), "by": h.label, "cmd": _headline(command), "exit": None,
             "out": ""}
    with _cv:
        b.history.append(entry)
    try:
        yield
    finally:
        if own:
            _release(h)


@contextmanager
def hold(name: str, pid: str, box: str, profile: str, label: str) -> Iterator[None]:
    """Keep sandbox `name` leased for the whole block: by the current holder (an agent run), else by one for `label`.
    When the block ends the lease is given back, also by an agent run that goes on."""
    cur = _holder.get()
    h = cur if cur is not None and cur.pid == pid else Holder(pid, label)
    with _cv:
        b = _boxes.setdefault(name, Box(pid, box, profile))
        had = id(h) in b.holders
    _acquire(name, b, h, True)
    try:
        yield
    finally:
        if not had:
            with _cv:
                b.holders.pop(id(h), None)
                h.boxes.discard(name)
                b.last_used = time.time()
                _cv.notify_all()


def claim_idle(name: str, pid: str, box: str, profile: str, idle: float, now: float | None = None) -> bool:
    """Mark sandbox `name` as being removed if nobody holds or waits for it and it was last used `idle` seconds ago
    or longer. A sandbox not seen before counts as used now, so a restart does not remove everything at once."""
    now = time.time() if now is None else now
    with _cv:
        b = _boxes.get(name)
        if b is None:
            _boxes[name] = Box(pid, box, profile, last_used=now)
            return False
        if b.holders or b.waiting or b.removing or now - (b.last_used or now) < idle:
            if not b.last_used:
                b.last_used = now
            return False
        b.removing = True
        return True


def removed(name: str) -> None:
    """The sandbox claimed with claim_idle is gone (or stays, if removing failed): holders may request it again."""
    with _cv:
        b = _boxes.get(name)
        if b:
            b.removing = False
            b.last_used = time.time()
        _cv.notify_all()


def _headline(command: str) -> str:
    """The line of a command worth showing: the first that is not setup (export, cd), else the first."""
    lines = [ln.strip() for ln in command.strip().splitlines() if ln.strip()]
    real = [ln for ln in lines if not ln.startswith(("export ", "cd ", "set -"))]
    return (real or lines or [""])[0][:160]


def record_exit(name: str, code: int, out: str = "") -> None:
    """The exit code and the end of the output of the latest command in `name`."""
    with _cv:
        b = _boxes.get(name)
        if b and b.history:
            b.history[-1].update(exit=code, out=out[-OUTPUT_CHARS:])


def transcript(name: str) -> list[dict]:
    """The latest commands in `name` with their output, oldest first."""
    with _cv:
        b = _boxes.get(name)
        return [dict(e) for e in b.history] if b else []


def forget(pid: str, box: str | None = None) -> None:
    """Drop what is known of the project's sandboxes (of one workspace when box is given) that nobody holds."""
    with _cv:
        for name in [n for n, b in _boxes.items() if b.pid == pid and (box is None or b.box == box)
                     and not b.holders and not b.waiting]:
            del _boxes[name]


def snapshot(pid: str) -> list[dict]:
    """The project's sandboxes in use or used lately: holders, waiting holders and the latest commands."""
    with _cv:
        return [{"name": n, "box": b.box, "profile": b.profile,
                 "holders": [{"label": h.label, "since": round(h.since, 1)} for h in b.holders.values()],
                 "waiting": [h.label for h in b.waiting.values()],
                 "history": [{k: v for k, v in e.items() if k != "out"} for e in reversed(b.history)],
                 "last_used": round(b.last_used, 1)}
                for n, b in sorted(_boxes.items()) if b.pid == pid]
