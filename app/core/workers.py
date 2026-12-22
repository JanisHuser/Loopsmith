"""LLM worker pool: the default endpoint (LLM_BASE_URL) plus the extra machines listed in LLM_WORKERS.

Every model call takes a free slot on the least busy worker that accepts the call's role; with no free slot it waits
(app/core/llm.py, chats first). A worker that cannot be reached is skipped for COOLDOWN seconds and the call goes to
the next one. Each LLM_WORKERS line is one worker:

    http://macbook.local:8080/v1  model=qwen2.5-coder-7b  roles=ask,review  slots=1  key=secret

model = the model that worker serves (empty: the model the role asks for); roles = Models-per-role groups it takes
(requirements, planning, builder, leaf, tests, review, ask; empty: all); slots = calls it runs at once; key = API key;
provider = the kind of AI system it is (app/core/providers: openai, anthropic; default openai); think=off = the model
answers without thinking first (a thinking model like qwen3 on a slow machine spends minutes per step on it).
The default endpoint (LLM_PROVIDER) takes every role, with LLM_PARALLEL slots (0 = no limit).

Slots per model: a server that says how many calls of a model it runs at once (llama-server in router mode: the
preset's --parallel, providers.slots) gives that model that many slots, counted per (server, model); one that does not
say keeps its server-wide slots (LLM_PARALLEL, slots=).

A run stays on one server (placed()): an agent run is placed when it starts, a free slot of its model on the default
server first, then another worker that takes its role, and all its calls go there (the server's prompt cache stays
warm, and core/swap.py knows whether the run takes part in the default server's model turns). The loop can keep a run
on the default server (only_default(), or placed(default_only=True)): a slow worker never holds others back. When the
run's server cannot be reached, the run moves (move()) and its next calls go to the new one. A run on an extra worker
moves to the default as soon as its model has a slot free there (promote()): the extra worker only takes the overflow.
"""
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import httpx

from . import config, providers

COOLDOWN = 60  # seconds an unreachable worker is skipped
GROUPS = ("requirements", "planning", "builder", "leaf", "tests", "review", "ask")
_OPTIONS = ("model", "roles", "slots", "key", "provider", "think")

_lock = threading.Lock()
_busy: dict[tuple[str, str], int] = {}  # (url, model) -> calls running
_runs: dict[tuple[str, str], int] = {}  # (url, model) -> agent runs placed there
_down: dict[str, float] = {}  # url -> skipped until


@dataclass(frozen=True)
class Worker:
    url: str
    model: str = ""
    key: str = ""
    roles: tuple[str, ...] = ()
    slots: int = 1  # 0 = no limit
    provider: str = providers.DEFAULT
    think: bool = True  # False: the provider asks the model not to think first (qwen3 on a slow machine)

    def accepts(self, role: str | None) -> bool:
        return not self.roles or group_of(role) in self.roles


def group_of(role: str | None) -> str:
    """'builder:T3' -> 'builder', 'chat-ask' -> 'ask': the Models-per-role group (see config.ROLE_KEYS)."""
    key = config.ROLE_KEYS.get((role or "").split(":")[0], "")
    return key.removeprefix("MODEL_").lower()


def _option(w: dict, line: str, token: str) -> None:
    name, _, val = token.partition("=")
    if name not in _OPTIONS or not val:
        raise ValueError(f"worker {line!r}: unknown option {token!r} (use {', '.join(o + '=' for o in _OPTIONS)})")
    if name == "slots":
        if not val.isdigit() or int(val) < 1:
            raise ValueError(f"worker {line!r}: slots must be a whole number of at least 1")
        w["slots"] = int(val)
    elif name == "roles":
        roles = tuple(r.strip() for r in val.split(",") if r.strip())
        bad = [r for r in roles if r not in GROUPS]
        if bad:
            raise ValueError(f"worker {line!r}: unknown role {', '.join(bad)} (use {', '.join(GROUPS)})")
        w["roles"] = roles
    elif name == "think":
        if val not in ("on", "off"):
            raise ValueError(f"worker {line!r}: think must be on or off")
        w["think"] = val == "on"
    elif name == "provider":
        if val not in providers.NAMES:
            raise ValueError(f"worker {line!r}: unknown provider {val!r} (use {', '.join(providers.NAMES)})")
        w["provider"] = val
    else:
        w[name] = val


