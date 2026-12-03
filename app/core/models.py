"""Model management: proxy to the model host (llama.cpp + Hugging Face) and to Ollama."""
import json
import threading
import time
import urllib.parse

import httpx

from . import config


class ModelError(Exception):
    pass


# --------------------------------------------------------------------------- model host (llama.cpp)
def host(method: str, path: str, params: dict | None = None, body: dict | None = None, timeout: float = 60):
    base = config.MODEL_HOST_URL.rstrip("/")
    if not base:
        raise ModelError("No model host configured. Set the model host URL in Settings.")
    try:
        r = httpx.request(method, f"{base}{path}", params=params, json=body, timeout=timeout,
                          headers={"Authorization": f"Bearer {config.MODEL_HOST_TOKEN}"})
    except httpx.HTTPError as e:
        raise ModelError(f"model host unreachable at {base}: {e}") from e
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"error": r.text}
    if r.status_code >= 400:
        raise ModelError(data.get("error") or f"model host HTTP {r.status_code}")
    return data


def host_start(body: dict) -> dict:
    """Start llama-server on the host and point Loopsmith at it."""
    body = {**body, "api_key": config.LLM_API_KEY if config.LLM_API_KEY not in ("", "local") else ""}
    st = host("POST", "/server/start", body=body, timeout=60)
    hostname = urllib.parse.urlparse(config.MODEL_HOST_URL).hostname
    alias = st["server"]["params"]["alias"]
    if body.get("use", True):
        config.update({"LLM_BASE_URL": f"http://{hostname}:{st['server']['port']}/v1", "LLM_MODEL": alias})
    return st


# --------------------------------------------------------------------------- ollama
PULLS: dict[str, dict] = {}


def _ollama(method, path, body=None, timeout=30):
    base = config.OLLAMA_URL.rstrip("/")
    if not base:
        raise ModelError("No Ollama URL configured. Set it in Settings.")
    try:
        r = httpx.request(method, f"{base}{path}", json=body, timeout=timeout)
    except httpx.HTTPError as e:
        raise ModelError(f"Ollama unreachable at {base}: {e}") from e
    if r.status_code >= 400:
        raise ModelError(f"Ollama HTTP {r.status_code}: {r.text[:300]}")
    return r.json() if r.text else {}


def ollama_status() -> dict:
    tags = _ollama("GET", "/api/tags").get("models", [])
    running = _ollama("GET", "/api/ps").get("models", [])
    return {"models": [{"name": m["name"], "size": m.get("size", 0),
                        "params": (m.get("details") or {}).get("parameter_size", ""),
                        "quant": (m.get("details") or {}).get("quantization_level", "")} for m in tags],
            "running": [m["name"] for m in running], "pulls": list(PULLS.values())}


def ollama_pull(name: str) -> dict:
    p = {"name": name, "status": "starting", "total": 0, "done": 0, "error": "", "started": time.time()}
    PULLS[name] = p

    def run():
        try:
            with httpx.stream("POST", f"{config.OLLAMA_URL.rstrip('/')}/api/pull",
                              json={"model": name, "stream": True}, timeout=None) as r:
                if r.status_code >= 400:
                    raise ModelError(f"HTTP {r.status_code}: {r.read()[:300]!r}")
                for line in r.iter_lines():
                    if not line:
                        continue
                    ev = json.loads(line)
                    if ev.get("error"):
                        raise ModelError(ev["error"])
                    p["status"] = ev.get("status", p["status"])
                    if ev.get("total"):
                        p["total"], p["done"] = ev["total"], ev.get("completed", 0)
            p["status"] = "done"
        except Exception as e:  # noqa: BLE001
            p["status"], p["error"] = "error", str(e)

    threading.Thread(target=run, daemon=True).start()
    return p


def ollama_delete(name: str):
    _ollama("DELETE", "/api/delete", {"model": name})


def _ollama_ctx() -> int:
    """Context Loopsmith needs: the budget plus room for the reply, rounded up to 8k."""
    need = int(config.CONTEXT_BUDGET * 1.25) + config.LLM_MAX_TOKENS
    return -(-need // 8192) * 8192


def ollama_use(name: str, role: str | None = None) -> dict:
    """Point Loopsmith at an Ollama model. Ollama's OpenAI endpoint ignores context settings and defaults to a
    small window, so we create a variant with a large num_ctx baked in (e.g. qwen3-coder:30b-ctx72k)."""
    ctx = _ollama_ctx()
    target, note = name, ""
    if "-ctx" not in name and ":ctx" not in name:
        variant = f"{name}-ctx{ctx // 1024}k" if ":" in name else f"{name}:ctx{ctx // 1024}k"
        try:
            _ollama("POST", "/api/create", {"model": variant, "from": name, "parameters": {"num_ctx": ctx},
                                            "stream": False}, timeout=300)
            target = variant
        except ModelError as e:
            note = (f"could not create a {ctx // 1024}k-context variant ({e}); set OLLAMA_CONTEXT_LENGTH={ctx} "
                    f"on the Ollama machine instead")
    if role and role in dict(config.ROLES):
        config.update({"LLM_BASE_URL": f"{config.OLLAMA_URL.rstrip('/')}/v1", role: target})
    else:
        config.update({"LLM_BASE_URL": f"{config.OLLAMA_URL.rstrip('/')}/v1", "LLM_MODEL": target})
    return {"model": target, "ctx": ctx, "note": note, "role": role}
