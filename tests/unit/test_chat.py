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


def test_upsert_story_creates_a_linked_requirement_and_updates(project):
    hooks = chat._req_hooks(project)
    out = hooks["upsert_story"](title="Plot", as_a="student", i_want="to plot f(x)", so_that="I see the curve",
                                acceptance_criteria="- typing x^2 draws a parabola\n- axes are labelled")
    p = store.load(project)
    st, r = p["stories"][0], p["requirements"][0]
    assert out.startswith("saved US-1 (requirements: REQ-1") and st["requirements"] == ["REQ-1"]
    assert r["acceptance_criteria"] == ["typing x^2 draws a parabola", "axes are labelled"] and r["stories"] == ["US-1"]
    hooks["upsert_requirement"](title="Fast", acceptance_criteria=["renders < 100 ms"], kind="non_functional")
    hooks["upsert_story"](id="US-1", requirements="REQ-1, REQ-2", edge_cases="- empty input")
    p = store.load(project)
    assert p["stories"][0]["requirements"] == ["REQ-1", "REQ-2"] and p["stories"][0]["edge_cases"] == ["empty input"]
    assert p["stories"][0]["story"]["as_a"] == "student"  # untouched fields stay
    assert p["requirements"][1]["kind"] == "non_functional"
    listing = hooks["list_requirements"]()
    assert "USER STORIES:\nUS-1 Plot: As a student" in listing and "REQ-2 [must, non-functional] Fast" in listing
    assert hooks["upsert_story"]().startswith("error: a new story needs a title")


def test_answered_questions_leave_the_concept(project):
    concept = discovery.normalize_concept({"problem": "p", "open_questions": "- floats?\n- units?"})
    store.update(project, concept=concept)
    update = chat._req_hooks(project)["update_concept"]
    update(open_questions=["units?"], decisions=["floats: yes"])
    assert store.load(project)["concept"]["open_questions"] == ["units?"]
    update(open_questions=[])
    c = store.load(project)["concept"]
    assert c["open_questions"] == [] and c["decisions"] == ["floats: yes"] and c["problem"] == "p"
    update(problem="")  # an empty problem is ignored, not wiped
    assert store.load(project)["concept"]["problem"] == "p"
