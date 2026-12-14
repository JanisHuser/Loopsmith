import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import plugins as api
from app.core import config, store

PAGE = """---
id: 01a12b01-39b2-7ea6-994a-d246d4ab6825
kind: functional
modality: must
---

# Adds

> It adds.

## Fit criterion

1 + 1 gives 2.
"""


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path, raising=False)
    pid = store.create_project("p", "x")["id"]
    f = store.workspace(pid) / "model/requirements/adds.md"
    f.parent.mkdir(parents=True)
    f.write_text(PAGE)
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app), f"/api/projects/{pid}/plugins", pid


def test_switch_on_import_and_export(client):
    c, url, pid = client
    cg = next(x for x in c.get(url).json() if x["name"] == "companygraph")
    assert not cg["on"] and cg["lends"] == ["context", "source", "sink"]
    assert c.post(f"{url}/companygraph/import", json={}).status_code == 400  # not switched on
    listed = c.put(f"{url}/companygraph", json={"on": True, "options": {"product": ""}}).json()
    assert next(x for x in listed if x["name"] == "companygraph")["on"]
    assert c.post(f"{url}/companygraph/import", json={}).json()["created"] == ["REQ-1 Adds"]
    assert store.load(pid)["requirements"] == []
    c.post(f"{url}/companygraph/import", json={"save": True})
    assert store.load(pid)["requirements"][0]["acceptance_criteria"] == ["1 + 1 gives 2."]
    assert "docs/companygraph/model/requirements/adds.md" in c.post(f"{url}/companygraph/export").json()["files"]


def test_bad_requests_are_refused_with_the_reason(client):
    c, url, _ = client
    assert c.put(f"{url}/nope", json={"on": True}).status_code == 400
    r = c.put(f"{url}/companygraph", json={"on": True, "options": {"x": "y"}})
    assert r.status_code == 400 and "unknown option" in r.json()["detail"]
    assert c.get("/api/projects/none/plugins").status_code == 404


def test_a_plugin_that_was_removed_can_be_switched_off(client):
    c, url, pid = client
    store.mutate(pid, lambda p: p.update(plugins={"gone": {}}))
    assert next(x for x in c.get(url).json() if x["name"] == "gone")["error"]
    assert all(x["name"] != "gone" for x in c.put(f"{url}/gone", json={"on": False}).json())
