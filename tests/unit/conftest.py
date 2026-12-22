import os
import tempfile

# config.py creates its data directory at import time: point it somewhere disposable before anything imports app.
os.environ.setdefault("LOOPSMITH_DATA", tempfile.mkdtemp(prefix="loopsmith-test-"))
os.environ["SANDBOX"] = "off"
os.environ["LOOPSMITH_KEY"] = "the-key-of-the-tests"

import pytest

from app.core import config, workers


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    """Every test gets its own empty settings.json, so global defaults apply."""
    monkeypatch.setattr(config, "SETTINGS_FILE", tmp_path / "settings.json")
    config._cache["mtime"] = None
    config._cache["data"] = {}
    for k in config.FIELDS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CONTEXT_FROM_SERVER", "false")  # offline: no asking model servers for their window
    workers.reset()  # model-server busy counts and down marks are process-wide
    yield
    config._cache["mtime"] = None
