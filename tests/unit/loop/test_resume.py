import pytest

from app.core import store
from app.loop import pipeline, resume


@pytest.fixture
def projects(monkeypatch, tmp_path):
    """Three projects as a restart finds them: one in the middle of its build, one drafting requirements, one the
    user stopped. `started`: the builds queued."""
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    started = []
    monkeypatch.setattr(pipeline, "start_build", lambda pid: started.append(pid))
    ids = {}
    for name, status, job in (("built", "building", "pipeline.run"), ("drafted", "requirements", "discovery.draft"),
                              ("stopped", "stopped", "pipeline.run")):
        p = store.create_project(name, "test")
        store.update(p["id"], status=status, job=job, phase_detail="was busy")
        ids[name] = p["id"]
    return ids, started


def test_without_the_setting_an_interrupted_project_waits_for_continue(projects):
    ids, started = projects
    assert resume.recover() == [] and started == []
    assert store.load(ids["built"])["status"] == "stopped"
    assert store.load(ids["built"])["phase_detail"] == resume.STOPPED
    assert store.load(ids["drafted"])["phase_detail"] == resume.STOPPED
    assert store.load(ids["stopped"])["phase_detail"] == "was busy"  # not interrupted: the user stopped it


def test_with_the_setting_an_interrupted_build_is_queued_again(projects, monkeypatch):
    """The office PC went down at night and came back in the morning: the build stood still until somebody pressed
    Continue loop."""
    monkeypatch.setenv("RESUME_ON_START", "true")
    ids, started = projects
    assert resume.recover(now=1000.0) == [ids["built"]] and started == [ids["built"]]
    assert store.load(ids["built"])["resumed"] == [1000.0]
    assert "continues by itself" in store.read_events(ids["built"], 0)[0][-1]["text"]
    # only a build: a draft of the requirements is not started as one, and what the user stopped stays stopped
    assert store.load(ids["drafted"])["status"] == "stopped" and "resumed" not in store.load(ids["drafted"])


@pytest.mark.parametrize("job", ["pipeline.after_features", "audit.run"])
def test_the_hardening_and_an_audit_are_continued_too(projects, monkeypatch, job):
    monkeypatch.setenv("RESUME_ON_START", "true")
    ids, _ = projects
    store.update(ids["built"], status="verifying", job=job)
    assert resume.recover() == [ids["built"]]


def test_an_engine_that_keeps_restarting_does_not_start_the_build_for_ever(projects, monkeypatch):
    monkeypatch.setenv("RESUME_ON_START", "true")
    ids, started = projects
    pid = ids["built"]
    for n in range(resume.RESUMES):
        assert resume.recover(now=1000.0 + 60 * n) == [pid]
        store.update(pid, status="building")  # the build ran, and the engine went down again
    assert resume.recover(now=1300.0) == [] and len(started) == resume.RESUMES
    p = store.load(pid)
    assert p["status"] == "stopped" and p["phase_detail"] == resume.TOO_OFTEN
    store.update(pid, status="building")
    assert resume.recover(now=1000.0 + resume.WINDOW + 200) == [pid]  # an hour later it may again
    assert len(store.load(pid)["resumed"]) == 1


def test_a_build_that_cannot_be_started_waits_as_before(projects, monkeypatch):
    monkeypatch.setenv("RESUME_ON_START", "true")
    ids, _ = projects

    def refuse(pid):
        raise RuntimeError("2 user stories are not ready")
    monkeypatch.setattr(pipeline, "start_build", refuse)
    assert resume.recover() == []
    p = store.load(ids["built"])
    assert p["status"] == "stopped" and "resumed" not in p
    assert "not continued by itself: 2 user stories are not ready" in store.read_events(ids["built"], 0)[0][-1]["text"]


def test_an_archived_project_is_not_continued(projects, monkeypatch):
    monkeypatch.setenv("RESUME_ON_START", "true")
    ids, started = projects
    store.update(ids["built"], archived=True)
    assert resume.recover() == [] and started == []


def test_a_build_started_before_the_job_was_noted_is_continued_too(projects, monkeypatch):
    """The office PC's project when RESUME_ON_START arrived: building, three lanes, and no `job` in its data."""
    monkeypatch.setenv("RESUME_ON_START", "true")
    ids, started = projects
    lanes = {"F2": {"status": "building"}}
    plan = {"features": [{"id": "F1", "title": "one", "requirements": [], "status": "active"}], "contract": ""}
    store.mutate(ids["built"], lambda p: (p.pop("job"), p.update(plan=plan, lanes=lanes)))
    store.mutate(ids["drafted"], lambda p: (p.pop("job"), p.update(plan=plan)))  # a draft is not a build
    assert resume.recover(now=1000.0) == [ids["built"]] and started == [ids["built"]]
    assert store.load(ids["built"])["lanes"] == {}  # no lane survived the restart: the card does not count them


def test_a_building_project_without_a_plan_or_a_job_is_not_started(projects, monkeypatch):
    monkeypatch.setenv("RESUME_ON_START", "true")
    ids, started = projects
    store.mutate(ids["built"], lambda p: p.pop("job"))
    assert resume.recover(now=1000.0) == [] and started == []


def test_a_dispute_the_restart_cut_is_closed_so_the_stub_goes_on(projects, monkeypatch):
    ids, _ = projects
    stub = {"state": "disputed", "why": "test", "calls": [], "check": "pytest x", "step": 5, "trying": True}
    store.update(ids["built"], stub_plan={"stubs": {"m.py:a": stub}, "links": {}, "calls": {}, "typecheck": ""})
    said = []
    emit = store.emit
    monkeypatch.setattr(store, "emit", lambda pid, kind, text="", **kw: (said.append(text), emit(pid, kind, text))[1])
    resume.recover(now=1000.0)
    now = store.load(ids["built"])["stub_plan"]["stubs"]["m.py:a"]
    assert (now["state"], now["step"], now["trying"]) == ("unfilled", 5, True)  # begin makes the step again
    assert any("cut a dispute about m.py:a" in t for t in said)
    assert "stub_plan" not in store.load(ids["stopped"]) or not store.load(ids["stopped"])["stub_plan"].get("stubs")

