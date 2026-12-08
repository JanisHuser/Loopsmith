import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import projects as api
from app.core import store
from app.loop import analysis, runner
from tests.unit import gitrepo


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    launched = []
    monkeypatch.setattr(runner, "launch", lambda pid, target, *a: launched.append(target))
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app), launched


def test_creating_a_project_from_existing_code_starts_the_analysis(client, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    gitrepo.init(src)
    gitrepo.commit(src, {"calc.py": "print(1)\n"}, "init")
    c, launched = client
    r = c.post("/api/projects", json={"name": "calc", "repo": {"mode": "clone", "url": str(src)}})
    assert r.status_code == 200 and r.json()["repo"]["mode"] == "clone"
    assert launched == [analysis.job]


def test_a_new_project_starts_nothing(client):
    c, launched = client
    assert c.post("/api/projects", json={"name": "calc"}).status_code == 200
    assert launched == []
