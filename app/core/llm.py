"""Model calls: picks a model server (app/core/workers.py), hands the call to that server's provider
(app/core/providers: OpenAI-compatible, Anthropic, ...), retries a stalled one, meters it and turns the reply into an
assistant message. Calls are in the OpenAI chat shape whatever the provider (app/core/providers/base.py)."""
import itertools
import json
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from . import config, livecalls, providers, swap, usage, workers
from .providers import LLMError, Stalled, Unreachable

__all__ = [
    "Gate",
    "LLMError",
    "Unreachable",
    "ask_json",
    "chat",
    "context_budget",
    "extract_json",
    "gate",
    "health",
    "parse_text_tool_calls",
]


AGE = 120  # seconds a waiting call keeps its rank; then it goes before newer calls of any rank (nothing starves)


def rank(role: str | None) -> int:
    """Which waiting call gets a free slot first: 0 for work on a ticket in flight (leaf, builder, QA, review,
    supervisor), 1 for planning and writing checks ahead (requirements, planning, tests). A leaf waited 40 minutes
    behind the planning of six later features on one GPU slot otherwise."""
    return 1 if workers.group_of(role) in ("requirements", "planning", "tests") else 0


class Gate:
    """Hands each model call a free slot on a model server (app/core/workers.py: the default endpoint with
    config.LLM_PARALLEL slots, 0 = no limit, plus LLM_WORKERS). Waiting chat calls go before waiting task calls, so a
    chat is answered between two steps of a running loop instead of after it (app/loop/workqueue.py). Among the
    others, work on tickets goes before planning ahead (rank), then first come, first served; a call waiting longer
    than AGE goes before newer ones whatever its rank. A call takes a free slot only if no call before it in that
    order would get the same server."""

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._busy = 0
        self._urgent = 0  # chat calls waiting for a slot
        self._waiting: dict[int, dict] = {}  # by arrival: the calls waiting for a slot
        self._seq = itertools.count()

    @staticmethod
    def _order(e: dict, now: float) -> tuple[int, int, int]:
        return (0 if e["urgent"] else 1, e["rank"] if now - e["t"] < AGE else 0, e["seq"])

    def _take(self, me: dict) -> workers.Worker | None:
        if not me["urgent"] and self._urgent:
            return None
        mine = workers.peek(me["role"], me["skip"], me["model"], me["only"])
        if mine is None:
            return None
        now = time.time()
        first = self._order(me, now)
        for other in self._waiting.values():
            if other is not me and self._order(other, now) < first:
                theirs = workers.peek(other["role"], other["skip"], other["model"], other["only"])
                if theirs is not None and theirs.url == mine.url:
                    return None  # it goes first
        return workers.try_acquire(me["role"], me["skip"], me["model"], me["only"])

    @contextmanager
    def slot(self, urgent: bool, role: str | None = None, skip: set[str] | None = None, model: str | None = None,
             only: str | None = None) -> Iterator[workers.Worker]:
        """A slot for a call of `role` asking for `model`; only: on that server (the call's run is placed there)."""
        skip = skip or set()
        if not [w for w in workers.able(role, skip) if only is None or w.url == only]:
            raise LLMError(f"no model server takes the role {role or 'default'!r}")
        with self._cv:
            seq = next(self._seq)
            me = {"seq": seq, "t": time.time(), "urgent": urgent, "rank": rank(role), "role": role, "skip": skip,
                  "model": model, "only": only}
            self._waiting[seq] = me
            if urgent:
                self._urgent += 1
            try:
                while (w := self._take(me)) is None:
                    self._cv.wait(5)  # also picks up a worker whose cooldown ended or a changed setting
            finally:
                del self._waiting[seq]
                if urgent:
                    self._urgent -= 1
                self._cv.notify_all()  # the next in line may go now
            self._busy += 1
        try:
            yield w
        finally:
            workers.release(w, model, role)
            with self._cv:
                self._busy -= 1
                self._cv.notify_all()

    def state(self) -> dict:
        with self._cv:
            return {"busy": self._busy, "chats_waiting": self._urgent}


gate = Gate()


