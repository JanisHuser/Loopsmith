from app.project import stories
from app.project.concept import normalize_concept
from app.project import feature_plan


def req(rid, crit=("works",), **kw):
    return {"id": rid, "title": rid, "acceptance_criteria": list(crit), **kw}


def story(sid="US-1", reqs=("REQ-1",), **kw):
    base = {"id": sid, "title": "Add", "story": {"as_a": "user", "i_want": "to add", "so_that": "I save time"},
            "requirements": list(reqs), "complexity": 3, "scores": {"clarity": 4, "business_value": 5, "risk": 2}}
    return {**base, **kw}


def test_lines_and_ids():
    assert stories.lines("- a\n* b\n1. c\n\n") == ["a", "b", "c"]
    assert stories.lines(["x", "  "]) == ["x"] and stories.lines(None) == []
    assert stories.ids("REQ-1, REQ-2\nREQ-3") == ["REQ-1", "REQ-2", "REQ-3"] == stories.ids(["REQ-1", "REQ-2",
                                                                                           "REQ-3"])


def test_weights_parse_and_ignore_garbage():
    assert stories.weights("business_value:3, risk:-1, bad, x:y, :2") == {"business_value": 3.0, "risk": -1.0}


def test_kind():
    assert stories.kind("non-functional") == stories.kind("NFR") == "non_functional"
    assert stories.kind(None) == stories.kind("whatever") == "functional"


def test_normalize_story_cleans_every_field():
    s = stories.normalize_story({"id": "US-2", "story": {"as_a": " user "}, "requirements": "REQ-1, REQ-9",
                                 "depends_on": "US-1, US-2, US-7", "complexity": "4", "edge_cases": "- a\n- b",
                                 "scores": {"clarity": 9, "risk": "0", "junk": "x"}, "priority": "urgent"},
                                ["REQ-1"], ["US-1", "US-2"])
    assert s["story"] == {"as_a": "user", "i_want": "", "so_that": ""} and s["title"] == ""
    assert s["requirements"] == ["REQ-1"] and s["depends_on"] == ["US-1"] and s["edge_cases"] == ["a", "b"]
    assert s["complexity"] in (3, 5) and s["priority"] == "must"
    assert s["scores"] == {"clarity": 5, "risk": 1}  # "x" is not a number


def test_evaluate_links_both_ways_and_gates():
    p = {"requirements": [req("REQ-1"), req("REQ-2", crit=()), req("REQ-3", kind="nfr")],
         "stories": [story(), story("US-2", ("REQ-1", "REQ-2", "REQ-3"), scores={"clarity": 2})]}
    stories.evaluate(p, "clarity:1, business_value:2", 3)
    us1, us2 = p["stories"]
    assert (us1["ready"], us1["score"]) == (True, 14.0)
    assert us2["missing"] == ["acceptance criteria of REQ-2", "clarity 2 < 3: needs clarification"]
    r1, r2, r3 = p["requirements"]
    assert r1["stories"] == ["US-1", "US-2"] and r3["kind"] == "non_functional" and r2["stories"] == ["US-2"]
    assert "US-1 Add: As a user, I want to add, so that I save time." in r1["story_context"]
    assert stories.requirement_lines(r1).startswith("  Part of the user stories:")
    assert stories.requirement_lines({"story_context": ""}) == ""


def test_story_without_requirements_is_not_ready():
    p = {"requirements": [], "stories": [story(reqs=())]}
    stories.evaluate(p, "", 3)
    assert p["stories"][0]["missing"] == ["requirements (none linked)"]


def test_brief_renders_a_story_for_agents():
    text = stories.brief(stories.normalize_story(story(edge_cases=["negative numbers"], depends_on=["US-0"])))
    assert text.startswith("US-1 Add: As a user, I want to add, so that I save time.")
    assert "Requirements: REQ-1" in text and "Edge cases:\n    - negative numbers" in text
    assert "Depends on: US-0" in text


def test_next_id():
    assert stories.next_id([{"id": "US-1"}, {"id": "US-7"}, {"id": "x"}], "US") == "US-8"
    assert stories.next_id([], "REQ") == "REQ-1"


