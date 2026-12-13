import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import files as files_api
from app.api import git as git_api
from app.core import store
from app.workspace import branches, clones

from ..gitrepo import git

BRANCH = "loopsmith-ai/feature-1/add"


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    app = FastAPI()
    app.include_router(files_api.router)
    app.include_router(git_api.router)
    pid = store.create_project("calc", "a calculator")["id"]
    main = store.main_workspace(pid)
    branches.ensure_dev(main)
    (main / "calc.py").write_text("print(1)\n")
    git(main, "add", "-A")
    git(main, "commit", "-qm", "calculator")
    features = [{"id": "F1", "goal": "Add", "status": "active"}]
    store.mutate(pid, lambda p: p.update(plan={"contract": "", "features": features}))
    return TestClient(app), pid


def test_the_code_tab_shows_a_running_features_work_from_its_clone(client):
    c, pid = client
    clone = clones.ensure(pid, "F1", BRANCH)
    (clone / "add.py").write_text("def add(a, b):\n    return a + b\n")
    git(clone, "add", "-A")
    git(clone, "commit", "-qm", "TKT-1: add")
    base = f"/api/projects/{pid}"
    assert [w["id"] for w in c.get(f"{base}/workspaces").json()] == ["main", "F1"]
    assert "add.py" not in c.get(f"{base}/tree").json()  # main has none of it until the feature is collected
    assert "add.py" in c.get(f"{base}/tree?ws=F1").json()
    assert c.get(f"{base}/file?path=add.py&ws=F1").json()["content"].startswith("def add")
    assert c.get(f"{base}/file?path=add.py").status_code == 404
    assert [b["name"] for b in c.get(f"{base}/git/branches?ws=F1").json()] == [BRANCH]
    log = c.get(f"{base}/git/log?ref={BRANCH}&ws=F1").json()
    assert log[0]["subject"] == "TKT-1: add"
    dev = [x["subject"] for x in c.get(f"{base}/git/log?ref={clones.REMOTE}/development&ws=F1").json()]
    assert "calculator" in dev and "TKT-1: add" not in dev  # what the feature is compared with
    assert c.get(f"{base}/git/commit/{log[0]['hash']}?ws=F1").json()["files"][0]["path"] == "add.py"
    assert c.get(f"{base}/git/commit/{log[0]['hash']}").status_code in (400, 404)  # not in main


def test_a_feature_without_a_clone_is_not_found(client):
    c, pid = client
    base = f"/api/projects/{pid}"
    assert c.get(f"{base}/tree?ws=F1").status_code == 404
    assert c.get(f"{base}/git/branches?ws=F9").status_code == 404
    assert c.get(f"{base}/tree?ws=../x").status_code in (400, 404)
