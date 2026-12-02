"""Minimal client for any OpenAI-compatible chat completions endpoint."""
import json
import re
import time

import httpx

from . import config, usage


class LLMError(Exception):
    pass


def chat(messages: list[dict], tools: list[dict] | None = None, model: str | None = None,
         temperature: float | None = None, max_tokens: int | None = None, meter: dict | None = None) -> dict:
    body = {
        "model": model or config.model_for((meter or {}).get("role")),
        "messages": messages,
        "temperature": config.LLM_TEMPERATURE if temperature is None else temperature,
        "max_tokens": max_tokens or config.LLM_MAX_TOKENS,
        "stream": False,
    }
    if tools:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    t0 = time.time()
    try:
        r = httpx.post(
            f"{config.LLM_BASE_URL}/chat/completions",
            json=body,
            headers={"Authorization": f"Bearer {config.LLM_API_KEY}"},
            timeout=config.LLM_TIMEOUT,
        )
    except httpx.HTTPError as e:
        raise LLMError(f"cannot reach LLM at {config.LLM_BASE_URL}: {e}") from e
    if r.status_code != 200:
        raise LLMError(f"LLM HTTP {r.status_code}: {r.text[:500]}")
    data = r.json()
    if meter:
        u = data.get("usage") or {}
        prompt_toks = u.get("prompt_tokens") or sum(len(json.dumps(m)) for m in messages) // 3
        usage.record(meter, model=body["model"], prompt=prompt_toks, completion=u.get("completion_tokens") or 0,
                     ms=int((time.time() - t0) * 1000), estimated=not u)
    msg = data["choices"][0]["message"]
    content = msg.get("content") or ""
    # Strip reasoning blocks some models emit inline.
    content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
    calls = msg.get("tool_calls") or []
    if not calls and "<tool_call>" in content:
        # Some local models (Qwen3-Coder via Ollama) emit tool calls as text; recover them.
        calls, content = parse_text_tool_calls(content)
    out = {"role": "assistant", "content": content}
    if calls:
        out["tool_calls"] = calls
    return out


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
                "roles": config.role_models()}
    except Exception as e:  # noqa: BLE001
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
        except Exception as e:  # noqa: BLE001
            last_err = e
            messages.append({"role": "assistant", "content": reply["content"]})
            messages.append({"role": "user", "content":
                             f"That reply was not valid: {e}. Reply again with ONLY the corrected JSON."})
    raise LLMError(f"model did not produce valid JSON after {retries} attempts: {last_err}")
