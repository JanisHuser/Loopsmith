"""One model at a time (LLM_SWAP): the GPU holds one model and the server loads the one a call names (llama-server in
router mode with --models-max 1, or Ollama). Switching costs a load, so models take turns:

- A claim is held for a whole agent run (agents/runtime.py) or a ticket's work (loop/features.py), not per call: a
  run's calls and the gaps between them stay on its model. Claims for the model whose turn it is go through; claims
  for another wait.
- The turn ends when the loaded model has no claim left, none waiting, and SWAP_LINGER passed since its last one; then
  the model with the most waiting claims gets it (chats first, ties go to the default model LLM_MODEL).
- A model whose turn lasted SWAP_MAX_HOLD takes no new claims while another waits (its running ones end first); so
  does one while a chat waits for another model.
- A thread that holds a claim and asks for another model (a worker whose tool asks the verifier) gives its claim up
  while it waits and takes it back afterwards: no thread waits on a turn while blocking it.
- A chat claim of the ask group is flexible: it takes the loaded model instead of waiting for its own.

A run placed on one server (workers.placed) takes part only when that is the default server (take_turn): a run on an
extra worker (LLM_WORKERS) never reaches the GPU, so it waits for no turn and holds none. When its worker goes away and
the run moves to the default server, it claims its model's turn there at that moment and keeps it to its end. A run
moves up from an extra worker to a free slot on the default only while its model's turn is open (admits()): it never
waits for a turn it did not need. Every
other call takes part, also one an extra worker may serve: when that worker is down it lands here. With LLM_SWAP off
every claim is free.
"""
import threading
import time
from collections import Counter, deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from . import config, workers


class Cancelled(Exception):
    """The run was stopped while it waited for its model's turn."""


class Arbiter:
    def __init__(self) -> None:
        self.cv = threading.Condition()
        self.current: str | None = None
        self.since = 0.0  # its turn began
        self.idle_since = 0.0  # its last claim ended
        self.served = 0  # claims its turn let in: a turn serves at least one before it can close
        self.held: Counter[str] = Counter()
        self.waiting: Counter[str] = Counter()
        self.urgent: Counter[str] = Counter()
        self.swaps = 0
        self.log: deque[dict] = deque(maxlen=50)
        self.local = threading.local()

    # ------------------------------------------------------------------ policy (called with cv held)
    def _others_wait(self) -> bool:
        return any(n for m, n in self.waiting.items() if m != self.current)

    def _closed(self, now: float) -> bool:
        """The loaded model takes no new claims: its turn is over as soon as its running ones end."""
        if not self.served or not self._others_wait():
            return False
        if any(n for m, n in self.urgent.items() if m != self.current):
            return True
        return now - self.since >= max(0, int(config.SWAP_MAX_HOLD))

    def _next(self, now: float) -> str | None:
        closed = self.current is not None and self._closed(now)
        wanted = [m for m, n in self.waiting.items() if n and not (closed and m == self.current)]
        if not wanted:
            return None
        return max(wanted, key=lambda m: (self.urgent[m], self.waiting[m], m == config.LLM_MODEL))

    def _switch(self, now: float) -> None:
        """Hand the turn on when the loaded model is done with it."""
        cur = self.current
        if cur is not None and (self.held[cur] or (self.waiting[cur] and not self._closed(now))):
            return
        if cur is not None and not self._closed(now) and now - self.idle_since < max(0, int(config.SWAP_LINGER)):
            return
        nxt = self._next(now)
        if nxt is None or nxt == cur:
            return
        self.log.append({"t": round(now, 1), "from": cur, "to": nxt, "waiting": dict(+self.waiting),
                         "held_for": round(now - self.since) if cur else 0})
        self.current, self.since, self.served = nxt, now, 0
        self.swaps += 1 if cur is not None else 0
        self.cv.notify_all()

    def _may(self, model: str, now: float) -> bool:
        if self.current is None:
            self.current, self.since = model, now
        return self.current == model and not self._closed(now)

    # ------------------------------------------------------------------ claims
    def _acquire(self, model: str, urgent: bool, cancel: Callable[[], bool] | None, now_ok: bool = False) -> None:
        with self.cv:
            now = time.time()
            if not now_ok and not self._may(model, now):
                self.waiting[model] += 1
                self.urgent[model] += int(urgent)
                try:
                    while True:
                        self._switch(time.time())
                        if self._may(model, time.time()):
                            break
                        if cancel and cancel():
                            raise Cancelled(f"stopped while waiting for {model}")
                        self.cv.wait(1)
                finally:
                    self.waiting[model] -= 1
                    self.urgent[model] -= int(urgent)
            self.held[model] += 1
            self.served += 1

    def _release(self, model: str) -> None:
        with self.cv:
            self.held[model] -= 1
            if not self.held[model]:
                self.idle_since = time.time()
            self.cv.notify_all()

    def _stack(self) -> list[str]:
        if not hasattr(self.local, "stack"):
            self.local.stack = []
        return self.local.stack

    @contextmanager
    def claim(self, model: str, urgent: bool = False, flexible: bool = False,
              cancel: Callable[[], bool] | None = None) -> Iterator[str]:
        """Hold `model`'s turn for the block; yields the model to call (a flexible claim's: the loaded one)."""
        stack = self._stack()
        if flexible:
            with self.cv:
                model = self.current or model
                if self.current is None:
                    self.current, self.since = model, time.time()
        if stack and stack[-1] == model:
            stack.append(model)
            try:
                yield model
            finally:
                stack.pop()
            return
        outer = stack[-1] if stack else None
        if outer is not None:
            self._release(outer)  # do not block the turn we wait for
        try:
            self._acquire(model, urgent, cancel, now_ok=flexible)
        except BaseException:
            if outer is not None:
                self._acquire(outer, False, None)
            raise
        stack.append(model)
        try:
            yield model
        finally:
            stack.pop()
            self._release(model)
            if outer is not None:
                self._acquire(outer, False, None)

    def state(self) -> dict:
        with self.cv:
            self._switch(time.time())
            return {"on": enabled(), "loaded": self.current, "since": round(self.since, 1),
                    "running": dict(+self.held), "waiting": dict(+self.waiting), "swaps": self.swaps,
                    "log": list(self.log)[-10:]}


