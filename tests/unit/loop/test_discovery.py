import threading

import pytest

from app.loop import discovery, pipeline
from app.core import llm, store
from app.project.concept import concept_text
from app.project.concept import normalize_concept
from app.project import requirements
from app.loop import runner

CONCEPT = {"problem": "Slow math", "goals": ["fast"], "functionality": "- add\n- sub", "constraints": [],
           "open_questions": ["floats?"], "decisions": ["CLI only"]}
REQS = [{"title": "Adds", "kind": "functional", "acceptance_criteria": ["2+3 prints 5"], "verification": "automated",
         "priority": "must"},
        {"title": "Fast", "kind": "non_functional", "acceptance_criteria": ["answers in < 50 ms"]}]
STORY = {"title": "Add", "story": {"as_a": "user", "i_want": "to add", "so_that": "speed"}, "requirements": ["REQ-1",
                                                                                                         "REQ-2"],
         "complexity": 2, "scores": {"clarity": 4, "business_value": 5}, "edge_cases": ["negatives"]}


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
        data = dict(CONCEPT) if "Thinker" in system else {
            "requirements": [dict(r) for r in REQS], "stories": [dict(x) for x in answers["stories"]],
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
    assert [r["kind"] for r in p["requirements"]] == ["functional", "non_functional"]
    assert [x["id"] for x in p["stories"]] == ["US-1", "US-2"]
    assert p["stories"][0]["ready"] and p["stories"][0]["score"] is not None
    assert p["stories"][1]["missing"] == ["clarity 1 < 3: needs clarification"]
    assert p["requirements"][1]["stories"] == ["US-1", "US-2"]
    assert p["concept"]["open_questions"] == ["floats?", "units?"] and p["concerns"] == ["too vague"]
    assert p["questions"] == []  # no second list that answering in chat would never clear
    assert (store.workspace(project) / ".loopsmith" / "CONCEPT.md").read_text().startswith("# Product concept")


def test_existing_concept_skips_the_thinker(project, model):
    calls, _ = model
    store.update(project, concept=normalize_concept(CONCEPT))
    discovery.draft(project, threading.Event())
    assert [c[0] for c in calls] == ["realist"]


def test_edits_keep_the_check_and_story_edits_never_touch_it(project, model):
    discovery.draft(project, threading.Event())
    p = store.load(project)
    p["requirements"][0]["check"] = {"command": "bash t.sh"}  # written by the verifier
    store.save(p)
    reqs = [dict(r) for r in store.load(project)["requirements"]]
    reqs[0]["kind"] = "non_functional"  # kind and priority do not invalidate the test
    requirements.set_requirements(project, reqs)
    sts = [dict(x) for x in store.load(project)["stories"]]
    sts[0]["edge_cases"] = ["zero"]
    sts[0]["scores"] = {"clarity": 2}
    requirements.set_stories(project, sts)
    p = store.load(project)
    r, st = p["requirements"][0], p["stories"][0]
    assert r["check"] == {"command": "bash t.sh"} and r["kind"] == "non_functional"
    assert st["edge_cases"] == ["zero"] and not st["ready"] and "score" in st


def test_set_stories_assigns_ids_and_drops_derived_fields(project, model):
    discovery.draft(project, threading.Event())
    sts = [dict(x) for x in store.load(project)["stories"]]
    requirements.set_stories(project, [*sts, {"title": "New", "ready": True, "missing": []}])
    p = store.load(project)
    assert p["stories"][-1]["id"] == "US-3" and p["stories"][-1]["ready"] is False


def test_gate_blocks_or_warns(project, model, monkeypatch):
    discovery.draft(project, threading.Event())
    monkeypatch.setattr(runner, "launch", lambda *a: None)
    monkeypatch.setenv("STORY_GATE", "block")
    with pytest.raises(RuntimeError, match="US-2: clarity 1 < 3"):
        pipeline.start_build(project)
    monkeypatch.setenv("STORY_GATE", "warn")
    pipeline.start_build(project)
    evs, _ = store.read_events(project, 0)
    assert any(e["kind"] == "warn" and "incomplete user stories" in e["text"] for e in evs)


def test_concept_text_and_normalize():
    c = normalize_concept({"problem": " p ", "goals": "- a", "junk": 1})
    assert c == {"problem": "p", "goals": ["a"], "functionality": [], "constraints": [], "open_questions": [],
                 "decisions": []}
    assert concept_text(c) == "Problem: p\nGoals:\n- a" and concept_text(None) == ""


def test_last_activity_keeps_the_latest_event_per_role(project):
    store.emit(project, "agent", "thinking", role="builder:TKT-1")
    store.emit(project, "tool", "read_file(x)", role="builder:TKT-2")
    store.emit(project, "tool_result", "contents", role="builder:TKT-2")
    store.emit(project, "summary", "done", role="reviewer:REQ-1")
    store.emit(project, "phase", "no role")
    act = store.last_activity(project)
    assert act["builder"]["role"] == "builder:TKT-2" and act["builder"]["text"] == "read_file(x)"
    assert act["reviewer"]["text"] == "done" and set(act) == {"builder", "reviewer"}


def test_one_layer_projects_are_migrated_on_load(project):
    p = store.load(project)
    p.pop("stories", None)
    p["requirements"] = [{"id": "REQ-1", "title": "Add", "acceptance_criteria": ["c"], "verification": "automated",
                          "priority": "must", "story": {"as_a": "u", "i_want": "add", "so_that": "s"},
                          "complexity": 2, "scores": {"clarity": 4}}]
    (store.project_dir(project) / "project.json").write_text(__import__("json").dumps(p))
    p = store.load(project)
    assert [x["id"] for x in p["stories"]] == ["US-1"] and p["stories"][0]["ready"]
    assert "story" not in p["requirements"][0] and p["requirements"][0]["stories"] == ["US-1"]


def test_criteria_keep_their_ids_through_edits(project, model):
    discovery.draft(project, threading.Event())
    first = store.load(project)["requirements"][0]
    assert first["criteria_ids"] == [f"{first['id']}.{i}" for i in range(1, len(first["acceptance_criteria"]) + 1)]
    reqs = [dict(r) for r in store.load(project)["requirements"]]
    reqs[0]["acceptance_criteria"] = [*first["acceptance_criteria"][1:], "a new one"]  # the first dropped, one new
    requirements.set_requirements(project, reqs)
    r = store.load(project)["requirements"][0]
    n = len(first["acceptance_criteria"])
    assert r["criteria_ids"] == [*first["criteria_ids"][1:], f"{first['id']}.{n + 1}"]
