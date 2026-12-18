"""Anthropic's Messages API (Claude). Translates Loopsmith's OpenAI-shaped calls: system messages become `system`,
tool calls `tool_use` blocks, tool results `tool_result` blocks in a user turn. The system prompt, the tools and the
conversation so far are marked for prompt caching, so an agent's next step only pays for what is new."""
import json
import re

import httpx

from .base import Endpoint, LLMError, Unreachable

name = "anthropic"
label = "Anthropic (Claude)"
DEFAULT_URL = "https://api.anthropic.com/v1"
VERSION = "2023-06-01"
WINDOW = 200_000
_CACHE = {"type": "ephemeral"}
_DATA_URL = re.compile(r"^data:(image/[\w.+-]+);base64,(.*)$", re.S)


def _headers(key: str) -> dict:
    return {"x-api-key": key, "anthropic-version": VERSION, "content-type": "application/json"}


def _text(content) -> str:
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return str(content or "")


def _parts(content) -> list[dict]:
    """OpenAI content (a string or text/image parts) as Anthropic blocks."""
    if not isinstance(content, list):
        return [{"type": "text", "text": str(content)}] if str(content or "").strip() else []
    out: list[dict] = []
    for p in content:
        if not isinstance(p, dict):
            continue
        if p.get("type") == "text" and p.get("text", "").strip():
            out.append({"type": "text", "text": p["text"]})
        elif p.get("type") == "image_url":
            url = (p.get("image_url") or {}).get("url", "")
            if m := _DATA_URL.match(url):
                src = {"type": "base64", "media_type": m.group(1), "data": m.group(2)}
                out.append({"type": "image", "source": src})
            elif url:
                out.append({"type": "image", "source": {"type": "url", "url": url}})
    return out


def _tool_use(call: dict) -> dict:
    fn = call.get("function") or {}
    try:
        args = json.loads(fn.get("arguments") or "{}")
    except json.JSONDecodeError:
        args = {"_raw": fn.get("arguments")}
    return {"type": "tool_use", "id": call.get("id") or "call", "name": fn.get("name", ""),
            "input": args if isinstance(args, dict) else {"value": args}}


def _turn(m: dict) -> tuple[str, list[dict]]:
    if m["role"] == "tool":
        return "user", [{"type": "tool_result", "tool_use_id": m.get("tool_call_id") or "call",
                         "content": _text(m.get("content")) or "(no output)"}]
    blocks = _parts(m.get("content"))
    if m["role"] == "assistant":
        blocks += [_tool_use(c) for c in m.get("tool_calls") or []]
        return "assistant", blocks
    return "user", blocks


def to_request(body: dict) -> dict:
    """The Messages API request for an OpenAI-shaped chat completion body."""
    system = "\n\n".join(_text(m.get("content")) for m in body["messages"] if m["role"] == "system")
    turns: list[dict] = []
    for m in body["messages"]:
        if m["role"] == "system":
            continue
        role, blocks = _turn(m)
        if not blocks:
            continue
        if turns and turns[-1]["role"] == role:  # the API wants user and assistant turns to alternate
            turns[-1]["content"] += blocks
        else:
            turns.append({"role": role, "content": blocks})
    if turns and turns[-1]["role"] == "user":
        turns[-1]["content"][-1] = {**turns[-1]["content"][-1], "cache_control": _CACHE}
    req: dict = {"model": body["model"], "max_tokens": int(body.get("max_tokens") or 4096), "messages": turns}
    if body.get("temperature") is not None:
        req["temperature"] = body["temperature"]
    if system:
        req["system"] = [{"type": "text", "text": system, "cache_control": _CACHE}]
    if tools := body.get("tools"):
        req["tools"] = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                         "input_schema": t["function"].get("parameters") or {"type": "object", "properties": {}}}
                        for t in tools]
        req["tools"][-1]["cache_control"] = _CACHE
        req["tool_choice"] = {"type": "auto"}
    return req


def from_response(data: dict) -> dict:
    """The Messages API response in OpenAI shape."""
    text, calls = [], []
    for b in data.get("content") or []:
        if b.get("type") == "text":
            text.append(b.get("text", ""))
        elif b.get("type") == "tool_use":
            calls.append({"id": b.get("id"), "type": "function",
                          "function": {"name": b.get("name", ""), "arguments": json.dumps(b.get("input") or {})}})
    msg: dict = {"role": "assistant", "content": "".join(text)}
    if calls:
        msg["tool_calls"] = calls
    u = data.get("usage") or {}
    prompt = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    usage = {"prompt_tokens": prompt, "completion_tokens": int(u.get("output_tokens") or 0)} if u else {}
    return {"choices": [{"message": msg, "finish_reason": data.get("stop_reason")}], "usage": usage}


def complete(body: dict, w: Endpoint, key: str, stall: int, timeout: int, live: int | None = None) -> dict:
    """Not streamed: a hosted model does not get stuck like a local one, so `stall` is not needed."""
    try:
        r = httpx.post(f"{w.url}/messages", json=to_request(body), headers=_headers(key), timeout=timeout)
    except httpx.HTTPError as e:
        raise Unreachable(f"cannot reach Anthropic at {w.url}: {e}") from e
    if r.status_code != 200:
        raise LLMError(f"Anthropic HTTP {r.status_code}: {r.text[:500]}")
    return from_response(r.json())


def models(w: Endpoint, key: str, timeout: float) -> list[str]:
    r = httpx.get(f"{w.url}/models", headers=_headers(key), timeout=timeout)
    if r.status_code != 200:
        raise LLMError(f"HTTP {r.status_code}")
    return [m.get("id") for m in r.json().get("data", []) if m.get("id")]


def window(w: Endpoint, key: str, model: str, timeout: float) -> int | None:
    return WINDOW


def slots(w: Endpoint, key: str, model: str, timeout: float) -> int | None:
    return None  # the hosted API does not say: the worker's own slots count
