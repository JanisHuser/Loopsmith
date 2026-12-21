import httpx
import pytest

from app.core import providers
from app.core.providers import openai


class W:
    def __init__(self, url):
        self.url, self.key = url, ""


def test_every_provider_implements_the_interface():
    for name in providers.NAMES:
        p = providers.get(name)
        assert p.name == name and callable(p.complete) and callable(p.models) and callable(p.window)
    assert providers.get("").name == providers.DEFAULT
    with pytest.raises(providers.LLMError, match="unknown provider"):
        providers.get("nope")
    assert providers.default_url("anthropic").startswith("https://") and providers.default_url("openai") == ""


def test_the_budget_never_exceeds_the_smallest_known_window():
    assert providers.budget(73000, 4096, []) == 73000  # nothing known: as configured
    assert providers.budget(73000, 4096, [None, 106496]) == 73000  # fits
    assert providers.budget(40000, 4096, [32768]) == int(32768 * 0.95) - 4096  # the old cut-off: fitted
    assert providers.budget(73000, 4096, [106496, 32768]) < 32768  # the smallest server counts
    assert providers.budget(73000, 4096, [2000]) == 1000  # never below a floor


def _server(monkeypatch, props=None, show=None, models=None):
    calls = []

    def get(url, headers=None, timeout=None):
        calls.append(url)
        if url.endswith("/models"):
            return httpx.Response(200 if models else 404, json=models or {}, request=httpx.Request("GET", url))
        if props is None:
            return httpx.Response(404, request=httpx.Request("GET", url))
        return httpx.Response(200, json=props, request=httpx.Request("GET", url))

    def post(url, json=None, headers=None, timeout=None):
        calls.append(url)
        if show is None:
            return httpx.Response(404, request=httpx.Request("POST", url))
        return httpx.Response(200, json=show, request=httpx.Request("POST", url))
    monkeypatch.setattr(openai.httpx, "get", get)
    monkeypatch.setattr(openai.httpx, "post", post)
    return calls


def test_llama_cpp_tells_its_window(monkeypatch):
    calls = _server(monkeypatch, props={"default_generation_settings": {"n_ctx": 106496}})
    assert providers.window("openai", W("http://pc:8080/v1"), "", "qwen") == 106496
    assert calls == ["http://pc:8080/v1/models", "http://pc:8080/props"]


def test_ollama_tells_the_num_ctx_of_the_model(monkeypatch):
    _server(monkeypatch, show={"parameters": "temperature 0.7\nnum_ctx 32768"})
    assert providers.window("openai", W("http://pc:11434/v1"), "", "qwen3-coder:30b-ctx32k") == 32768


def test_a_server_that_does_not_say_gives_none_and_is_asked_once(monkeypatch):
    calls = _server(monkeypatch)
    w = W("http://vllm:8000/v1")
    assert providers.window("openai", w, "", "m") is None
    assert providers.window("openai", w, "", "m") is None
    assert len(calls) == 3  # /models, /props and /api/show, the first time only


def test_llama_cpp_in_router_mode_tells_each_models_ctx_size(monkeypatch):
    listing = {"data": [
        {"id": "qwen3-coder-30b", "context_length": 262144,
         "status": {"value": "loaded", "args": ["llama-server", "--ctx-size", "106496", "--n-cpu-moe", "38"]}},
        {"id": "qwen3-8b", "context_length": 40960, "status": {"value": "unloaded", "args": ["--ctx-size", "32768"]}}]}
    _server(monkeypatch, props={"role": "router"}, models=listing)
    assert providers.window("openai", W("http://pc:8080/v1"), "", "qwen3-8b") == 32768
    assert providers.window("openai", W("http://pc:8080/v1"), "", "qwen3-coder-30b") == 106496


ROUTER = {"data": [
    {"id": "qwen3-coder-30b", "status": {"args": ["llama-server", "--ctx-size", "106496", "--n-cpu-moe", "38"]}},
    {"id": "qwen3-8b", "status": {"args": ["--ctx-size", "65536", "--parallel", "2"]}}]}


def test_router_mode_gives_each_preset_its_parallel_slots(monkeypatch):
    calls = _server(monkeypatch, props={"role": "router"}, models=ROUTER)
    w = W("http://pc:8080/v1")
    assert providers.slots("openai", w, "", "qwen3-8b") == 2
    assert providers.slots("openai", w, "", "qwen3-coder-30b") is None  # no --parallel: the server's own slots
    assert providers.slots("openai", w, "", "qwen3-8b") == 2 and len(calls) == 2  # asked once per model
    assert providers.known_slots("http://pc:8080/v1") == {"qwen3-8b": 2}
    assert providers.slots("anthropic", w, "", "claude") is None


def test_a_window_split_between_slots_is_what_one_call_can_use(monkeypatch):
    _server(monkeypatch, props={"role": "router"}, models=ROUTER)
    assert providers.window("openai", W("http://pc:8080/v1"), "", "qwen3-8b") == 32768
    assert providers.window("openai", W("http://pc:8080/v1"), "", "qwen3-coder-30b") == 106496
