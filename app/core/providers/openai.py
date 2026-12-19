"""OpenAI-compatible chat completions: llama.cpp's llama-server, Ollama, vLLM, LM Studio, OpenAI and anything else
that speaks POST <base>/chat/completions. Streams when a stall timeout is set, so a stuck local model is cut off."""
import json
import time

import httpx

from .. import livecalls
from .base import Endpoint, LLMError, Stalled, Unreachable

name = "openai"
label = "OpenAI-compatible (llama.cpp, Ollama, vLLM, OpenAI)"


NO_THINKING = {"reasoning_effort": "none",  # Ollama's OpenAI API (think=false and /no_think are ignored there)
               "chat_template_kwargs": {"enable_thinking": False}}  # llama-server's chat template


def complete(body: dict, w: Endpoint, key: str, stall: int, timeout: int, live: int | None = None) -> dict:
    url = f"{w.url}/chat/completions"
    if not getattr(w, "think", True):  # the worker's think=off
        body = {**body, **NO_THINKING}
    headers = {"Authorization": f"Bearer {key}"}
    if stall <= 0:
        try:
            r = httpx.post(url, json=body, headers=headers, timeout=timeout)
        except httpx.HTTPError as e:
            raise Unreachable(f"cannot reach LLM at {w.url}: {e}") from e
        return _json_response(r)
    body = {**body, "stream": True, "stream_options": {"include_usage": True}}
    deadline = time.time() + timeout
    limits = httpx.Timeout(connect=30, read=stall, write=60, pool=30)
    try:
        with httpx.stream("POST", url, json=body, headers=headers, timeout=limits) as r:
            if r.status_code != 200 or "text/event-stream" not in r.headers.get("content-type", ""):
                r.read()  # an error, or a server that ignores `stream`: a plain JSON reply
                return _json_response(r)
            return read_stream(r.iter_lines(), deadline, timeout, live)
    except httpx.ReadTimeout as e:
        raise Stalled(f"no output for {stall}s") from e
    except httpx.HTTPError as e:
        raise Unreachable(f"cannot reach LLM at {w.url}: {e}") from e


def _json_response(r: httpx.Response) -> dict:
    if r.status_code != 200:
        raise LLMError(f"LLM HTTP {r.status_code}: {r.text[:500]}")
    out: dict = r.json()
    return out


def read_stream(lines, deadline: float, timeout: int, live: int | None = None) -> dict:
    """Assemble OpenAI-style SSE chunks (content and tool-call deltas) into one non-streaming response.

    With `live`, every chunk is also passed to the Debug page's live view (livecalls)."""
    content: list[str] = []
    calls: dict[int, dict] = {}
    finish: str | None = None  # "length": cut off at the output limit
    usage_: dict = {}
    for line in lines:
        if time.time() > deadline:
            raise Stalled(f"no complete reply within {timeout}s")
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            break
        chunk = json.loads(payload)
        usage_ = chunk.get("usage") or usage_
        for choice in chunk.get("choices") or []:
            finish = choice.get("finish_reason") or finish
            delta = choice.get("delta") or {}
            content.append(delta.get("content") or "")
            if live is not None:
                livecalls.stream(live, delta.get("content") or "", calls if delta.get("tool_calls") else None)
            for tc in delta.get("tool_calls") or []:
                _add_delta(calls, tc)
    msg: dict = {"role": "assistant", "content": "".join(content)}
    if calls:
        msg["tool_calls"] = [calls[i] if calls[i]["id"] else {**calls[i], "id": f"call_{i}"} for i in sorted(calls)]
    return {"choices": [{"message": msg, "finish_reason": finish}], "usage": usage_}


def _add_delta(calls: dict[int, dict], tc: dict) -> None:
    cur = calls.setdefault(tc.get("index", len(calls)),
                           {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
    cur["id"] = tc.get("id") or cur["id"]
    fn = tc.get("function") or {}
    cur["function"]["name"] += fn.get("name") or ""
    args = fn.get("arguments")
    cur["function"]["arguments"] += args if isinstance(args, str) else json.dumps(args) if args else ""


def models(w: Endpoint, key: str, timeout: float) -> list[str]:
    r = httpx.get(f"{w.url}/models", headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
    if r.status_code != 200:
        raise LLMError(f"HTTP {r.status_code}")
    return [m.get("id") for m in r.json().get("data", []) if m.get("id")]


def _root(url: str) -> str:
    return url.removesuffix("/v1")


def window(w: Endpoint, key: str, model: str, timeout: float) -> int | None:
    """llama.cpp tells its window at /props (in router mode each model's --ctx-size at /models), Ollama the model's
    num_ctx at /api/show; other servers do not say."""
    headers = {"Authorization": f"Bearer {key}"}
    try:
        r = httpx.get(f"{w.url}/models", headers=headers, timeout=timeout)
        if r.status_code == 200 and (n := _router_window(r.json(), model)):
            return n
        r = httpx.get(f"{_root(w.url)}/props", headers=headers, timeout=timeout)
        if r.status_code == 200:
            n = (r.json().get("default_generation_settings") or {}).get("n_ctx")
            if isinstance(n, int) and n > 0:
                return n
        r = httpx.post(f"{_root(w.url)}/api/show", json={"model": model}, headers=headers, timeout=timeout)
        if r.status_code == 200:
            return _ollama_window(r.json())
    except (httpx.HTTPError, ValueError):
        return None
    return None


def slots(w: Endpoint, key: str, model: str, timeout: float) -> int | None:
    """llama-server in router mode: the --parallel its preset starts `model` with (calls of that model it runs at
    once); other servers do not say per model."""
    try:
        r = httpx.get(f"{w.url}/models", headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
        return _router_arg(r.json(), model, ("--parallel", "-np")) if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def _router_arg(listing: dict, model: str, names: tuple[str, ...]) -> int | None:
    """The whole-number value of the first of `names` in the args llama-server's router starts `model` with."""
    for m in listing.get("data") or [] if isinstance(listing, dict) else []:
        args = ((m.get("status") or {}).get("args") or []) if isinstance(m, dict) else []
        if m.get("id") != model:
            continue
        for flag in names:
            if flag in args[:-1]:
                val = str(args[args.index(flag) + 1])
                return int(val) if val.isdigit() and int(val) > 0 else None
    return None


def _router_window(listing: dict, model: str) -> int | None:
    """llama-server in router mode: the --ctx-size its preset starts `model` with (the listing's own context_length
    is the model's trained length, not what it runs with), divided by its --parallel: llama.cpp splits the context
    between the slots, so that is what one call can use."""
    ctx = _router_arg(listing, model, ("--ctx-size", "-c"))
    if ctx is None:
        return None
    return ctx // (_router_arg(listing, model, ("--parallel", "-np")) or 1)


def _ollama_window(show: dict) -> int | None:
    """num_ctx of the model (Loopsmith bakes it into a -ctxNNk variant); without one Ollama uses its default, which is
    not the model's trained length, so None."""
    for line in str(show.get("parameters") or "").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] == "num_ctx" and parts[1].isdigit():
            return int(parts[1])
    return None
