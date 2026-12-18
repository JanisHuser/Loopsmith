"""LLM worker pool: the default endpoint (LLM_BASE_URL) plus the extra machines listed in LLM_WORKERS.

Every model call takes a free slot on the least busy worker that accepts the call's role; with no free slot it waits
(app/core/llm.py, chats first). A worker that cannot be reached is skipped for COOLDOWN seconds and the call goes to
the next one. Each LLM_WORKERS line is one worker:

    http://macbook.local:8080/v1  model=qwen2.5-coder-7b  roles=ask,review  slots=1  key=secret

model = the model that worker serves (empty: the model the role asks for); roles = Models-per-role groups it takes
(requirements, planning, builder, leaf, tests, review, ask; empty: all); slots = calls it runs at once; key = API key;
provider = the kind of AI system it is (app/core/providers: openai, anthropic; default openai).
The default endpoint (LLM_PROVIDER) takes every role, with LLM_PARALLEL slots (0 = no limit).
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx

from . import config, providers

COOLDOWN = 60  # seconds an unreachable worker is skipped
GROUPS = ("requirements", "planning", "builder", "leaf", "tests", "review", "ask")
_OPTIONS = ("model", "roles", "slots", "key", "provider")

_lock = threading.Lock()
_busy: dict[str, int] = {}
_down: dict[str, float] = {}  # url -> skipped until


@dataclass(frozen=True)
class Worker:
    url: str
    model: str = ""
    key: str = ""
    roles: tuple[str, ...] = ()
    slots: int = 1  # 0 = no limit
    provider: str = providers.DEFAULT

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


def _load(w: Worker) -> float:
    busy = _busy.get(w.url, 0)
    return busy / w.slots if w.slots else busy / (busy + 1)


def try_acquire(role: str | None, skip: set[str] | None = None) -> Worker | None:
    """Take a slot on the least busy worker for `role` that has one free; None when all are full (wait and retry).

    Workers marked down are only used when every able worker is down. Ties go by pool order, the default first."""
    now = time.time()
    with _lock:
        candidates = able(role, skip)
        up = [w for w in candidates if _down.get(w.url, 0) <= now]
        free = [w for w in (up or candidates) if not w.slots or _busy.get(w.url, 0) < w.slots]
        if not free:
            return None
        w = min(free, key=_load)
        _busy[w.url] = _busy.get(w.url, 0) + 1
        return w


def release(w: Worker) -> None:
    with _lock:
        _busy[w.url] = max(0, _busy.get(w.url, 0) - 1)


def mark_down(w: Worker) -> None:
    with _lock:
        _down[w.url] = time.time() + COOLDOWN


def mark_up(w: Worker) -> None:
    with _lock:
        _down.pop(w.url, None)


def status() -> dict:
    """For the Debug page: every worker, what it takes, how many calls it runs now and whether it is skipped."""
    now = time.time()
    error = ""
    try:
        parse(config.LLM_WORKERS)
    except ValueError as e:
        error = str(e)
    with _lock:
        rows = [{"url": w.url, "provider": w.provider, "model": w.model, "roles": list(w.roles), "slots": w.slots,
                 "busy": _busy.get(w.url, 0), "down": _down.get(w.url, 0) > now} for w in pool()]
    return {"workers": rows, "error": error}


def _served_model(w: Worker, role: str) -> str:
    return w.model or config.model_for(role)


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
    """The context windows of the servers that take `role`, for the model each gives it (None: unknown)."""
    return [_window(w, w.key or config.LLM_API_KEY, _served_model(w, role or ""), 3) for w in able(role)]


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
    """Forget busy counts and down marks (tests)."""
    with _lock:
        _busy.clear()
        _down.clear()
    providers.forget()