def parse(text: str) -> list[Worker]:
    """One worker per line: a base URL, then name=value options. Blank lines and # comments are ignored."""
    out = []
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        url, *tokens = line.split()
        if not url.startswith(("http://", "https://")):
            raise ValueError(f"worker {line!r}: must start with an http:// or https:// base URL")
        w: dict = {"url": url.rstrip("/")}
        for token in tokens:
            _option(w, line, token)
        out.append(Worker(**w))
    return out


def _default() -> Worker:
    return Worker(url=config.LLM_BASE_URL.rstrip("/"), key=config.LLM_API_KEY,
                  slots=max(0, int(config.LLM_PARALLEL or 0)), provider=config.LLM_PROVIDER or providers.DEFAULT)


def _extra() -> list[Worker]:
    try:
        return parse(config.LLM_WORKERS)
    except ValueError:
        return []  # the Settings page refuses such a value; one from the environment is ignored (status shows why)


def pool() -> list[Worker]:
    """The default endpoint first, then the extra workers; a URL listed twice counts once (the default wins)."""
    seen, out = set(), []
    for w in [_default(), *_extra()]:
        if w.url not in seen:
            seen.add(w.url)
            out.append(w)
    return out


def able(role: str | None, skip: set[str] | None = None) -> list[Worker]:
    """Workers that take `role`, leaving out the URLs in `skip` (those that already failed this call)."""
    return [w for w in pool() if w.accepts(role) and w.url not in (skip or set())]


def default_url() -> str:
    return config.LLM_BASE_URL.rstrip("/")


def is_default(w: Worker) -> bool:
    return w.url == default_url()


def model_slots(w: Worker, model: str, ask: bool = True) -> int | None:
    """The calls of `model` `w` runs at once when the server says so (llama-server's router: the preset's --parallel);
    None: it does not say, or servers are not asked (CONTEXT_FROM_SERVER), and the worker's own slots count.
    ask=False: only what it said before (no request: taking a slot never waits for a server)."""
    if not config.CONTEXT_FROM_SERVER:
        return None
    if not ask:
        return providers.known_slots(w.url).get(model)
    try:
        return providers.slots(w.provider, w, w.key or config.LLM_API_KEY, model, 3)
    except (httpx.HTTPError, ValueError, providers.LLMError):
        return None


def _limit(w: Worker, model: str) -> tuple[int, bool]:
    """The slots `model` has on `w` (0 = no limit) and whether they are its own (else they are the server's)."""
    n = model_slots(w, model, ask=False)
    return (n, True) if n else (w.slots, False)


def _taken(counts: dict[tuple[str, str], int], w: Worker, model: str, own: bool) -> int:
    if own:
        return counts.get((w.url, model), 0)
    return sum(n for (url, _), n in counts.items() if url == w.url)


def _busy_of(w: Worker, model: str) -> tuple[int, int]:
    """(calls running, slots) of `model` on `w`: per model when the server says, else the whole server's."""
    limit, own = _limit(w, model)
    return _taken(_busy, w, model, own), limit


def _load(w: Worker, model: str) -> float:
    busy, limit = _busy_of(w, model)
    return busy / limit if limit else busy / (busy + 1)


def try_acquire(role: str | None, skip: set[str] | None = None, model: str | None = None,
                only: str | None = None) -> Worker | None:
    """Take a slot on the least busy worker for `role` that has one free; None when all are full (wait and retry).
    model: the model the call asks for (a worker that names its own serves that one); only: the URL the call must go
    to (its run is placed there).

    Workers marked down are only used when every able worker is down. Ties go by pool order, the default first."""
    with _lock:
        w = _pick(role, skip, model, only)
        if w is not None:
            k = (w.url, _served_model(w, role, model))
            _busy[k] = _busy.get(k, 0) + 1
        return w


