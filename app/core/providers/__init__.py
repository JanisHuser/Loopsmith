"""The AI systems Loopsmith can talk to. Every model server (app/core/workers.py) names its provider; app/core/llm.py
hands each call to that provider's adapter. A new AI system is a module here with the Provider interface
(base.py: complete, models, window, slots), listed in ALL.

Context windows: `window()` asks a server once (cached for WINDOW_TTL seconds) how many tokens it gives a model, so
the agents never plan for more than the server keeps (`budget()`). `slots()` asks the same way how many calls of a
model the server runs at once (llama-server's router: the preset's --parallel); `known_slots()` only reads what was
asked before, so taking a slot never waits for a server.
"""
import threading
import time
from types import ModuleType
from typing import cast

from . import anthropic, openai
from .base import Endpoint, LLMError, Provider, Stalled, Unreachable

ALL: dict[str, ModuleType] = {m.name: m for m in (openai, anthropic)}
NAMES = tuple(ALL)
DEFAULT = "openai"
WINDOW_TTL = 300
REPLY_MARGIN = 0.05  # share of the window kept free for the estimate's error

__all__ = [
    "ALL",
    "DEFAULT",
    "NAMES",
    "Endpoint",
    "LLMError",
    "Provider",
    "Stalled",
    "Unreachable",
    "budget",
    "default_url",
    "forget",
    "get",
    "known_slots",
    "slots",
    "window",
]

_windows: dict[tuple[str, str], tuple[float, int | None]] = {}
_slots: dict[tuple[str, str], tuple[float, int | None]] = {}
_lock = threading.Lock()


def get(name: str) -> Provider:
    if (name or DEFAULT) not in ALL:
        raise LLMError(f"unknown provider {name!r} (use {', '.join(NAMES)})")
    return cast(Provider, ALL[name or DEFAULT])  # a module that implements the protocol


def default_url(name: str) -> str:
    """Where a provider's hosted API lives ('' for servers you run yourself)."""
    return str(getattr(ALL.get(name), "DEFAULT_URL", ""))


def window(provider: str, w: Endpoint, key: str, model: str, timeout: float = 3) -> int | None:
    """The context window `w` gives `model` (None: the server does not say), asked at most every WINDOW_TTL s."""
    k = (w.url, model)
    now = time.time()
    with _lock:
        hit = _windows.get(k)
    if hit and now - hit[0] < WINDOW_TTL:
        return hit[1]
    n = get(provider).window(w, key, model, timeout)
    with _lock:
        _windows[k] = (now, n)
    return n


def slots(provider: str, w: Endpoint, key: str, model: str, timeout: float = 3) -> int | None:
    """The calls of `model` `w` runs at once (None: the server does not say), asked at most every WINDOW_TTL s."""
    k = (w.url, model)
    now = time.time()
    with _lock:
        hit = _slots.get(k)
    if hit and now - hit[0] < WINDOW_TTL:
        return hit[1]
    n = get(provider).slots(w, key, model, timeout)
    with _lock:
        _slots[k] = (now, n)
    return n


def known_slots(url: str) -> dict[str, int]:
    """model -> its slots on the server at `url`, as last asked (slots()), however long ago; models it did not say
    for are left out."""
    with _lock:
        return {m: n for (u, m), (_, n) in _slots.items() if u == url and n}


def budget(configured: int, max_tokens: int, windows: list[int | None]) -> int:
    """The context budget the agents may fill: the configured one, but never more than the smallest known window
    leaves after the reply and a margin. Unknown windows do not count."""
    known = [n for n in windows if n]
    if not known:
        return configured
    room = int(min(known) * (1 - REPLY_MARGIN)) - max_tokens
    return max(1000, min(configured, room))


def forget() -> None:
    """Drop the cached windows and slots (tests; a changed model server)."""
    with _lock:
        _windows.clear()
        _slots.clear()