def chat(messages: list[dict], tools: list[dict] | None = None, model: str | None = None,
         temperature: float | None = None, max_tokens: int | None = None, meter: dict | None = None) -> dict:
    role = (meter or {}).get("role")
    wanted = model or config.model_for(role)
    body = {
        "model": wanted,
        "messages": messages,
        "temperature": config.LLM_TEMPERATURE if temperature is None else temperature,
        "max_tokens": max_tokens or config.LLM_MAX_TOKENS,
        "stream": False,
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    urgent = bool((meter or {}).get("session"))  # chats: session
    if (spot := workers.placement_for(role)) is not None:
        return _placed(spot, body, meter, len(tools or []), urgent)
    tried: set[str] = set()
    outage = Outage()
    with swap.claim(role, wanted, meter) as turn:  # one model at a time: the call waits for its model's turn
        while True:
            with gate.slot(urgent=urgent, role=role, skip=tried, model=turn) as w:
                try:
                    return _call({**body, "model": w.model or turn}, w, meter, len(tools or []))
                except Unreachable:
                    workers.mark_down(w)
                    tried.add(w.url)
                    if workers.able(role, tried):
                        continue  # the next server
                    if not outage.goes_on():
                        raise
            outage.pause()  # outside the slot: every server was tried, they get all of them again
            tried.clear()


class Outage:
    """No model server that takes a call can be reached (the model server restarts, the GPU PC reboots, the network
    drops): the call waits and tries them all again for up to LLM_OUTAGE_WAIT seconds from the first failure, instead
    of ending its run and with it the whole loop."""

    PAUSE = 10  # seconds between two tries

    def __init__(self) -> None:
        self._until: float | None = None

    def goes_on(self) -> bool:
        """Whether the call may wait and try again; False once the outage outlasted LLM_OUTAGE_WAIT."""
        now = time.time()
        if self._until is None:
            self._until = now + max(0, int(config.LLM_OUTAGE_WAIT))
        return now < self._until

    def pause(self) -> None:
        time.sleep(self.PAUSE)


def _placed(spot: workers.Placement, body: dict, meter: dict | None, ntools: int, urgent: bool) -> dict:
    """A call of a placed run (workers.placed): on the run's server. When that one cannot be reached it is skipped
    for a while and the run moves (workers.move); landing on the one-model server it takes its model's turn there
    (swap.take_turn). The run's messages are its own, so it goes on where it was. A run on an extra worker moves to
    the default server before a call once its model has a free slot there and its turn is open (workers.promote)."""
    if not workers.is_default(spot.worker) and swap.admits(spot.model):
        workers.promote(spot)
    outage = Outage()
    while True:
        if not any(w.url == spot.worker.url for w in workers.able(spot.role)) and not workers.move(spot, spot.worker):
            raise LLMError(f"no model server takes the role {spot.role or 'default'!r}")
        turn = swap.take_turn(spot, meter)
        model = turn if spot.turn else body["model"]
        with gate.slot(urgent=urgent, role=spot.role, model=model, only=spot.worker.url) as w:
            try:
                return _call({**body, "model": w.model or model}, w, meter, ntools)
            except Unreachable:
                workers.mark_down(w)
                if workers.move(spot, w):
                    continue
                if not outage.goes_on():
                    raise
        outage.pause()  # nowhere else to go: the run's server again, outside the slot


def _call(body: dict, w: workers.Worker, meter: dict | None, ntools: int) -> dict:
    """One call on worker `w`: shown live on the Debug page, metered, and parsed into an assistant message."""
    messages, model = body["messages"], body["model"]
    t0 = time.time()
    live = livecalls.begin(meter, model, messages, tools=ntools)
    try:
        data = _complete(body, w, live)
    except Exception as e:
        livecalls.end(live, error=str(e)[:500])
        raise
    workers.mark_up(w)
    u = data.get("usage") or {}
    prompt_toks = u.get("prompt_tokens") or sum(len(json.dumps(m)) for m in messages) // 3
    if meter:
        usage.record(meter, model=model, prompt=prompt_toks, completion=u.get("completion_tokens") or 0,
                     ms=int((time.time() - t0) * 1000), estimated=not u)
    msg = data["choices"][0]["message"]
    livecalls.end(live, content=msg.get("content") or "", tool_calls=msg.get("tool_calls") or [], prompt=prompt_toks,
                  completion=u.get("completion_tokens") or 0, estimated=not u)
    content = msg.get("content") or ""
    # Strip reasoning blocks some models emit inline.
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
    calls = msg.get("tool_calls") or []
    if not calls and "<tool_call>" in content:
        # Some local models (Qwen3-Coder via Ollama) emit tool calls as text; recover them.
        calls, content = parse_text_tool_calls(content)
    out: dict[str, Any] = {"role": "assistant", "content": content}
    if calls:
        out["tool_calls"] = calls
    if data["choices"][0].get("finish_reason") in CUT_OFF:
        out["cut_off"] = True  # runtime takes it out again: never sent back to a server
    return out


CUT_OFF = ("length", "max_tokens")  # finish reasons of a reply that hit the output limit (OpenAI, Anthropic)


STALL_RETRIES = 1  # a stalled call is aborted and sent again this many times


def _complete(body: dict, w: workers.Worker, live: int | None = None) -> dict:
    """One chat completion on `w` through its provider; returns the response in OpenAI shape.

    With a stall timeout a streaming provider is cut off once the server stops producing output for
    LLM_STALL_TIMEOUT seconds and the call is sent again, instead of blocking for the full LLM_TIMEOUT."""
    provider = providers.get(w.provider)
    key = w.key or config.LLM_API_KEY
    for attempt in range(STALL_RETRIES + 1):
        try:
            return provider.complete(body, w, key, config.LLM_STALL_TIMEOUT, config.LLM_TIMEOUT, live)
        except Stalled as e:
            if attempt == STALL_RETRIES:
                raise LLMError(f"LLM stalled {attempt + 1} times: {e}") from e
            if live is not None:
                livecalls.restart(live, f"stalled ({e}), sent again")
    raise AssertionError("unreachable")


def context_budget(role: str | None = None) -> int:
    """The context budget an agent in `role` may fill: CONTEXT_BUDGET, but no more than the smallest window of the
    servers that take the role keeps after the reply (CONTEXT_FROM_SERVER)."""
    if not config.CONTEXT_FROM_SERVER:
        return int(config.CONTEXT_BUDGET)
    return providers.budget(int(config.CONTEXT_BUDGET), int(config.LLM_MAX_TOKENS), workers.windows(role))


def _param_value(raw: str):
    raw = raw.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def parse_text_tool_calls(content: str) -> tuple[list[dict], str]:
    """Handles Qwen XML (<function=x><parameter=y>v</parameter></function>) and Hermes JSON inside <tool_call>."""
    calls = []
    blocks = re.findall(r"<tool_call>(.*?)(?:</tool_call>|$)", content, re.S)
    for b in blocks:
        b = b.strip()
        fm = re.search(r"<function=([\w.-]+)>(.*?)(?:</function>|$)", b, re.S)
        if fm:
            args = {k: _param_value(v) for k, v in
                    re.findall(r"<parameter=([\w.-]+)>(.*?)(?:</parameter>|(?=<parameter=)|$)", fm.group(2), re.S)}
            calls.append((fm.group(1), args))
            continue
        try:
            d = json.loads(b)
            if isinstance(d, dict) and d.get("name"):
                a = d.get("arguments", d.get("parameters", {}))
                calls.append((d["name"], json.loads(a) if isinstance(a, str) else a))
        except json.JSONDecodeError:
            pass
    text = re.sub(r"<tool_call>.*?(?:</tool_call>|$)", "", content, flags=re.S).strip()
    return ([{"id": f"call_{i}_{abs(hash(n)) % 10**8}", "type": "function",
              "function": {"name": n, "arguments": json.dumps(a)}} for i, (n, a) in enumerate(calls)], text)


def health() -> dict:
    w = workers.pool()[0]
    try:
        models = providers.get(w.provider).models(w, w.key or config.LLM_API_KEY, 5)
        return {"ok": True, "provider": w.provider, "base_url": config.LLM_BASE_URL,
                "model": config.LLM_MODEL, "review_model": config.REVIEW_MODEL, "available": models,
                "roles": config.role_models(), "workers": workers.status(), "context_budget": context_budget()}
    except (httpx.HTTPError, ValueError, LLMError) as e:
        return {"ok": False, "provider": w.provider, "base_url": config.LLM_BASE_URL, "model": config.LLM_MODEL,
                "error": str(e)}


def extract_json(text: str):
    """Pull the first JSON object/array out of a model reply (fenced or bare)."""
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    candidates = [m.group(1)] if m else []
    candidates.append(text)
    for c in candidates:
        c = c.strip()
        for opener, closer in (("{", "}"), ("[", "]")):
            start = c.find(opener)
            end = c.rfind(closer)
            if start != -1 and end > start:
                try:
                    return json.loads(c[start:end + 1])
                except json.JSONDecodeError:
                    continue
    raise ValueError("no valid JSON found in model reply")


def ask_json(system: str, user: str, validate, model: str | None = None, retries: int = 3,
             meter: dict | None = None):
    """Ask for JSON, validate it, and loop back the error to the model until it is valid."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    last_err = None
    for _ in range(retries):
        reply = chat(messages, model=model, meter=meter)
        try:
            data = extract_json(reply["content"])
            validate(data)
            return data
        except Exception as e:
            last_err = e
            messages.append({"role": "assistant", "content": reply["content"]})
            messages.append({"role": "user", "content":
                             f"That reply was not valid: {e}. Reply again with ONLY the corrected JSON."})
    raise LLMError(f"model did not produce valid JSON after {retries} attempts: {last_err}")