def test_migrate_one_layer_projects():
    p = {"requirements": [
        {"id": "REQ-1", "title": "Add", "acceptance_criteria": ["c"], "story": {"as_a": "u", "i_want": "add",
                                                                                "so_that": "s"},
         "functional": ["adds"], "non_functional": ["fast"], "edge_cases": ["neg"], "complexity": 2,
         "scores": {"clarity": 4}, "score": 8, "ready": True, "missing": []},
        {"id": "REQ-2", "title": "Sub", "acceptance_criteria": ["c"], "story": {"as_a": "u", "i_want": "sub",
                                                                                "so_that": "s"},
         "depends_on": ["REQ-1"], "complexity": 3, "scores": {"clarity": 4}},
        {"id": "REQ-3", "title": "plain", "acceptance_criteria": ["c"]}]}
    assert stories.migrate(p) and not stories.migrate(p)
    us1, us2 = p["stories"]
    assert (us1["id"], us1["requirements"], us1["edge_cases"]) == ("US-1", ["REQ-1"], ["neg"])
    assert us1["description"] == "Functional: adds\nNon-functional: fast"
    assert us2["depends_on"] == ["US-1"]  # REQ-1 -> the story that now holds it
    assert all(k not in r for r in p["requirements"] for k in stories.LEGACY_KEYS)
    assert all(r["kind"] == "functional" for r in p["requirements"])
    stories.evaluate(p, "clarity:1", 3)
    assert p["requirements"][2]["stories"] == []  # plain requirements keep no story


def test_migrate_plain_projects_get_no_stories():
    p = {"requirements": [{"id": "REQ-1", "title": "a", "acceptance_criteria": ["c"]}]}
    assert stories.migrate(p) and p["stories"] == []


def test_features_plan_stories_and_derive_requirements():
    sts = [{"id": "US-1", "requirements": ["REQ-1", "REQ-3"]}, {"id": "US-2", "requirements": ["REQ-2", "REQ-3"]},
           {"id": "US-3", "requirements": ["REQ-4"]}]
    plan = {"tasks": [], "features": [{"id": "F0", "goal": "arch"}, {"id": "A", "goal": "a", "stories": ["US-2"]},
                                     {"id": "B", "goal": "b", "stories": "US-1"}]}
    feature_plan.normalize(plan, ["REQ-1", "REQ-2", "REQ-3", "REQ-4", "REQ-5"], sts)
    got = [(s["id"], s["stories"], s["requirements"]) for s in plan["features"]]
    assert got == [("F0", [], []), ("F1", ["US-2"], ["REQ-2", "REQ-3"]), ("F2", ["US-1"], ["REQ-1"]),
                   ("F3", ["US-3"], ["REQ-4", "REQ-5"])]  # REQ-5 has no story: with the last feature
    new = feature_plan.assign_new(plan, ["REQ-1", "REQ-2", "REQ-3", "REQ-4", "REQ-5", "REQ-6"],
                             [*sts, {"id": "US-4", "requirements": ["REQ-6"]}])
    assert new == ["REQ-6"] and plan["features"][-1]["stories"] == ["US-4"]


def test_reconcile_maps_stories_into_old_plans_and_drops_the_duplicate_feature():
    sts = [{"id": f"US-{i}", "requirements": [f"REQ-{i}"]} for i in range(1, 5)]
    plan = {"tasks": [], "features": [
        {"id": "F0", "status": "done", "requirements": []},
        {"id": "F1", "status": "done", "requirements": ["REQ-1", "REQ-2"]},
        {"id": "F2", "status": "active", "requirements": ["REQ-3"]},
        {"id": "F3", "status": "todo", "requirements": ["REQ-4"]},
        {"id": "F4", "status": "todo", "stories": ["US-1", "US-2", "US-3", "US-4"], "requirements": []},
        {"id": "F5", "status": "todo", "stories": [], "requirements": []}]}
    assert feature_plan.reconcile(plan, sts, [{"feature": "F5"}])
    got = [(s["id"], s["stories"]) for s in plan["features"]]
    # F4 duplicated every story: dropped. F5 is empty but has tickets: kept.
    assert got == [("F0", []), ("F1", ["US-1", "US-2"]), ("F2", ["US-3"]), ("F3", ["US-4"]), ("F5", [])]
    assert not feature_plan.reconcile(plan, sts, [{"feature": "F5"}])  # stable


def test_a_new_story_over_planned_requirements_joins_their_feature():
    plan = {"tasks": [], "features": [{"id": "F1", "status": "todo", "stories": ["US-1"], "requirements": ["REQ-1"]}]}
    sts = [{"id": "US-1", "requirements": ["REQ-1"]}, {"id": "US-2", "requirements": ["REQ-1"]}]
    assert feature_plan.assign_new(plan, ["REQ-1"], sts) == [] and len(plan["features"]) == 1
    assert plan["features"][0]["stories"] == ["US-1", "US-2"]


def test_lines_drop_what_models_write_for_nothing():
    """A model's "None" for an empty list showed up as an open question named "None"."""
    for nothing in (["None"], "None", ["N/A"], "-", ["No open questions."], ["none so far"], [None], None,
                    "No concerns at this time"):
        assert stories.lines(nothing) == [], nothing
    assert stories.lines(["None of the users are admins?", "Nothing else?"]) == [
        "None of the users are admins?", "Nothing else?"]
    assert normalize_concept({"open_questions": ["None"]})["open_questions"] == []
