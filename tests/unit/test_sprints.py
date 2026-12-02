import threading

import pytest

from app import branches, config, pipeline, sprints, store

REQS = ["REQ-1", "REQ-2", "REQ-3", "REQ-4"]


def plan(**kw):
    return {"contract": "c", "tasks": kw.get("tasks", []), "sprints": kw.get("sprints")}


def test_normalize_puts_architecture_first_and_renumbers():
    p = plan(sprints=[{"id": "A", "goal": "Parsing", "requirements": ["REQ-2"]},
                      {"id": "S0", "goal": "Architecture: skeleton", "requirements": ["REQ-1"]},
                      {"id": "B", "goal": "Output", "requirements": ["REQ-1", "REQ-3", "REQ-4"]}],
             tasks=[{"title": "x", "sprint": "B", "requirements": ["REQ-3"]},
                    {"title": "skel", "sprint": "S0", "requirements": []},
                    {"title": "parse", "sprint": "A", "requirements": ["REQ-2"]}])
    sprints.normalize(p, REQS)
    assert [s["id"] for s in p["sprints"]] == ["S0", "S1", "S2"]
    assert p["sprints"][0]["requirements"] == []  # the architecture sprint serves no requirement
    assert p["sprints"][1]["requirements"] == ["REQ-2"]
    assert p["sprints"][2]["requirements"] == ["REQ-1", "REQ-3", "REQ-4"]
    assert [(t["id"], t["title"], t["sprint"]) for t in p["tasks"]] == [
        ("T1", "skel", "S0"), ("T2", "parse", "S1"), ("T3", "x", "S2")]
    assert all(s["status"] == "todo" and s["carried"] == [] for s in p["sprints"])
    assert all("_old" not in s for s in p["sprints"])


def test_normalize_drops_unknown_and_duplicate_requirements_and_collects_the_rest():
    p = plan(sprints=[{"id": "S1", "goal": "a", "requirements": ["REQ-1", "REQ-9"]},
                      {"id": "S2", "goal": "b", "requirements": ["REQ-1"]}])
    sprints.normalize(p, REQS)
    goals = [(s["goal"], s["requirements"]) for s in p["sprints"]]
    assert goals[1] == ("a", ["REQ-1"])
    assert goals[-1] == ("Remaining requirements", ["REQ-2", "REQ-3", "REQ-4"])
    assert len(goals) == 3  # the sprint left without requirements is dropped


def test_normalize_gives_every_sprint_a_task_and_infers_unknown_task_sprints():
    p = plan(sprints=[{"id": "S1", "goal": "a", "requirements": ["REQ-1"]},
                      {"id": "S2", "goal": "b", "requirements": REQS[1:]}],
             tasks=[{"title": "late", "sprint": "S9", "requirements": ["REQ-1", "REQ-3"]}])
    sprints.normalize(p, REQS)
    by_sprint = {s["id"]: [t["title"] for t in p["tasks"] if t["sprint"] == s["id"]] for s in p["sprints"]}
    assert by_sprint == {"S0": ["Build the architecture skeleton"], "S1": ["Implement: a"], "S2": ["late"]}


def test_assign_new_requirements_get_a_final_sprint():
    p = plan(sprints=[{"id": "S1", "goal": "a", "requirements": REQS}])
    sprints.normalize(p, REQS)
    assert sprints.assign_new(p, [*REQS, "REQ-5"]) == ["REQ-5"]
    assert p["sprints"][-1]["requirements"] == ["REQ-5"] and p["tasks"][-1]["sprint"] == p["sprints"][-1]["id"]
    assert sprints.assign_new(p, [*REQS, "REQ-5"]) == []


def test_scope_covers_this_and_earlier_sprints():
    p = plan(sprints=[{"id": "S1", "goal": "a", "requirements": ["REQ-1"]},
                      {"id": "S2", "goal": "b", "requirements": ["REQ-2", "REQ-3", "REQ-4"]}])
    sprints.normalize(p, REQS)
    assert sprints.scope(p, p["sprints"][0]) == set()
    assert sprints.scope(p, p["sprints"][1]) == {"REQ-1"}
    assert sprints.scope(p, p["sprints"][2]) == set(REQS)


