from app.project import feature_plan

REQS = ["REQ-1", "REQ-2", "REQ-3", "REQ-4"]


def plan(**kw):
    return {"stack": "py", "contract": "c", "tasks": kw.get("tasks", []), "features": kw.get("features")}


def test_normalize_puts_architecture_first_and_renumbers():
    p = plan(features=[{"id": "A", "goal": "Parsing", "requirements": ["REQ-2"]},
                      {"id": "F0", "goal": "Architecture: skeleton", "requirements": ["REQ-1"]},
                      {"id": "B", "goal": "Output", "requirements": ["REQ-1", "REQ-3", "REQ-4"]}],
             tasks=[{"title": "x", "feature": "B", "requirements": ["REQ-3"]},
                    {"title": "skel", "feature": "F0", "requirements": []},
                    {"title": "parse", "feature": "A", "requirements": ["REQ-2"]}])
    feature_plan.normalize(p, REQS)
    assert [s["id"] for s in p["features"]] == ["F0", "F1", "F2"]
    assert p["features"][0]["requirements"] == []  # the architecture feature serves no requirement
    assert p["features"][1]["requirements"] == ["REQ-2"]
    assert p["features"][2]["requirements"] == ["REQ-1", "REQ-3", "REQ-4"]
    assert [(t["id"], t["title"], t["feature"]) for t in p["tasks"]] == [
        ("T1", "skel", "F0"), ("T2", "parse", "F1"), ("T3", "x", "F2")]
    assert all(s["status"] == "todo" and s["carried"] == [] for s in p["features"])
    assert all("_old" not in s for s in p["features"])


def test_normalize_drops_unknown_and_duplicate_requirements_and_collects_the_rest():
    p = plan(features=[{"id": "F1", "goal": "a", "requirements": ["REQ-1", "REQ-9"]},
                      {"id": "F2", "goal": "b", "requirements": ["REQ-1"]}])
    feature_plan.normalize(p, REQS)
    goals = [(s["goal"], s["requirements"]) for s in p["features"]]
    assert goals[1] == ("a", ["REQ-1"])
    assert goals[-1] == ("Remaining requirements", ["REQ-2", "REQ-3", "REQ-4"])
    assert len(goals) == 3  # the feature left without requirements is dropped


def test_normalize_gives_every_feature_a_task_and_infers_unknown_task_features():
    p = plan(features=[{"id": "F1", "goal": "a", "requirements": ["REQ-1"]},
                      {"id": "F2", "goal": "b", "requirements": REQS[1:]}],
             tasks=[{"title": "late", "feature": "F9", "requirements": ["REQ-1", "REQ-3"]}])
    feature_plan.normalize(p, REQS)
    by_feature = {s["id"]: [t["title"] for t in p["tasks"] if t["feature"] == s["id"]] for s in p["features"]}
    assert by_feature == {"F0": ["Build the architecture skeleton"], "F1": ["Implement: a"], "F2": ["late"]}


def test_assign_new_requirements_get_a_final_feature():
    p = plan(features=[{"id": "F1", "goal": "a", "requirements": REQS}])
    feature_plan.normalize(p, REQS)
    assert feature_plan.assign_new(p, [*REQS, "REQ-5"]) == ["REQ-5"]
    assert p["features"][-1]["requirements"] == ["REQ-5"] and p["tasks"][-1]["feature"] == p["features"][-1]["id"]
    assert feature_plan.assign_new(p, [*REQS, "REQ-5"]) == []


def test_scope_covers_this_and_finished_features():
    p = plan(features=[{"id": "F1", "goal": "a", "requirements": ["REQ-1"]},
                      {"id": "F2", "goal": "b", "requirements": ["REQ-2", "REQ-3", "REQ-4"]}])
    feature_plan.normalize(p, REQS)
    assert feature_plan.scope(p, p["features"][0]) == set()
    assert feature_plan.scope(p, p["features"][1]) == {"REQ-1"}
    assert feature_plan.scope(p, p["features"][2]) == {"REQ-2", "REQ-3", "REQ-4"}  # F1 runs beside it, not merged
    p["features"][1]["status"] = "done"
    assert feature_plan.scope(p, p["features"][2]) == set(REQS)
    p["features"][1]["status"] = "carried"
    assert feature_plan.scope(p, p["features"][2]) == set(REQS)


