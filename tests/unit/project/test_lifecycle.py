import threading

import pytest

from app.project import lifecycle
from app.loop import pipeline
from app.core import store
from app.loop import actions
from app.loop import runner


def proj(**kw):
    return {"name": "x", "requirements": [{"id": "REQ-1", "title": "a", "acceptance_criteria": ["c"]}], **kw}


def test_stages_move_and_log_back_steps():
    p = proj()
    assert lifecycle.stage(p) == "idea"
    assert lifecycle.set_stage(p, "planning", "planned", "planner")
    assert not lifecycle.set_stage(p, "planning", "again")
    lifecycle.set_stage(p, "requirements", "stories changed", "user")
    texts = [d["text"] for d in p["decisions"]]
    assert texts == ["idea -> planning: planned", "planning -> requirements (back): stories changed"]
    with pytest.raises(ValueError):
        lifecycle.set_stage(p, "nowhere", "x")


def test_approval_is_bound_to_the_artifact(monkeypatch):
    monkeypatch.setenv("APPROVE_REQUIREMENTS", "true")
    p = proj()
    assert lifecycle.needs(p, "requirements")
    lifecycle.request(p, "requirements", "summary")
    out = lifecycle.decide(p, True, "looks good")
    assert out["approved"] and p["approval"] is None and not lifecycle.needs(p, "requirements")
    p["requirements"][0]["acceptance_criteria"] = ["changed"]
    assert lifecycle.needs(p, "requirements")  # a changed artifact needs approval again


def test_disabled_gates_never_ask(monkeypatch):
    monkeypatch.setenv("APPROVE_ARCHITECTURE", "false")
    assert not lifecycle.needs(proj(plan={"stack": "py"}), "architecture")


def test_rejection_sends_the_project_back(monkeypatch):
    p = proj(stage="planning")
    lifecycle.request(p, "architecture", "plan")
    lifecycle.decide(p, False, "use sqlite")
    assert lifecycle.stage(p) == "planning"
    kinds = [d["kind"] for d in p["decisions"]]
    assert kinds == ["request", "rejection"] and "use sqlite" in p["decisions"][-1]["text"]
    p = proj(stage="qa")
    lifecycle.request(p, "acceptance", "report")
    lifecycle.decide(p, False, "")
    assert lifecycle.stage(p) == "implementation"
    with pytest.raises(RuntimeError):
        lifecycle.decide(p, True)


def test_markdown_lists_decisions():
    p = proj()
    lifecycle.set_stage(p, "discovery", "concept", "thinker")
    md = lifecycle.markdown(p)
    assert md.startswith("# Decisions: x") and "Stage: **discovery**" in md and "thinker: idea -> discovery" in md


# --------------------------------------------------------------------------- pipeline checkpoints
@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("calc", "a calculator")
    p["requirements"] = proj()["requirements"]
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [], "setup_command": "", "test": {}, "run": {}}
    p["plan_reqs"] = ["REQ-1"]
    store.save(p)
    return p["id"]


def test_architecture_checkpoint_stops_then_resumes(project, monkeypatch):
    monkeypatch.setenv("APPROVE_ARCHITECTURE", "true")
    pipeline.run(project, threading.Event())  # stops before building anything
    p = store.load(project)
    assert p["status"] == "awaiting_approval" and p["approval"]["gate"] == "architecture"
    assert "CONTRACT:\nc" in p["approval"]["summary"]
    started = []
    monkeypatch.setattr(pipeline, "start_build", lambda pid: started.append(pid))
    actions.resolve_approval(project, True, "ok")
    p = store.load(project)
    assert started == [project] and p["approval"] is None and lifecycle.approved(p, "architecture")
    assert (store.workspace(project) / ".loopsmith" / "DECISIONS.md").read_text().count("approval") >= 1


def test_rejected_architecture_is_replanned_with_feedback(project, monkeypatch):
    monkeypatch.setenv("APPROVE_ARCHITECTURE", "true")
    pipeline.run(project, threading.Event())
    actions.resolve_approval(project, False, "use a web UI")
    p = store.load(project)
    assert p["plan"] is None and p["plan_feedback"] == "use a web UI" and p["status"] == "draft"


def test_scope_change_needs_approval(project, monkeypatch):
    monkeypatch.setenv("APPROVE_SCOPE", "true")
    p = store.load(project)
    p["requirements"].append({"id": "REQ-2", "title": "new", "acceptance_criteria": ["x"]})
    store.save(p)
    pipeline.run(project, threading.Event())
    p = store.load(project)
    assert p["approval"]["gate"] == "scope" and "REQ-2" in p["approval"]["summary"]
    assert "REQ-1" not in p["approval"]["summary"]


def test_acceptance_rejection_becomes_guidance(project, monkeypatch):
    p = store.load(project)
    lifecycle.request(p, "acceptance", "report")
    p["status"] = "awaiting_approval"
    store.save(p)
    actions.resolve_approval(project, False, "the output needs colours")
    p = store.load(project)
    assert p["status"] == "needs_attention" and p["notes"][-1] == "Acceptance feedback: the output needs colours"
    assert lifecycle.stage(p) == "implementation"


def test_orchestrator_step_is_recorded_and_cleared_when_the_run_ends(project):
    runner.step(project, "setup", "Setup: `pip install -r requirements.txt`")
    p = store.load(project)
    assert p["orch"]["step"] == "setup" and p["phase_detail"].startswith("Setup:") and p["orch"]["since"] > 0

    def job(pid, stop_ev):
        runner.step(pid, "worker", "Worker TKT-1: build it")

    def failing(pid, stop_ev):
        runner.step(pid, "review", "QA reviewing REQ-1")
        raise ValueError("boom")

    for target in (job, failing):
        runner.launch(project, target)
        runner._threads[project].join(5)
        assert store.load(project)["orch"] is None
    assert store.load(project)["status"] == "error"
