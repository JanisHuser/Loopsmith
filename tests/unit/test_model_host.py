"""model-host/model_host.py: a program of its own, standard library only."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def host(tmp_path):
    spec = importlib.util.spec_from_file_location("model_host", Path("model-host/model_host.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ARGS = SimpleNamespace(models_dir=str(tmp_path), hf_endpoint="https://hub.invalid", hf_token="")
    return module


class Head:
    status, headers = 200, {"X-Linked-Size": str(20 * 2**30)}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_a_download_the_disk_cannot_hold_never_starts(host, monkeypatch):
    asked = []
    monkeypatch.setattr(host.urllib.request, "urlopen", lambda req, **k: asked.append(req.method) or Head())
    monkeypatch.setattr(host.shutil, "disk_usage", lambda p: SimpleNamespace(free=5 * 2**30))
    d = {"id": "1", "repo": "a/b", "files": ["m.gguf"], "total": 0, "done": 0, "status": "queued", "error": "",
         "speed": 0, "started": 0.0, "cancel": False}
    host._download(d)
    assert d["status"] == "error" and "16.0 GB more are needed" in d["error"] and asked == ["HEAD"]
