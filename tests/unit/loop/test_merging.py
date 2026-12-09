import threading

import pytest

from app.core import store
from app.loop import merging, runner
from app.workspace import branches

from ..gitrepo import commit, git


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("calc", "a calculator")["id"]


def _diverged(ws) -> str:
    commit(ws, {"app.py": "x = 1\n"}, "base")
    branches.ensure_dev(ws)
    feature = branches.start(ws, branches.feature_branch(1, "two"))
    commit(ws, {"app.py": "x = 2\n"}, "feature")
    git(ws, "checkout", "-q", "development")
    commit(ws, {"app.py": "x = 3\n"}, "development")
    return feature


def test_the_merge_agent_resolves_a_code_conflict_and_the_loop_goes_on(pid, monkeypatch):
    ws = store.workspace(pid)
    feature = _diverged(ws)
    store.update(pid, orch={"step": "worker", "detail": "building", "since": 1.0})

    def resolve(pid_, ws_, source, target, files, **kw):
        assert (source, target, files) == (feature, "development", ["app.py"])
        assert store.load(pid_)["orch"]["step"] == "merge"
        (ws_ / "app.py").write_text("x = 2 + 3\n")
        return {"ok": True, "result": "kept both"}

    monkeypatch.setattr(merging.merger, "resolve", resolve)
    with branches.resolving(merging.resolver(pid, threading.Event())):
        assert branches.finish(ws, feature, "development")
    assert (ws / "app.py").read_text() == "x = 2 + 3\n" and not git(ws, "status", "--porcelain")
    assert store.load(pid)["orch"]["step"] == "worker"  # back to the interrupted step
    assert any("kept both" in e["text"] for e in store.read_events(pid, 0)[0])


def test_markers_the_agent_left_fail_the_merge(pid, monkeypatch):
    ws = store.workspace(pid)
    feature = _diverged(ws)
    monkeypatch.setattr(merging.merger, "resolve", lambda *a, **k: {"ok": False, "result": "gave up"})
    with branches.resolving(merging.resolver(pid, threading.Event())), \
            pytest.raises(RuntimeError, match=r"left conflicts in app\.py: gave up"):
        branches.finish(ws, feature, "development")
    assert (ws / "app.py").read_text() == "x = 3\n" and not git(ws, "status", "--porcelain")


def test_a_stopped_job_does_not_start_the_merge_agent(pid, monkeypatch):
    ws = store.workspace(pid)
    feature = _diverged(ws)
    ev = threading.Event()
    ev.set()
    monkeypatch.setattr(merging.merger, "resolve", lambda *a, **k: pytest.fail("agent ran"))
    with branches.resolving(merging.resolver(pid, ev)), pytest.raises(runner.Stopped):
        branches.finish(ws, feature, "development")
    assert (ws / "app.py").read_text() == "x = 3\n"


def test_every_job_merges_with_the_merge_agent(pid, monkeypatch):
    ws = store.workspace(pid)
    feature = _diverged(ws)
    monkeypatch.setattr(merging.merger, "resolve",
                        lambda pid_, ws_, *a, **k: (ws_ / "app.py").write_text("x = 5\n") and {"result": "ok"})
    runner.launch(pid, lambda p, ev: branches.finish(ws, feature, "development"))
    assert runner.wait(pid, 10)
    assert (ws / "app.py").read_text() == "x = 5\n" and store.load(pid).get("status") != "error"