def test_task_instructions_differ_for_architecture_and_features():
    p = plan(sprints=[{"id": "S1", "goal": "Parsing", "requirements": REQS}])
    sprints.normalize(p, REQS)
    arch = sprints.task_instruction(p, p["sprints"][0], p["tasks"][0])
    feat = sprints.task_instruction(p, p["sprints"][1], p["tasks"][1])
    assert "ARCHITECTURE SPRINT" in arch and "not implemented yet" in arch and "S1: Parsing" in arch
    assert feat.startswith("SPRINT S1 of 1: Parsing") and "earlier sprints" in feat


# --------------------------------------------------------------------------- driver (pipeline calls scripted)
@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("sprinty", "test")
    p["requirements"] = [{"id": r, "title": r, "description": "", "acceptance_criteria": [],
                          "verification": "automated", "priority": "must", "check": None} for r in REQS[:2]]
    p["plan"] = plan(sprints=[{"id": "S1", "goal": "a", "requirements": ["REQ-1", "REQ-2"]}])
    sprints.normalize(p["plan"], REQS[:2])
    store.save(p)
    return p["id"]


def scripted_verify(monkeypatch, rounds):
    """Each verify call pops the next list of failing requirement ids."""
    calls, fixes = [], []

    def verify(pid, stop_ev, scope=None):
        failing = rounds.pop(0)
        calls.append(scope)
        return [{"id": r, "passed": r not in failing} for r in sorted(scope)], {}

    monkeypatch.setattr(pipeline, "_verify", verify)
    monkeypatch.setattr(pipeline, "_fix_iteration", lambda pid, ev, n, failing, *a: fixes.append(
        (n, [r["id"] for r in failing])))
    return calls, fixes


def test_sprint_is_done_when_its_requirements_pass(project, monkeypatch):
    calls, fixes = scripted_verify(monkeypatch, [["REQ-2"], []])
    sprints._verify_fix(project, threading.Event(), "S1", "Sprint S1")
    s = store.load(project)["plan"]["sprints"][1]
    assert (s["status"], s["rounds"], s["carried"]) == ("done", 2, [])
    assert calls == [{"REQ-1", "REQ-2"}] * 2 and fixes == [(1, ["REQ-2"])]


def test_sprint_carries_over_after_its_budget(project, monkeypatch):
    monkeypatch.setenv("SPRINT_MAX_ITERATIONS", "2")
    _, fixes = scripted_verify(monkeypatch, [["REQ-2"], ["REQ-2"]])
    sprints._verify_fix(project, threading.Event(), "S1", "Sprint S1")
    s = store.load(project)["plan"]["sprints"][1]
    assert (s["status"], s["carried"]) == ("carried", ["REQ-2"]) and len(fixes) == 1


def test_run_builds_sprints_in_order_on_sprint_branches(project, monkeypatch):
    built = []

    def builder(pid, stop_ev, role, instruction, focus=None):
        sid = "S0" if "ARCHITECTURE" in instruction else "S1"
        (store.workspace(pid) / f"{sid}.txt").write_text(sid)
        built.append((role, branches.current_branch(store.workspace(pid))))
        store.git_commit(pid, role)

    monkeypatch.setattr(pipeline, "_run_builder", builder)
    monkeypatch.setattr(pipeline, "_ensure_checks", lambda *a, **k: None)
    scripted_verify(monkeypatch, [[], []])
    pipeline._to_development(project)
    sprints.run(project, threading.Event())
    p = store.load(project)
    assert built == [("builder:T1", "sprint-0"), ("builder:T2", "sprint-1")]
    assert [s["status"] for s in p["plan"]["sprints"]] == ["done", "done"]
    assert p["built"] and p["max_iterations"] == p["iteration"] + config.MAX_ITERATIONS
    ws = store.workspace(project)
    assert branches.current_branch(ws) == "development" and (ws / "S1.txt").exists()
