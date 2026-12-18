from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import models as api
from app.core import config, workers
from tests.unit.core.test_workers import MAC, _fake_get


def test_the_models_page_lists_the_servers(monkeypatch):
    monkeypatch.setenv("LLM_WORKERS", MAC)
    monkeypatch.setattr(workers.httpx, "get", _fake_get({config.LLM_BASE_URL: ["local-model"], MAC: ["local-model"]}))
    app = FastAPI()
    app.include_router(api.router)
    r = TestClient(app).get("/api/models/servers").json()
    assert [s["url"] for s in r["servers"]] == [config.LLM_BASE_URL, MAC] and r["error"] == ""
    assert all(s["ok"] and not s["missing"] for s in r["servers"])
    assert r["unserved"] == []  # both have the one model every role asks for
