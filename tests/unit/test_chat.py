import pytest

from app import chat, discovery, pipeline, store


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("calc", "a calculator")["id"]


def test_thinker_has_the_handover_tool(project):
    names = [s["function"]["name"] for s in chat._toolbox(project, "requirements").schemas]
    assert "hand_over_to_realist" in names and "update_concept" in names
    assert "hand_over_to_realist" in chat.REQ_CHAT


def test_handover_needs_a_concept(project, monkeypatch):
    started = []
    monkeypatch.setattr(pipeline, "refine_requirements", lambda pid: started.append(pid))
    out = chat._req_hooks(project)["hand_over_to_realist"]()
    assert out.startswith("error: there is no product concept") and started == []


def test_handover_starts_the_realist_and_is_logged(project, monkeypatch):
    started = []
    monkeypatch.setattr(pipeline, "refine_requirements", lambda pid: started.append(pid))
    store.update(project, concept=discovery.normalize_concept({"problem": "plot functions", "goals": "- a graph"}))
    out = chat._req_hooks(project)["hand_over_to_realist"](note="user accepts the open questions")
    p = store.load(project)
    assert out.startswith("Handed over.") and started == [project]
    assert p["decisions"][-1]["by"] == "thinker" and "user accepts the open questions" in p["decisions"][-1]["text"]


def test_no_handover_while_a_job_runs(project, monkeypatch):
    monkeypatch.setattr(pipeline, "is_running", lambda pid: True)
    store.update(project, concept=discovery.normalize_concept({"problem": "p"}))
    assert chat._req_hooks(project)["hand_over_to_realist"]().startswith("error: a job is already running")