def peek(role: str | None, skip: set[str] | None = None, model: str | None = None,
         only: str | None = None) -> Worker | None:
    """The worker try_acquire would give the call now, without taking its slot (llm.Gate: who goes first)."""
    with _lock:
        return _pick(role, skip, model, only)


def _pick(role: str | None, skip: set[str] | None, model: str | None, only: str | None) -> Worker | None:
    now = time.time()
    candidates = [w for w in able(role, skip) if only is None or w.url == only]
    up = [w for w in candidates if _down.get(w.url, 0) <= now]

    def free(w: Worker) -> bool:
        busy, limit = _busy_of(w, _served_model(w, role, model))
        return not limit or busy < limit
    ready = [w for w in (up or candidates) if free(w)]
    if not ready:
        return None
    return min(ready, key=lambda x: _load(x, _served_model(x, role, model)))


def release(w: Worker, model: str | None = None, role: str | None = None) -> None:
    """Give back the slot try_acquire took on `w` for the same role and model."""
    with _lock:
        k = (w.url, _served_model(w, role, model))
        if not _busy.get(k):  # taken under another name: give back one of the server's
            k = next((key for key, n in _busy.items() if key[0] == w.url and n), k)
        _busy[k] = max(0, _busy.get(k, 0) - 1)


def mark_down(w: Worker) -> None:
    with _lock:
        _down[w.url] = time.time() + COOLDOWN


def mark_up(w: Worker) -> None:
    with _lock:
        _down.pop(w.url, None)


def _per_model(w: Worker) -> list[dict]:
    """Every model `w` has slots of its own for, runs a call of or has a run placed for: busy calls, slots (0 = no
    limit), placed runs, and whether the slots are the model's own (the server says) or the whole server's."""
    models = set(providers.known_slots(w.url)) if config.CONTEXT_FROM_SERVER else set()
    models |= {m for (url, m), n in [*_busy.items(), *_runs.items()] if url == w.url and n}
    rows = []
    for m in sorted(models):
        limit, own = _limit(w, m)
        rows.append({"model": m, "busy": _taken(_busy, w, m, own), "slots": limit, "own": own,
                     "runs": _runs.get((w.url, m), 0)})
    return rows


def status() -> dict:
    """For the Debug page: every worker, what it takes, how many calls it runs now and whether it is skipped; per
    model its busy slots and the runs placed on it."""
    now = time.time()
    error = ""
    try:
        parse(config.LLM_WORKERS)
    except ValueError as e:
        error = str(e)
    with _lock:
        rows = [{"url": w.url, "provider": w.provider, "model": w.model, "roles": list(w.roles), "slots": w.slots,
                 "busy": sum(n for (url, _), n in _busy.items() if url == w.url), "down": _down.get(w.url, 0) > now,
                 "per_model": _per_model(w)} for w in pool()]
    return {"workers": rows, "error": error}


def _served_model(w: Worker, role: str | None, model: str | None = None) -> str:
    return w.model or model or config.model_for(role)


def _probe_one(w: Worker, timeout: float) -> dict:
    """Ask one server for its models: reachable or not, and whether it has the models its roles will ask for."""
    key = w.key or config.LLM_API_KEY
    try:
        available = providers.get(w.provider).models(w, key, timeout)
    except (httpx.HTTPError, ValueError, providers.LLMError) as e:
        return {"ok": False, "error": str(e)[:200], "available": []}
    groups = w.roles or GROUPS
    wanted = {_served_model(w, _role_of(g)) for g in groups}
    windows = {m: _window(w, key, m, timeout) for m in sorted(wanted)}
    for m in wanted:
        model_slots(w, m)  # asked now, so status() shows each model's slots
    return {"ok": True, "error": "", "available": available, "missing": sorted(m for m in wanted if m not in available),
            "windows": windows}


