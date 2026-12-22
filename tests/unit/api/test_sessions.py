import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import sessions as api
from app.core import store


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("calc", "a calculator")["id"]
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app), pid


def test_upload_list_and_download_a_file(client):
    c, pid = client
    r = c.post(f"/api/projects/{pid}/chat-files", params={"name": "my file.bin"}, content=b"\x00\x01\x02")
    assert r.status_code == 200 and r.json()["name"] == "my file.bin" and r.json()["size"] == 3
    assert [f["name"] for f in c.get(f"/api/projects/{pid}/chat-files").json()] == ["my file.bin"]
    d = c.get(f"/api/projects/{pid}/chat-files/my%20file.bin")
    assert d.status_code == 200 and d.content == b"\x00\x01\x02"
    assert "attachment" in d.headers["content-disposition"]
    assert c.get(f"/api/projects/{pid}/chat-files/nope").status_code == 404


def test_a_message_with_an_unknown_file_is_refused(client):
    c, pid = client
    sid = store.create_session(pid, "ask")["id"]
    r = c.post(f"/api/projects/{pid}/sessions/{sid}/message", json={"text": "hi", "files": ["missing.txt"]})
    assert r.status_code == 400 and "no uploaded file" in r.json()["detail"]


def test_the_chat_agents_are_listed_and_a_new_chat_has_a_neutral_title(client):
    c, pid = client
    names = [a["name"] for a in c.get("/api/chat-agents").json()]
    assert names == ["thinker", "realist", "analyst", "builder", "designer", "honeypot", "reporter", "requirements",
                     "architect"]
    assert c.post(f"/api/projects/{pid}/sessions", json={}).json()["title"] == "New chat"
