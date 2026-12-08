import threading

import pytest

from app.agents import analyst
from app.core import store
from app.loop import actions, analysis, discovery, pipeline, runner
from app.project import notes
from tests.unit import gitrepo

TEXT = "## Purpose\nA calculator CLI.\n## Architecture\ncalc.py parses argv and calls add().\n" * 5


@pytest.fixture
def projects(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    return tmp_path


def _clone(tmp_path, files):
    src = tmp_path / "src"
    src.mkdir()
    gitrepo.init(src)
    gitrepo.commit(src, files, "init")
    return store.create_project("calc", "", {"mode": "clone", "url": str(src)})["id"]


@pytest.fixture
def cloned(projects):
    return _clone(projects, {"calc.py": "def add(a, b):\n    return a + b\n", "tests/test_calc.py": "",
                             "README.md": "x"})


@pytest.fixture
def agent(monkeypatch):
    """The analyst, scripted: `text` is what it saves; `runs` counts its runs."""
    state = {"text": TEXT, "runs": 0, "inventory": ""}

    def analyse(pid, inventory, should_stop=None, meter=None):
        state["runs"] += 1
        state["inventory"] = inventory
        return {"ok": bool(state["text"]), "result": "analysed"}, state["text"]

    monkeypatch.setattr(analyst, "analyse", analyse)
    return state


def test_existing_code_is_analysed_once_and_saved_as_a_note(cloned, agent):
    assert analysis.needed(store.load(cloned))
    rec = analysis.ensure(cloned, threading.Event())
    assert (rec["status"], rec["note"]) == ("done", "docs/notes/codebase-analysis.md")
    body = notes.read(cloned, notes.ANALYSIS)
    assert body.startswith("# Codebase analysis") and "FIXED" in body
    assert "calc.py parses argv" in body and "## Inventory" in body and "tests/test_calc.py" in agent["inventory"]
    assert "codebase-analysis.md" in notes.context(cloned)  # every agent sees it
    assert "analysis: docs/notes/codebase-analysis.md" in [c["subject"] for c in store.git_log(cloned)]
    analysis.ensure(cloned, threading.Event())
    assert agent["runs"] == 1 and not analysis.needed(store.load(cloned))


def test_a_failed_analysis_keeps_the_inventory_and_is_tried_again(cloned, agent):
    agent["text"] = ""
    assert analysis.ensure(cloned, threading.Event())["status"] == "failed"
    assert "only the inventory" in notes.read(cloned, notes.ANALYSIS)
    assert analysis.needed(store.load(cloned))
    agent["text"] = TEXT
    assert analysis.ensure(cloned, threading.Event())["status"] == "done"
    assert agent["runs"] == 2


def test_new_projects_are_not_analysed(projects, agent):
    p = store.create_project("calc", "a calculator")
    assert not analysis.needed(p)
    assert analysis.ensure(p["id"], threading.Event()) == {}
    assert agent["runs"] == 0


def test_a_repo_without_code_needs_no_analyst(projects, agent):
    pid = _clone(projects, {"README.md": "# idea"})
    assert analysis.ensure(pid, threading.Event())["status"] == "done"
    assert agent["runs"] == 0 and notes.list_(pid) == []


def test_a_stopped_analysis_saves_nothing(cloned, agent):
    ev = threading.Event()
    ev.set()
    with pytest.raises(runner.Stopped):
        analysis.ensure(cloned, ev)
    assert analysis.needed(store.load(cloned))


def test_the_job_puts_the_status_back(cloned, agent):
    store.update(cloned, status="draft")
    analysis.job(cloned, threading.Event())
    p = store.load(cloned)
    assert p["status"] == "draft" and "Codebase analysed" in p["phase_detail"]


def test_drafting_and_the_loop_analyse_first(cloned, monkeypatch):
    order = []
    monkeypatch.setattr(analysis, "ensure", lambda pid, ev, force=False: order.append("analysis"))
    monkeypatch.setattr(discovery, "think", lambda pid: order.append("thinker"))
    monkeypatch.setattr(discovery, "realize", lambda pid: order.append("realist") or [])
    discovery.draft(cloned, threading.Event())
    assert order == ["analysis", "thinker", "realist"]
    order.clear()
    monkeypatch.setattr(pipeline, "between_iterations", lambda *a, **k: order.append("changes"))
    monkeypatch.setattr(pipeline, "_approved_until_build", lambda *a: order.append("plan") and False)
    pipeline.run(cloned, threading.Event())
    assert order == ["analysis", "changes", "plan"]


def test_analyse_on_request_only_for_existing_code(projects, cloned, monkeypatch):
    launched = []
    monkeypatch.setattr(runner, "launch", lambda pid, target: launched.append((pid, target)))
    actions.analyse_codebase(cloned)
    assert launched == [(cloned, analysis.job)]
    with pytest.raises(RuntimeError, match="existing or forked"):
        actions.analyse_codebase(store.create_project("new", "")["id"])
