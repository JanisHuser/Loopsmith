import httpx
import pytest

from app.core import config, resources


def test_local_reports_cpu_memory_and_disk():
    out = resources.local()
    assert out["cores"] and out["disk"]["total"] > 0
    assert 0 <= out["cpu"] <= 100 and out["memory"]["total"] > 0 and out["process"]["rss"] > 0


@pytest.mark.parametrize("url, remote", [
    ("http://127.0.0.1:8080/v1", False), ("http://localhost:11434/v1", False),
    ("http://192.168.1.20:8080/v1", False), ("http://host.docker.internal:8080/v1", False),
    ("http://gpu-pc:8080/v1", False), ("http://gpu-pc.local:8080/v1", False),
    ("https://api.openai.com/v1", True), ("https://openrouter.ai/api/v1", True), ("http://8.8.8.8/v1", True),
])
def test_remote_endpoint_detection(url, remote):
    assert resources.is_remote(url) is remote


def test_the_model_host_machine_counts_as_local(monkeypatch):
    monkeypatch.setenv("MODEL_HOST_URL", "http://gpu.example.com:8079")
    assert resources.is_remote("http://gpu.example.com:8080/v1") is False


def test_sources_that_are_not_configured_are_left_out():
    assert resources.model_host() is None and resources.ollama() is None and resources.sandboxes() is None


def _respond(monkeypatch, status, body):
    def fake_get(url, headers=None, timeout=None):
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))
    monkeypatch.setattr(resources.httpx, "get", fake_get)


def test_model_host_stats(monkeypatch):
    monkeypatch.setenv("MODEL_HOST_URL", "http://gpu:8079")
    _respond(monkeypatch, 200, {"gpus": [{"name": "RTX", "util": 87.0}]})
    out = resources.model_host()
    assert out["gpus"][0]["util"] == 87.0 and out["url"] == "http://gpu:8079"


def test_an_old_model_host_without_stats_says_so(monkeypatch):
    monkeypatch.setenv("MODEL_HOST_URL", "http://gpu:8079")
    _respond(monkeypatch, 404, {"error": "not found"})
    assert "no live stats" in resources.model_host()["error"]


def test_unreachable_sources_report_instead_of_raising(monkeypatch):
    monkeypatch.setenv("OLLAMA_URL", "http://gpu:11434")

    def boom(*a, **kw):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(resources.httpx, "get", boom)
    assert "unreachable" in resources.ollama()["error"]


def test_ollama_loaded_models(monkeypatch):
    monkeypatch.setenv("OLLAMA_URL", "http://gpu:11434")
    _respond(monkeypatch, 200, {"models": [{"name": "qwen", "size": 10, "size_vram": 8}]})
    assert resources.ollama()["loaded"] == [{"name": "qwen", "size": 10, "vram": 8, "expires": ""}]


def _cpu(total, system):
    return {"cpu_stats": {"cpu_usage": {"total_usage": total}, "system_cpu_usage": system, "online_cpus": 4}}


def test_container_cpu_needs_two_samples():
    st = _cpu
    assert resources.container_cpu("t-sbx", st(100, 1000)) is None
    assert resources.container_cpu("t-sbx", st(150, 1100)) == 200.0  # 50/100 of all 4 cores = 2 cores busy


def test_endpoint_flags_missing_prices(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1")
    out = resources.endpoint()
    assert out["remote"] is True and out["priced"] is False
    assert config.LLM_BASE_URL == "https://api.example.com/v1"