def _window(w: Worker, key: str, model: str, timeout: float) -> int | None:
    """The window `w` gives `model`; None when unknown or when servers are not asked (CONTEXT_FROM_SERVER)."""
    if not config.CONTEXT_FROM_SERVER:
        return None
    try:
        return providers.window(w.provider, w, key, model, timeout)
    except (httpx.HTTPError, ValueError, providers.LLMError):
        return None


def windows(role: str | None) -> list[int | None]:
    """The context windows of the servers that take `role`, for the model each gives it (None: unknown). Asked at
    every step of a run (llm.context_budget), so it also keeps each model's slots fresh (model_slots)."""
    out = []
    for w in able(role):
        model = _served_model(w, role or "")
        out.append(_window(w, w.key or config.LLM_API_KEY, model, 3))
        model_slots(w, model)
    return out


def _role_of(group: str) -> str:
    """A role name of a Models-per-role group, for config.model_for (e.g. 'review' -> 'reviewer')."""
    key = f"MODEL_{group.upper()}"
    return next(r for r, k in config.ROLE_KEYS.items() if k == key)


def serves(w: Worker, group: str, available: list[str] | None = None) -> bool:
    """Whether `w` serves the model the role group `group` is configured with: it takes the group (its roles name it,
    or it has none) and it runs that model (it names the same one, or none). available: the models the server says it
    has (probe); then a server that names no model serves the group only when it has the group's model."""
    if w.roles and group not in w.roles:
        return False
    wanted = config.model_for(_role_of(group))
    if w.model:
        return w.model == wanted
    return available is None or wanted in available


def unserved(groups: tuple[str, ...] | list[str] = GROUPS, available: dict[str, list[str]] | None = None) -> list[str]:
    """The role groups whose configured model no worker serves: their calls go to a server that runs another model,
    or to none (the Models page warns about them). available: url -> the models that server reported (probe); a
    server missing from it was not reachable and serves nothing."""
    def ok(w: Worker, g: str) -> bool:
        if available is None:
            return serves(w, g)
        return w.url in available and serves(w, g, available[w.url])
    servers = pool()
    return [g for g in groups if not any(ok(w, g) for w in servers)]


def probe(timeout: float = 3) -> list[dict]:
    """For the Models page: every server as in status(), checked live, with the model each of its roles gets."""
    servers = pool()
    with ThreadPoolExecutor(max_workers=max(1, len(servers))) as ex:
        checks = list(ex.map(lambda w: _probe_one(w, timeout), servers))
    rows = {r["url"]: r for r in status()["workers"]}
    out = []
    for w, check in zip(servers, checks, strict=True):
        models = {g: _served_model(w, _role_of(g)) for g in (w.roles or GROUPS)}
        out.append({**rows.get(w.url, {}), **check, "default": w.url == config.LLM_BASE_URL, "models": models})
    return out


def reset() -> None:
    """Forget busy counts, placed runs and down marks (tests)."""
    with _lock:
        _busy.clear()
        _runs.clear()
        _down.clear()
    providers.forget()


# --------------------------------------------------------------------------- a run stays on one server
@dataclass
class Placement:
    """Where one agent run sends all its calls (placed()). turn: it holds its model's turn on the one-model server
    (core/swap.py take_turn); what it holds for the run is in `stack`, given back when the run ends."""
    role: str | None
    model: str
    worker: Worker
    default_only: bool = False
    cancel: Callable[[], bool] | None = None  # the run was stopped (while it waits for its model's turn)
    turn: bool = False
    moves: int = 0
    stack: ExitStack = field(default_factory=ExitStack)

    def hold(self, cm: AbstractContextManager) -> Any:
        """Enter `cm` for the rest of the run."""
        return self.stack.enter_context(cm)


_placement: ContextVar[Placement | None] = ContextVar("placement", default=None)
_only_default: ContextVar[bool] = ContextVar("only_default", default=False)


