import threading

import pytest

from app.agents.merger import Merger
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

    def run(self):
        assert (self.source, self.target, self.files) == (feature, "development", ["app.py"])
        assert store.load(self.pid)["orch"]["step"] == "merge"
        (self.ws / "app.py").write_text("x = 2 + 3\n")
        return {"ok": True, "result": "kept both"}

    monkeypatch.setattr(Merger, "run", run)
    with branches.resolving(merging.resolver(pid, threading.Event())):
        assert branches.finish(ws, feature, "development")
    assert (ws / "app.py").read_text() == "x = 2 + 3\n" and not git(ws, "status", "--porcelain")
    assert store.load(pid)["orch"]["step"] == "worker"  # back to the interrupted step
    assert any("kept both" in e["text"] for e in store.read_events(pid, 0)[0])


def test_markers_the_agent_left_fail_the_merge(pid, monkeypatch):
    ws = store.workspace(pid)
    feature = _diverged(ws)
    monkeypatch.setattr(Merger, "run", lambda self: {"ok": False, "result": "gave up"})
    with branches.resolving(merging.resolver(pid, threading.Event())), \
            pytest.raises(RuntimeError, match=r"left conflicts in app\.py: gave up"):
        branches.finish(ws, feature, "development")
    assert (ws / "app.py").read_text() == "x = 3\n" and not git(ws, "status", "--porcelain")


def test_a_stopped_job_does_not_start_the_merge_agent(pid, monkeypatch):
    ws = store.workspace(pid)
    feature = _diverged(ws)
    ev = threading.Event()
    ev.set()
    monkeypatch.setattr(Merger, "run", lambda self: pytest.fail("agent ran"))
    with branches.resolving(merging.resolver(pid, ev)), pytest.raises(runner.Stopped):
        branches.finish(ws, feature, "development")
    assert (ws / "app.py").read_text() == "x = 3\n"


def test_every_job_merges_with_the_merge_agent(pid, monkeypatch):
    ws = store.workspace(pid)
    feature = _diverged(ws)
    monkeypatch.setattr(Merger, "run",
                        lambda self: (self.ws / "app.py").write_text("x = 5\n") and {"result": "ok"})
    runner.launch(pid, lambda p, ev: branches.finish(ws, feature, "development"))
    assert runner.wait(pid, 10)
    assert (ws / "app.py").read_text() == "x = 5\n" and store.load(pid).get("status") != "error"


def test_a_resolution_that_does_not_parse_goes_back_to_the_merge_agent(pid, monkeypatch):
    """RecipeManager F4: the merge agent left recipe_service.py broken and the loop went on with it."""
    ws = store.workspace(pid)
    feature = _diverged(ws)
    runs = []

    def run(self):
        runs.append(self.problems)
        (self.ws / "app.py").write_text("x = 5\n" if self.problems else "    x = (\n")
        return {"ok": True, "result": "done"}

    monkeypatch.setattr(Merger, "run", run)
    with branches.resolving(merging.resolver(pid, threading.Event())):
        assert branches.finish(ws, feature, "development")
    assert runs[0] == "" and runs[1].startswith("- app.py: line 1:") and len(runs) == 2
    assert (ws / "app.py").read_text() == "x = 5\n"


def test_a_resolution_that_still_does_not_parse_is_reported_and_the_merge_goes_on(pid, monkeypatch):
    ws = store.workspace(pid)
    feature = _diverged(ws)

    def run(self):
        (self.ws / "app.py").write_text("    x = (\n")
        return {"ok": True, "result": "done"}

    monkeypatch.setattr(Merger, "run", run)
    with branches.resolving(merging.resolver(pid, threading.Event())):
        assert branches.finish(ws, feature, "development")
    warns = [e["text"] for e in store.read_events(pid, 0)[0] if e["kind"] == "warn"]
    assert any("still do not parse" in w and "app.py" in w for w in warns)
