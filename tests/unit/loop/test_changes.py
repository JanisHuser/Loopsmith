import threading

import pytest

from app.loop import changes, discovery, pipeline
from app.core import llm, store
from app.loop import acceptance
from app.loop import runner
from app.project import feature_plan


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("calc", "a calculator")
    p["requirements"] = [{"id": "REQ-1", "title": "Add", "acceptance_criteria": ["2+3 prints 5"],
                          "verification": "automated", "priority": "must", "check": {"command": "bash t1.sh"}}]
    p["stories"] = [{"id": "US-1", "title": "Calculate", "story": {"as_a": "u", "i_want": "add", "so_that": "s"},
                     "requirements": ["REQ-1"], "complexity": 2, "scores": {"clarity": 4}}]
    store.save(p)
    return p["id"]


def test_queue_request_edit_cancel(project):
    a = changes.request(project, "  also subtract  ")
    e1 = changes.queue_edit(project, "stories", [{"id": "US-1", "title": "old"}])
    e2 = changes.queue_edit(project, "stories", [{"id": "US-1", "title": "new"}])
    assert (a["id"], a["text"], e2["id"]) == ("CR-1", "also subtract", "CR-3")
    assert [c["status"] for c in changes.all_(project)] == ["pending", "replaced", "pending"]  # newest edit wins
    assert [c["id"] for c in changes.pending(project)] == ["CR-1", e2["id"]] and e1["id"] == "CR-2"
    changes.cancel(project, "CR-1")
    with pytest.raises(RuntimeError, match="already cancelled"):
        changes.cancel(project, "CR-1")
    with pytest.raises(ValueError):
        changes.request(project, "  ")
    with pytest.raises(ValueError):
        changes.queue_edit(project, "plan", [])


def test_apply_runs_edits_and_requests_and_logs(project, monkeypatch):
    seen = []
    monkeypatch.setattr(discovery, "apply_changes", lambda pid, texts: seen.append(texts) or "added subtraction")
    changes.queue_edit(project, "stories", [{"id": "US-1", "title": "Calculate better", "requirements": ["REQ-1"]}])
    changes.request(project, "also subtract")
    assert changes.apply(project, "before feature F1") == ["CR-1", "CR-2"]
    p = store.load(project)
    assert p["stories"][0]["title"] == "Calculate better" and seen == [["also subtract"]]
    assert [c["status"] for c in changes.all_(project)] == ["applied", "applied"]
    assert changes.all_(project)[1]["note"] == "before feature F1: added subtraction"
    assert p["decisions"][-1]["text"] == "Applied change(s) CR-1, CR-2 before feature F1"
    assert changes.apply(project, "again") == []


def test_a_failing_change_is_marked_and_does_not_stop_the_run(project, monkeypatch):
    def boom(pid, texts):
        raise llm.LLMError("model down")
    monkeypatch.setattr(discovery, "apply_changes", boom)
    changes.request(project, "x")
    assert changes.apply(project, "now") == []
    assert changes.all_(project)[0]["status"] == "failed" and "model down" in changes.all_(project)[0]["note"]


def test_realist_change_pass_keeps_ids_and_unchanged_tests(project, monkeypatch):
    def ask_json(system, user, validate, **kw):
        assert "CHANGE REQUESTS FROM THE USER:\n- also subtract" in user
        data = {"requirements": [
            {"id": "REQ-1", "title": "Add", "acceptance_criteria": ["2+3 prints 5"], "verification": "automated",
             "priority": "must"},
            {"id": "REQ-1", "title": "Subtract", "acceptance_criteria": ["5-3 prints 2"]}],  # duplicate id: renumbered
            "stories": [{"id": "US-1", "title": "Calculate", "requirements": ["REQ-1"]},
                        {"title": "Subtract", "requirements": ["REQ-2"]}], "summary": "added subtraction"}
        validate(data)
        return data
    monkeypatch.setattr(llm, "ask_json", ask_json)
    assert discovery.apply_changes(project, ["also subtract"]) == "added subtraction"
    p = store.load(project)
    assert [r["id"] for r in p["requirements"]] == ["REQ-1", "REQ-2"]
    assert p["requirements"][0]["check"] == {"command": "bash t1.sh"}  # unchanged requirement keeps its test
    assert p["requirements"][1]["check"] is None
    assert [s["id"] for s in p["stories"]] == ["US-1", "US-2"] and p["stories"][1]["requirements"] == ["REQ-2"]