def test_ready_features_wait_for_f0_and_what_they_build_on():
    p = plan(features=[{"id": "F1", "goal": "a", "requirements": ["REQ-1"]},
                      {"id": "F2", "goal": "b", "requirements": ["REQ-2"]},
                      {"id": "F3", "goal": "c", "requirements": ["REQ-3", "REQ-4"], "after": ["F1"]}])
    feature_plan.normalize(p, REQS)
    def ids(xs): return [x["id"] for x in xs]
    assert ids(feature_plan.ready(p)) == ["F0"]  # the architecture alone first
    p["features"][0]["status"] = "done"
    assert ids(feature_plan.ready(p)) == ["F1", "F2"]  # side by side
    assert ids(feature_plan.ready(p, {"F1"})) == ["F2"]  # F1 runs already
    p["features"][1]["status"] = "done"
    assert ids(feature_plan.ready(p, {"F2"})) == ["F3"]


def test_task_instructions_differ_for_architecture_and_features():
    p = plan(features=[{"id": "F1", "goal": "Parsing", "requirements": REQS}])
    feature_plan.normalize(p, REQS)
    arch = feature_plan.task_instruction(p, p["features"][0], "TICKET TKT-1 (task): skeleton")
    feat = feature_plan.task_instruction(p, p["features"][1], "TICKET TKT-2 (story): parse")
    assert "ARCHITECTURE (F0" in arch and "not implemented yet (F<n>)" in arch and "F1: Parsing" in arch
    assert "TICKET TKT-1" in arch and "sprint" not in arch.lower()
    assert feat.startswith("FEATURE F1 of 1: Parsing") and "earlier features" in feat and "TICKET TKT-2" in feat
    assert "QA checks the ticket" in feat and "sprint" not in feat.lower()


def test_architecture_feature_on_an_existing_codebase_extends_it():
    p = plan(features=[{"id": "F1", "goal": "Parsing", "requirements": REQS}])
    feature_plan.normalize(p, REQS)
    arch = feature_plan.task_instruction(p, p["features"][0], "TICKET TKT-1 (task): skeleton", existing=True)
    assert arch.startswith("GROUNDWORK (F0") and "EXISTING CODEBASE" in arch and "TICKET TKT-1" in arch
    assert "never restructure, move or rewrite existing code" in arch and "codebase-analysis.md" in arch
    assert "skeleton of the WHOLE system" not in arch and "F1: Parsing" in arch
    feat = feature_plan.task_instruction(p, p["features"][1], "TICKET TKT-2 (story): parse", existing=True)
    new = feature_plan.task_instruction(p, p["features"][1], "TICKET TKT-2 (story): parse")
    assert feat == f"{new} {feature_plan.KEEP_ARCHITECTURE}" and "architecture is fixed" not in new


def test_on_an_existing_codebase_f0_is_groundwork():
    p = plan(features=[{"id": "F1", "goal": "Parsing", "requirements": REQS}],
             tasks=[{"title": "parse", "feature": "F1", "requirements": REQS}])
    feature_plan.normalize(p, REQS, existing=True)
    assert p["features"][0]["goal"] == feature_plan.EXISTING_GOAL
    assert p["tasks"][0] == {**p["tasks"][0], "title": feature_plan.EXISTING_TASK, "feature": "F0"}
    q = plan(features=[{"id": "F1", "goal": "Parsing", "requirements": REQS}],
             tasks=[{"title": "parse", "feature": "F1", "requirements": REQS}])
    feature_plan.normalize(q, REQS)
    assert q["features"][0]["goal"].startswith("Architecture") and q["tasks"][0]["title"] == \
        "Build the architecture skeleton"


def test_features_are_ordered_after_the_features_they_need():
    p = plan(features=[{"id": "F0", "goal": "Architecture"},
                      {"id": "F1", "goal": "Reports", "requirements": ["REQ-3"], "after": ["F2"]},
                      {"id": "F2", "goal": "Data", "requirements": ["REQ-1"]},
                      {"id": "F3", "goal": "Export", "requirements": ["REQ-2"], "after": ["F1", "F2", "F9"]}],
             tasks=[{"title": "reports", "feature": "F1", "requirements": ["REQ-3"]}])
    p["features"] = p.pop("features")
    feature_plan.normalize(p, REQS)
    assert [(s["id"], s["goal"], s["after"]) for s in p["features"]][:4] == [
        ("F0", "Architecture", []), ("F1", "Data", []), ("F2", "Reports", ["F1"]), ("F3", "Export", ["F2", "F1"])]
    assert "sprints" not in p and next(t for t in p["tasks"] if t["title"] == "reports")["feature"] == "F2"
    assert "[after F1]" in feature_plan.summary(p)


