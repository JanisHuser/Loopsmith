from app.project import sprint_plan

REQS = ["REQ-1", "REQ-2", "REQ-3", "REQ-4"]


def plan(**kw):
    return {"stack": "py", "contract": "c", "tasks": kw.get("tasks", []), "sprints": kw.get("sprints")}


def test_normalize_puts_architecture_first_and_renumbers():
    p = plan(sprints=[{"id": "A", "goal": "Parsing", "requirements": ["REQ-2"]},
                      {"id": "F0", "goal": "Architecture: skeleton", "requirements": ["REQ-1"]},
                      {"id": "B", "goal": "Output", "requirements": ["REQ-1", "REQ-3", "REQ-4"]}],
             tasks=[{"title": "x", "sprint": "B", "requirements": ["REQ-3"]},
                    {"title": "skel", "sprint": "F0", "requirements": []},
                    {"title": "parse", "sprint": "A", "requirements": ["REQ-2"]}])
    sprint_plan.normalize(p, REQS)
    assert [s["id"] for s in p["sprints"]] == ["F0", "F1", "F2"]
    assert p["sprints"][0]["requirements"] == []  # the architecture sprint serves no requirement
    assert p["sprints"][1]["requirements"] == ["REQ-2"]
    assert p["sprints"][2]["requirements"] == ["REQ-1", "REQ-3", "REQ-4"]
    assert [(t["id"], t["title"], t["sprint"]) for t in p["tasks"]] == [
        ("T1", "skel", "F0"), ("T2", "parse", "F1"), ("T3", "x", "F2")]
    assert all(s["status"] == "todo" and s["carried"] == [] for s in p["sprints"])
    assert all("_old" not in s for s in p["sprints"])


def test_normalize_drops_unknown_and_duplicate_requirements_and_collects_the_rest():
    p = plan(sprints=[{"id": "F1", "goal": "a", "requirements": ["REQ-1", "REQ-9"]},
                      {"id": "F2", "goal": "b", "requirements": ["REQ-1"]}])
    sprint_plan.normalize(p, REQS)
    goals = [(s["goal"], s["requirements"]) for s in p["sprints"]]
    assert goals[1] == ("a", ["REQ-1"])
    assert goals[-1] == ("Remaining requirements", ["REQ-2", "REQ-3", "REQ-4"])
    assert len(goals) == 3  # the sprint left without requirements is dropped


def test_normalize_gives_every_sprint_a_task_and_infers_unknown_task_sprints():
    p = plan(sprints=[{"id": "F1", "goal": "a", "requirements": ["REQ-1"]},
                      {"id": "F2", "goal": "b", "requirements": REQS[1:]}],
             tasks=[{"title": "late", "sprint": "F9", "requirements": ["REQ-1", "REQ-3"]}])
    sprint_plan.normalize(p, REQS)
    by_sprint = {s["id"]: [t["title"] for t in p["tasks"] if t["sprint"] == s["id"]] for s in p["sprints"]}
    assert by_sprint == {"F0": ["Build the architecture skeleton"], "F1": ["Implement: a"], "F2": ["late"]}


def test_assign_new_requirements_get_a_final_sprint():
    p = plan(sprints=[{"id": "F1", "goal": "a", "requirements": REQS}])
    sprint_plan.normalize(p, REQS)
    assert sprint_plan.assign_new(p, [*REQS, "REQ-5"]) == ["REQ-5"]
    assert p["sprints"][-1]["requirements"] == ["REQ-5"] and p["tasks"][-1]["sprint"] == p["sprints"][-1]["id"]
    assert sprint_plan.assign_new(p, [*REQS, "REQ-5"]) == []


def test_scope_covers_this_and_earlier_sprints():
    p = plan(sprints=[{"id": "F1", "goal": "a", "requirements": ["REQ-1"]},
                      {"id": "F2", "goal": "b", "requirements": ["REQ-2", "REQ-3", "REQ-4"]}])
    sprint_plan.normalize(p, REQS)
    assert sprint_plan.scope(p, p["sprints"][0]) == set()
    assert sprint_plan.scope(p, p["sprints"][1]) == {"REQ-1"}
    assert sprint_plan.scope(p, p["sprints"][2]) == set(REQS)


