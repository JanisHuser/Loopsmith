"""Minimal client for any OpenAI-compatible chat completions endpoint."""
import json
import re
import threading
import time
from collections.abc import Iterator
from typing import Any
from contextlib import contextmanager

import httpx

from . import config, livecalls, usage, workers


class LLMError(Exception):
    pass


class Unreachable(LLMError):
    """The model server could not be reached (or dropped the connection): the call may go to another one."""


class Gate:
    """Hands each model call a free slot on a model server (app/core/workers.py: the default endpoint with
    config.LLM_PARALLEL slots, 0 = no limit, plus LLM_WORKERS). Waiting chat calls go before waiting task calls, so a
    chat is answered between two steps of a running loop instead of after it (app/loop/workqueue.py)."""

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._busy = 0
        self._urgent = 0  # chat calls waiting for a slot

    def _take(self, urgent: bool, role: str | None, skip: set[str]) -> workers.Worker | None:
        if not urgent and self._urgent:
            return None
        return workers.try_acquire(role, skip)

    @contextmanager
    def slot(self, urgent: bool, role: str | None = None, skip: set[str] | None = None) -> Iterator[workers.Worker]:
        skip = skip or set()
        if not workers.able(role, skip):
            raise LLMError(f"no model server takes the role {role or 'default'!r}")
        with self._cv:
            if urgent:
                self._urgent += 1
            try:
                while (w := self._take(urgent, role, skip)) is None:
                    self._cv.wait(5)  # also picks up a worker whose cooldown ended or a changed setting
            finally:
                if urgent:
                    self._urgent -= 1
            self._busy += 1
        try:
            yield w
        finally:
            workers.release(w)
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
    tried: set[str] = set()
    while True:
        with gate.slot(urgent=bool((meter or {}).get("session")), role=role, skip=tried) as w:  # chats meter a session
            try:
                return _call({**body, "model": w.model or wanted}, w, meter, len(tools or []))
            except Unreachable:
                workers.mark_down(w)
                tried.add(w.url)
                if not workers.able(role, tried):
                    raise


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
    return out


class _Stalled(Exception):
    pass


STALL_RETRIES = 1  # a stalled call is aborted and sent again this many times


def _complete(body: dict, w: workers.Worker, live: int | None = None) -> dict:
    """POST a chat completion; returns the response in non-streaming shape ({choices: [{message}], usage}).

    With a stall timeout the call streams, so a server that stops producing output (a stuck local model) is cut
    off after LLM_STALL_TIMEOUT seconds and the call is retried, instead of blocking for the full LLM_TIMEOUT."""
    stall = config.LLM_STALL_TIMEOUT
    for attempt in range(STALL_RETRIES + 1):
        try:
            return _post(body, w, stall, live)
        except _Stalled as e:
            if attempt == STALL_RETRIES:
                raise LLMError(f"LLM stalled {attempt + 1} times: {e}") from e
            if live is not None:
                livecalls.restart(live, f"stalled ({e}), sent again")
    raise AssertionError("unreachable")


def _post(body: dict, w: workers.Worker, stall: int, live: int | None = None) -> dict:
    url = f"{w.url}/chat/completions"
    headers = {"Authorization": f"Bearer {w.key or config.LLM_API_KEY}"}
    if stall <= 0:
        try:
            r = httpx.post(url, json=body, headers=headers, timeout=config.LLM_TIMEOUT)
        except httpx.HTTPError as e:
            raise Unreachable(f"cannot reach LLM at {w.url}: {e}") from e
        return _json_response(r)
    body = {**body, "stream": True, "stream_options": {"include_usage": True}}
    deadline = time.time() + config.LLM_TIMEOUT
    timeout = httpx.Timeout(connect=30, read=stall, write=60, pool=30)
    try:
        with httpx.stream("POST", url, json=body, headers=headers, timeout=timeout) as r:
            if r.status_code != 200 or "text/event-stream" not in r.headers.get("content-type", ""):
                r.read()  # an error, or a server that ignores `stream`: a plain JSON reply
                return _json_response(r)
            return _read_stream(r.iter_lines(), deadline, live)
    except httpx.ReadTimeout as e:
        raise _Stalled(f"no output for {stall}s") from e
    except httpx.HTTPError as e:
        raise Unreachable(f"cannot reach LLM at {w.url}: {e}") from e


def _json_response(r: httpx.Response) -> dict:
    if r.status_code != 200:
        raise LLMError(f"LLM HTTP {r.status_code}: {r.text[:500]}")
    return r.json()


def _read_stream(lines, deadline: float, live: int | None = None) -> dict:
    """Assemble OpenAI-style SSE chunks (content and tool-call deltas) into one non-streaming response.

    With `live`, every chunk is also passed to the Debug page's live view (livecalls)."""
    content: list[str] = []
    calls: dict[int, dict] = {}
    usage_: dict = {}
    for line in lines:
        if time.time() > deadline:
            raise _Stalled(f"no complete reply within {config.LLM_TIMEOUT}s")
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            break
        chunk = json.loads(payload)
        usage_ = chunk.get("usage") or usage_
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            content.append(delta.get("content") or "")
            if live is not None:
                livecalls.stream(live, delta.get("content") or "", calls if delta.get("tool_calls") else None)
            for tc in delta.get("tool_calls") or []:
                cur = calls.setdefault(tc.get("index", len(calls)),
                                       {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                cur["id"] = tc.get("id") or cur["id"]
                fn = tc.get("function") or {}
                cur["function"]["name"] += fn.get("name") or ""
                args = fn.get("arguments")
                cur["function"]["arguments"] += args if isinstance(args, str) else json.dumps(args) if args else ""
    msg: dict = {"role": "assistant", "content": "".join(content)}
    if calls:
        msg["tool_calls"] = [calls[i] if calls[i]["id"] else {**calls[i], "id": f"call_{i}"} for i in sorted(calls)]
    return {"choices": [{"message": msg}], "usage": usage_}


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
    try:
        r = httpx.get(f"{config.LLM_BASE_URL}/models",
                      headers={"Authorization": f"Bearer {config.LLM_API_KEY}"}, timeout=5)
        models = [m.get("id") for m in r.json().get("data", [])]
        return {"ok": r.status_code == 200, "base_url": config.LLM_BASE_URL,
                "model": config.LLM_MODEL, "review_model": config.REVIEW_MODEL, "available": models,
                "roles": config.role_models(), "workers": workers.status()}
    except Exception as e:
        return {"ok": False, "base_url": config.LLM_BASE_URL, "model": config.LLM_MODEL, "error": str(e)}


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