def test_a_cycle_between_features_keeps_the_given_order():
    p = plan(features=[{"id": "F1", "goal": "a", "requirements": ["REQ-1"], "after": ["F2"]},
                      {"id": "F2", "goal": "b", "requirements": ["REQ-2"], "after": ["F1"]}])
    feature_plan.normalize(p, REQS)
    assert [s["goal"] for s in p["features"][1:3]] == ["a", "b"]


def test_migrate_renames_sprints_to_features():
    proj = {"plan": {"sprints": [{"id": "S0"}, {"id": "S1", "after": ["S0"]}], "tasks": [{"sprint": "S1"}]},
            "tickets": [{"id": "TKT-1", "sprint": "S1"}]}
    assert feature_plan.migrate(proj) and not feature_plan.migrate(proj)
    feats = proj["plan"]["features"]
    assert [s["id"] for s in feats] == ["F0", "F1"] and feats[1]["after"] == ["F0"]
    assert proj["plan"]["tasks"][0]["feature"] == "F1" and proj["tickets"][0]["feature"] == "F1"
    assert "sprints" not in proj["plan"] and "sprint" not in proj["tickets"][0]


def test_migrate_moves_sprint_keys_with_f_ids_too():
    proj = {"plan": {"sprints": [{"id": "F0"}], "tasks": [{"sprint": "F0"}]},
            "tickets": [{"id": "TKT-1", "sprint": "F0"}]}
    assert feature_plan.migrate(proj) and not feature_plan.migrate(proj)
    assert proj["plan"]["features"] == [{"id": "F0"}] and proj["tickets"][0] == {"id": "TKT-1", "feature": "F0"}


def test_normalize_reads_a_planner_that_still_writes_sprints():
    plan = {"sprints": [{"id": "S1", "goal": "g", "requirements": ["REQ-1"]}],
            "tasks": [{"title": "t", "requirements": ["REQ-1"], "sprint": "S1"}]}
    feature_plan.normalize(plan, ["REQ-1"])
    assert "sprints" not in plan and [x["id"] for x in plan["features"]] == ["F0", "F1"]
    assert "sprint" not in plan["tasks"][0] and {t["feature"] for t in plan["tasks"]} == {"F0", "F1"}


def test_a_later_feature_claims_the_criteria_that_need_its_work():
    """RecipeManager: REQ-1's import from a web page needed F6's importer, and failed QA in F1 to F5."""
    p = plan(features=[{"id": "F1", "goal": "recipes", "requirements": ["REQ-1"]},
                      {"id": "F2", "goal": "import", "requirements": ["REQ-2"], "after": ["F1"],
                       "criteria": ["REQ-1.3", "REQ-2.1", "REQ-9.1", "nonsense", "REQ-1.3"]},
                      {"id": "F3", "goal": "more", "requirements": ["REQ-3", "REQ-4"], "criteria": ["REQ-1.3"]}])
    feature_plan.normalize(p, REQS)
    f1, f2, f3 = p["features"][1:]
    assert f2["criteria"] == ["REQ-1.3"] and "criteria" not in f3  # its own, unknown and taken claims are dropped
    assert feature_plan.later_criteria(p, f1) == {"REQ-1.3"}  # held from F2 on
    assert feature_plan.later_criteria(p, f2) == set() and feature_plan.later_criteria(p, None) == set()
    assert "REQ-1" in feature_plan.scope(p, f2)  # it verifies the criterion it claims
    f2["status"] = "done"
    assert feature_plan.later_criteria(p, f3) == set()


def test_own_criteria_are_those_of_its_requirements_not_claimed_later_and_its_claims():
    p = {"requirements": [{"id": "REQ-1", "acceptance_criteria": ["a", "b", "c"]},
                          {"id": "REQ-2", "acceptance_criteria": ["d"]}],
         "plan": {"features": [{"id": "F1", "requirements": ["REQ-1"], "status": "todo"},
                               {"id": "F2", "requirements": ["REQ-2"], "status": "todo",
                                "criteria": ["REQ-1.3", "REQ-1.9"]}]}}
    f1, f2 = p["plan"]["features"]
    assert feature_plan.own_criteria(p, f1) == ["REQ-1.1", "REQ-1.2"]
    assert feature_plan.own_criteria(p, f2) == ["REQ-2.1", "REQ-1.3"]  # REQ-1.9 does not exist
    f2["status"] = "done"
    assert feature_plan.own_criteria(p, f1) == ["REQ-1.1", "REQ-1.2", "REQ-1.3"]