def test_task_instructions_differ_for_architecture_and_features():
    p = plan(sprints=[{"id": "F1", "goal": "Parsing", "requirements": REQS}])
    sprint_plan.normalize(p, REQS)
    arch = sprint_plan.task_instruction(p, p["sprints"][0], "TICKET TKT-1 (task): skeleton")
    feat = sprint_plan.task_instruction(p, p["sprints"][1], "TICKET TKT-2 (story): parse")
    assert "ARCHITECTURE (F0" in arch and "not implemented yet (F<n>)" in arch and "F1: Parsing" in arch
    assert "TICKET TKT-1" in arch and "sprint" not in arch.lower()
    assert feat.startswith("FEATURE F1 of 1: Parsing") and "earlier features" in feat and "TICKET TKT-2" in feat
    assert "QA checks the ticket" in feat and "sprint" not in feat.lower()


def test_architecture_sprint_on_an_existing_codebase_extends_it():
    p = plan(sprints=[{"id": "F1", "goal": "Parsing", "requirements": REQS}])
    sprint_plan.normalize(p, REQS)
    arch = sprint_plan.task_instruction(p, p["sprints"][0], "TICKET TKT-1 (task): skeleton", existing=True)
    assert arch.startswith("GROUNDWORK (F0") and "EXISTING CODEBASE" in arch and "TICKET TKT-1" in arch
    assert "never restructure, move or rewrite existing code" in arch and "codebase-analysis.md" in arch
    assert "skeleton of the WHOLE system" not in arch and "F1: Parsing" in arch
    feat = sprint_plan.task_instruction(p, p["sprints"][1], "TICKET TKT-2 (story): parse", existing=True)
    new = sprint_plan.task_instruction(p, p["sprints"][1], "TICKET TKT-2 (story): parse")
    assert feat == f"{new} {sprint_plan.KEEP_ARCHITECTURE}" and "architecture is fixed" not in new


def test_on_an_existing_codebase_f0_is_groundwork():
    p = plan(sprints=[{"id": "F1", "goal": "Parsing", "requirements": REQS}],
             tasks=[{"title": "parse", "feature": "F1", "requirements": REQS}])
    sprint_plan.normalize(p, REQS, existing=True)
    assert p["sprints"][0]["goal"] == sprint_plan.EXISTING_GOAL
    assert p["tasks"][0] == {**p["tasks"][0], "title": sprint_plan.EXISTING_TASK, "sprint": "F0"}
    q = plan(sprints=[{"id": "F1", "goal": "Parsing", "requirements": REQS}],
             tasks=[{"title": "parse", "feature": "F1", "requirements": REQS}])
    sprint_plan.normalize(q, REQS)
    assert q["sprints"][0]["goal"].startswith("Architecture") and q["tasks"][0]["title"] == \
        "Build the architecture skeleton"


def test_features_are_ordered_after_the_features_they_need():
    p = plan(sprints=[{"id": "F0", "goal": "Architecture"},
                      {"id": "F1", "goal": "Reports", "requirements": ["REQ-3"], "after": ["F2"]},
                      {"id": "F2", "goal": "Data", "requirements": ["REQ-1"]},
                      {"id": "F3", "goal": "Export", "requirements": ["REQ-2"], "after": ["F1", "F2", "F9"]}],
             tasks=[{"title": "reports", "feature": "F1", "requirements": ["REQ-3"]}])
    p["features"] = p.pop("sprints")
    sprint_plan.normalize(p, REQS)
    assert [(s["id"], s["goal"], s["after"]) for s in p["sprints"]][:4] == [
        ("F0", "Architecture", []), ("F1", "Data", []), ("F2", "Reports", ["F1"]), ("F3", "Export", ["F2", "F1"])]
    assert "features" not in p and next(t for t in p["tasks"] if t["title"] == "reports")["sprint"] == "F2"
    assert "[after F1]" in sprint_plan.summary(p)


def test_a_cycle_between_features_keeps_the_given_order():
    p = plan(sprints=[{"id": "F1", "goal": "a", "requirements": ["REQ-1"], "after": ["F2"]},
                      {"id": "F2", "goal": "b", "requirements": ["REQ-2"], "after": ["F1"]}])
    sprint_plan.normalize(p, REQS)
    assert [s["goal"] for s in p["sprints"][1:3]] == ["a", "b"]


def test_migrate_renames_sprints_to_features():
    proj = {"plan": {"sprints": [{"id": "S0"}, {"id": "S1", "after": ["S0"]}], "tasks": [{"sprint": "S1"}]},
            "tickets": [{"id": "TKT-1", "sprint": "S1"}]}
    assert sprint_plan.migrate(proj) and not sprint_plan.migrate(proj)
    assert [s["id"] for s in proj["plan"]["sprints"]] == ["F0", "F1"] and proj["plan"]["sprints"][1]["after"] == ["F0"]
    assert proj["plan"]["tasks"][0]["sprint"] == "F1" and proj["tickets"][0]["sprint"] == "F1"
