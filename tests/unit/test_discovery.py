import threading

import pytest

from app import discovery, llm, pipeline, store

CONCEPT = {"problem": "Slow math", "goals": ["fast"], "functionality": "- add\n- sub", "constraints": [],
           "open_questions": ["floats?"], "decisions": ["CLI only"]}
STORY = {"title": "Add", "acceptance_criteria": ["2+3 prints 5"], "verification": "automated", "priority": "must",
         "story": {"as_a": "user", "i_want": "to add", "so_that": "speed"}, "complexity": 2,
         "scores": {"clarity": 4, "business_value": 5}, "edge_cases": ["negatives"]}


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("calc", "a calculator")["id"]


@pytest.fixture
def model(monkeypatch):
    """Scripted ask_json: the Thinker gets CONCEPT, the Realist the given stories (validated like the real one)."""
    calls = []
    answers = {"stories": [STORY, {**STORY, "title": "Vague", "scores": {"clarity": 1}}]}

    def ask_json(system, user, validate, **kw):
        calls.append((kw["meter"]["role"], user))
        data = dict(CONCEPT) if "Thinker" in system else {"requirements": [dict(r) for r in answers["stories"]],
                                                           "questions": ["units?"], "concerns": ["too vague"]}
        validate(data)
        return data

    monkeypatch.setattr(llm, "ask_json", ask_json)
    return calls, answers


def test_draft_runs_thinker_then_realist(project, model):
    calls, _ = model
    discovery.draft(project, threading.Event())
    p = store.load(project)
    assert [c[0] for c in calls] == ["thinker", "realist"]
    assert p["concept"]["functionality"] == ["add", "sub"] and "Problem: Slow math" in calls[1][1]
    assert [r["id"] for r in p["requirements"]] == ["REQ-1", "REQ-2"]
    assert p["requirements"][0]["ready"] and p["requirements"][0]["score"] is not None
    assert p["requirements"][1]["missing"] == ["clarity 1 < 3: needs clarification"]
    assert p["questions"] == ["units?", "floats?"] and p["concerns"] == ["too vague"]
    assert (store.workspace(project) / ".loopsmith" / "CONCEPT.md").read_text().startswith("# Product concept")


def test_existing_concept_skips_the_thinker(project, model):
    calls, _ = model
    store.update(project, concept=discovery.normalize_concept(CONCEPT))
    discovery.draft(project, threading.Event())
    assert [c[0] for c in calls] == ["realist"]


def test_story_edits_survive_when_the_check_stays_valid(project, model):
    discovery.draft(project, threading.Event())
    p = store.load(project)
    p["requirements"][0]["check"] = {"command": "bash t.sh"}  # written by the verifier
    store.save(p)
    reqs = [dict(r) for r in store.load(project)["requirements"]]
    reqs[0]["edge_cases"] = ["zero"]
    reqs[0]["scores"] = {"clarity": 2}
    pipeline.set_requirements(project, reqs)
    r = store.load(project)["requirements"][0]
    assert r["check"] == {"command": "bash t.sh"} and r["edge_cases"] == ["zero"] and not r["ready"]


def test_gate_blocks_or_warns(project, model, monkeypatch):
    discovery.draft(project, threading.Event())
    monkeypatch.setattr(pipeline, "_launch", lambda *a: None)
    monkeypatch.setenv("STORY_GATE", "block")
    with pytest.raises(RuntimeError, match="REQ-2: clarity 1 < 3"):
        pipeline.start_build(project)
    monkeypatch.setenv("STORY_GATE", "warn")
    pipeline.start_build(project)
    evs, _ = store.read_events(project, 0)
    assert any(e["kind"] == "warn" and "incomplete user stories" in e["text"] for e in evs)


def test_concept_text_and_normalize():
    c = discovery.normalize_concept({"problem": " p ", "goals": "- a", "junk": 1})
    assert c == {"problem": "p", "goals": ["a"], "functionality": [], "constraints": [], "open_questions": [],
                 "decisions": []}
    assert discovery.concept_text(c) == "Problem: p\nGoals:\n- a" and discovery.concept_text(None) == ""


def test_last_activity_keeps_the_latest_event_per_role(project):
    store.emit(project, "agent", "thinking", role="builder:TKT-1")
    store.emit(project, "tool", "read_file(x)", role="builder:TKT-2")
    store.emit(project, "tool_result", "contents", role="builder:TKT-2")
    store.emit(project, "summary", "done", role="reviewer:REQ-1")
    store.emit(project, "phase", "no role")
    act = store.last_activity(project)
    assert act["builder"]["role"] == "builder:TKT-2" and act["builder"]["text"] == "read_file(x)"
    assert act["reviewer"]["text"] == "done" and set(act) == {"builder", "reviewer"}
