from app.project import sprint_plan

REQS = ["REQ-1", "REQ-2", "REQ-3", "REQ-4"]


def plan(**kw):
    return {"stack": "py", "contract": "c", "tasks": kw.get("tasks", []), "sprints": kw.get("sprints")}


def test_normalize_puts_architecture_first_and_renumbers():
    p = plan(sprints=[{"id": "A", "goal": "Parsing", "requirements": ["REQ-2"]},
                      {"id": "S0", "goal": "Architecture: skeleton", "requirements": ["REQ-1"]},
                      {"id": "B", "goal": "Output", "requirements": ["REQ-1", "REQ-3", "REQ-4"]}],
             tasks=[{"title": "x", "sprint": "B", "requirements": ["REQ-3"]},
                    {"title": "skel", "sprint": "S0", "requirements": []},
                    {"title": "parse", "sprint": "A", "requirements": ["REQ-2"]}])
    sprint_plan.normalize(p, REQS)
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
    sprint_plan.normalize(p, REQS)
    goals = [(s["goal"], s["requirements"]) for s in p["sprints"]]
    assert goals[1] == ("a", ["REQ-1"])
    assert goals[-1] == ("Remaining requirements", ["REQ-2", "REQ-3", "REQ-4"])
    assert len(goals) == 3  # the sprint left without requirements is dropped


def test_normalize_gives_every_sprint_a_task_and_infers_unknown_task_sprints():
    p = plan(sprints=[{"id": "S1", "goal": "a", "requirements": ["REQ-1"]},
                      {"id": "S2", "goal": "b", "requirements": REQS[1:]}],
             tasks=[{"title": "late", "sprint": "S9", "requirements": ["REQ-1", "REQ-3"]}])
    sprint_plan.normalize(p, REQS)
    by_sprint = {s["id"]: [t["title"] for t in p["tasks"] if t["sprint"] == s["id"]] for s in p["sprints"]}
    assert by_sprint == {"S0": ["Build the architecture skeleton"], "S1": ["Implement: a"], "S2": ["late"]}


def test_assign_new_requirements_get_a_final_sprint():
    p = plan(sprints=[{"id": "S1", "goal": "a", "requirements": REQS}])
    sprint_plan.normalize(p, REQS)
    assert sprint_plan.assign_new(p, [*REQS, "REQ-5"]) == ["REQ-5"]
    assert p["sprints"][-1]["requirements"] == ["REQ-5"] and p["tasks"][-1]["sprint"] == p["sprints"][-1]["id"]
    assert sprint_plan.assign_new(p, [*REQS, "REQ-5"]) == []


def test_scope_covers_this_and_earlier_sprints():
    p = plan(sprints=[{"id": "S1", "goal": "a", "requirements": ["REQ-1"]},
                      {"id": "S2", "goal": "b", "requirements": ["REQ-2", "REQ-3", "REQ-4"]}])
    sprint_plan.normalize(p, REQS)
    assert sprint_plan.scope(p, p["sprints"][0]) == set()
    assert sprint_plan.scope(p, p["sprints"][1]) == {"REQ-1"}
    assert sprint_plan.scope(p, p["sprints"][2]) == set(REQS)


def test_task_instructions_differ_for_architecture_and_features():
    p = plan(sprints=[{"id": "S1", "goal": "Parsing", "requirements": REQS}])
    sprint_plan.normalize(p, REQS)
    arch = sprint_plan.task_instruction(p, p["sprints"][0], "TICKET TKT-1 (task): skeleton")
    feat = sprint_plan.task_instruction(p, p["sprints"][1], "TICKET TKT-2 (story): parse")
    assert "ARCHITECTURE SPRINT" in arch and "not implemented yet" in arch and "S1: Parsing" in arch
    assert "TICKET TKT-1" in arch
    assert feat.startswith("SPRINT S1 of 1: Parsing") and "earlier sprints" in feat and "TICKET TKT-2" in feat


def test_architecture_sprint_on_an_existing_codebase_extends_it():
    p = plan(sprints=[{"id": "S1", "goal": "Parsing", "requirements": REQS}])
    sprint_plan.normalize(p, REQS)
    arch = sprint_plan.task_instruction(p, p["sprints"][0], "TICKET TKT-1 (task): skeleton", existing=True)
    assert "EXISTING CODEBASE" in arch and "Never rewrite" in arch and "TICKET TKT-1" in arch
    assert "skeleton of the WHOLE system" not in arch and "S1: Parsing" in arch
    feat = sprint_plan.task_instruction(p, p["sprints"][1], "TICKET TKT-2 (story): parse", existing=True)
    assert feat == sprint_plan.task_instruction(p, p["sprints"][1], "TICKET TKT-2 (story): parse")