def test_between_iterations_puts_new_stories_into_a_feature_and_writes_tests(project, monkeypatch):
    p = store.load(project)
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [], "features": [{"id": "F1", "stories": ["US-1"]}]}
    feature_plan.normalize(p["plan"], ["REQ-1"], p["stories"])
    store.save(p)

    def apply_changes(pid, texts):
        q = store.load(pid)
        q["requirements"].append({"id": "REQ-2", "title": "Sub", "acceptance_criteria": ["5-3 prints 2"]})
        q["stories"].append({"id": "US-2", "title": "Subtract", "requirements": ["REQ-2"]})
        store.save(q)
        return "ok"

    checks = []
    monkeypatch.setattr(discovery, "apply_changes", apply_changes)
    monkeypatch.setattr(acceptance, "ensure_checks", lambda pid, ev, only=None: checks.append(only))
    assert pipeline.between_iterations(project, threading.Event(), "now") is False  # nothing queued
    changes.request(project, "also subtract")
    assert pipeline.between_iterations(project, threading.Event(), "now", only={"REQ-1"}) is True
    last = store.load(project)["plan"]["features"][-1]
    assert (last["stories"], last["requirements"]) == (["US-2"], ["REQ-2"]) and checks == [{"REQ-1"}]


def test_edits_while_running_are_queued(project, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    client = TestClient(main.app)
    r = client.put(f"/api/projects/{project}/stories", json={"stories": [{"id": "US-1", "title": "Queued title"}]})
    body = r.json()
    assert r.status_code == 200 and body["queued"] == "stories" and body["stories"][0]["title"] == "Queued title"
    assert store.load(project)["stories"][0]["title"] == "Calculate"  # not applied yet
    assert body["changes"][-1]["kind"] == "edit" and body["changes"][-1]["status"] == "pending"
    r = client.post(f"/api/projects/{project}/changes", json={"text": "dark mode"})
    assert r.json()["changes"][-1]["text"] == "dark mode"


STORY = "---\ntitle: Subtract in the shell\n---\nA shell user wants to subtract integers without another program.\n"
SUB = ("---\ntitle: Subtract two numbers\nstatus: {status}\n---\nThe calculator prints the difference of two "
       "integers.\n\n## Examples\n- `sub 5 3` → prints 2\n")
SYSTEM = ("---\ntitle: Calculator\nstatus: draft\n---\nSubtracts integers given on the command line.\n\n"
          "## Stack\nPython\n")


def files(pid, status):
    folder = store.main_workspace(pid) / "docs/requirements/subtract-in-the-shell"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "story.md").write_text(STORY)
    (folder / "subtract-two-numbers.md").write_text(SUB.format(status=status))


def test_a_story_agreed_while_the_loop_runs_is_a_feature_at_the_next_boundary(project, monkeypatch):
    p = store.load(project)
    p["plan"] = {"stack": "py", "contract": "c", "tasks": [], "features": [{"id": "F1", "stories": ["US-1"]}]}
    feature_plan.normalize(p["plan"], ["REQ-1"], p["stories"])
    store.save(p)
    checks = []
    monkeypatch.setattr(acceptance, "ensure_checks", lambda pid, ev, only=None: checks.append(only))
    files(project, "draft")
    assert pipeline.between_iterations(project, threading.Event(), "now") is False and not checks  # a draft: nothing
    files(project, "agreed")
    # the caller's scope was read before the files: what is new gets its check whatever that scope was
    assert pipeline.between_iterations(project, threading.Event(), "now", only={"REQ-1"}) is True and checks == [None]
    p = store.load(project)
    assert [(r["id"], r.get("file")) for r in p["requirements"]] == [
        ("REQ-1", None), ("REQ-2", "subtract-in-the-shell/subtract-two-numbers")]
    last = p["plan"]["features"][-1]
    assert (last["id"], last["folder"], last["requirements"], last["stories"]) == \
        ("F2", "subtract-in-the-shell", ["REQ-2"], ["US-2"])
    evs, _ = store.read_events(project, 0)
    assert any(e["text"].startswith("Requirement files: 1 new: subtract-in-the-shell/subtract-two-numbers")
               for e in evs)
    assert pipeline.between_iterations(project, threading.Event(), "now") is False  # read once


def test_a_build_does_not_start_from_drafts(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("calc", "a calculator")["id"]
    started = []
    monkeypatch.setattr(runner, "launch", lambda *a, **k: started.append(a[0]))
    with pytest.raises(RuntimeError, match="^no requirements yet$"):
        pipeline.start_build(pid)
    files(pid, "draft")
    with pytest.raises(RuntimeError, match="no story is agreed yet.*subtract-in-the-shell: 1 draft"):
        pipeline.start_build(pid)
    files(pid, "agreed")
    (store.main_workspace(pid) / "docs/architecture").mkdir()
    (store.main_workspace(pid) / "docs/architecture/calculator.md").write_text(SYSTEM)
    with pytest.raises(RuntimeError, match="no system is agreed yet.*calculator"):
        pipeline.start_build(pid)
    assert not started and store.load(pid)["requirements"][0]["file"] == "subtract-in-the-shell/subtract-two-numbers"
    (store.main_workspace(pid) / "docs/architecture/calculator.md").write_text(SYSTEM.replace("draft", "agreed"))
    pipeline.start_build(pid)
    assert started == [pid]