@contextmanager
def only_default(on: bool = True) -> Iterator[None]:
    """Runs started in the block are placed on the default server only (the loop: a leaf others depend on must not go
    to a slow worker)."""
    token = _only_default.set(on)
    try:
        yield
    finally:
        _only_default.reset(token)


def _choose(role: str | None, model: str, default_only: bool, skip: set[str] | None = None) -> Worker | None:
    """The server for a run: the default when its model has a slot free there (runs placed and calls running count),
    then the next worker in pool order that takes the role and has one; all full: the default (the calls wait for a
    slot there, llm.Gate). Workers marked down only when all are."""
    now = time.time()
    with _lock:
        candidates = [w for w in able(role, skip) if not default_only or is_default(w)]
        up = [w for w in candidates if _down.get(w.url, 0) <= now] or candidates
        if not up:
            return None
        roomy = [w for w in up if _room(w, role, model)]
        return roomy[0] if roomy else next((w for w in up if is_default(w)), up[0])


def _room(w: Worker, role: str | None, model: str) -> bool:
    """`w` has a slot free for a run of `role` asking for `model` (runs placed and calls running count; _lock held)."""
    m = _served_model(w, role, model)
    limit, own = _limit(w, m)
    return not limit or max(_taken(_runs, w, m, own), _taken(_busy, w, m, own)) < limit


def _count(p: Placement, n: int) -> None:
    with _lock:
        k = (p.worker.url, _served_model(p.worker, p.role, p.model))
        _runs[k] = max(0, _runs.get(k, 0) + n)


@contextmanager
def placed(role: str | None, model: str | None = None, *, default_only: bool | None = None,
           cancel: Callable[[], bool] | None = None) -> Iterator[Placement | None]:
    """Place a run of `role` on one server for the block: every call of that role inside goes there (llm.chat).
    default_only: only the default server (None: as only_default() says). Yields None when no server takes the role
    (its calls say so)."""
    wanted = model or config.model_for(role)
    keep = _only_default.get() if default_only is None else default_only
    for each in able(role):
        model_slots(each, _served_model(each, role, wanted))  # fresh before choosing, outside the lock
    w = _choose(role, wanted, keep)
    if w is None:
        yield None
        return
    p = Placement(role=role, model=wanted, worker=w, default_only=keep, cancel=cancel)
    _count(p, 1)
    token = _placement.set(p)
    try:
        with p.stack:
            yield p
    finally:
        _placement.reset(token)
        _count(p, -1)


def placement_for(role: str | None) -> Placement | None:
    """The placement of the run a call of `role` belongs to; None for a call outside a run of that role (another
    role's call inside a run, ask_json, a chat turn without a run): it goes to any able server as before."""
    p = _placement.get()
    return p if p is not None and p.role == role else None


def move(p: Placement, failed: Worker) -> bool:
    """`failed` (the run's server) cannot be reached: place the run elsewhere for its next calls. False when no other
    server takes it."""
    w = _choose(p.role, p.model, p.default_only, {failed.url})
    if w is None or w.url == failed.url:
        return False
    _count(p, -1)
    p.worker, p.moves = w, p.moves + 1
    _count(p, 1)
    return True


def promote(p: Placement) -> bool:
    """A run on an extra worker moves to the default server once its model has a slot free there: it was placed on
    the slower machine only because the default was full, and stays there no longer than that (llm.py asks before
    each call, when the default's model turn would not make it wait). Never back: a run on the default stays."""
    if is_default(p.worker):
        return False
    target = next((w for w in able(p.role) if is_default(w)), None)
    if target is None or _down.get(target.url, 0) > time.time():
        return False
    with _lock:
        if not _room(target, p.role, p.model):
            return False
        k = (p.worker.url, _served_model(p.worker, p.role, p.model))
        _runs[k] = max(0, _runs.get(k, 0) - 1)
        p.worker, p.moves = target, p.moves + 1
        k = (target.url, _served_model(target, p.role, p.model))
        _runs[k] = _runs.get(k, 0) + 1
    return True