arbiter = Arbiter()


def admits(model: str) -> bool:
    """A claim for `model` would go through now, without waiting (LLM_SWAP off, no model loaded yet, or `model`'s turn
    and still open). Changes nothing."""
    if not enabled():
        return True
    with arbiter.cv:
        cur = arbiter.current
        return cur is None or (cur == model and not arbiter._closed(time.time()))


def enabled() -> bool:
    return bool(config.LLM_SWAP)


def applies(role: str | None) -> bool:
    """Every call takes part while LLM_SWAP is on: the default server takes every role, so even a role an extra
    worker serves lands on it when that worker is down (a call outside the turns would make the server switch)."""
    return enabled()


def on_turns(w: workers.Worker) -> bool:
    """Calls to `w` take part in the model turns: it is the one-model server (the default) and LLM_SWAP is on."""
    return enabled() and workers.is_default(w)


def flexible(role: str | None, meter: dict | None) -> bool:
    """A chat of the ask group answers with whatever model is loaded."""
    return bool((meter or {}).get("session")) and workers.group_of(role) == "ask"


@contextmanager
def claim(role: str | None, model: str | None = None, meter: dict | None = None,
          cancel: Callable[[], bool] | None = None) -> Iterator[str]:
    """The turn of `model` (default: the role's) for the block when the role's calls go to the one-model server;
    otherwise free. Yields the model to call."""
    wanted = model or config.model_for(role)
    if not applies(role):
        yield wanted
        return
    with arbiter.claim(wanted, urgent=bool((meter or {}).get("session")), flexible=flexible(role, meter),
                       cancel=cancel) as m:
        yield m


def take_turn(p: workers.Placement, meter: dict | None = None) -> str:
    """The model a placed run calls. Placed on the one-model server, the run holds that model's turn from now to its
    end (claimed once, given back with the placement; may raise Cancelled while it waits); elsewhere it takes no part
    in the turns."""
    if p.turn or not on_turns(p.worker):
        return p.model
    p.model = p.hold(claim(p.role, p.model, meter, cancel=p.cancel))
    p.turn = True
    return p.model


def loaded() -> str | None:
    """The model whose turn it is (None: none yet, or LLM_SWAP is off)."""
    return arbiter.current if enabled() else None


def state() -> dict:
    return arbiter.state()
