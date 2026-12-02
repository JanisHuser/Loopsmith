from app import stories


def story(**kw):
    base = {"id": "REQ-1", "title": "Add", "acceptance_criteria": ["2+3 prints 5"],
            "story": {"as_a": "user", "i_want": "to add", "so_that": "I save time"},
            "complexity": 3, "scores": {"clarity": 4, "business_value": 5, "risk": 2}}
    return {**base, **kw}


def test_lines_splits_bullets():
    assert stories.lines("- a\n* b\n1. c\n\n") == ["a", "b", "c"]
    assert stories.lines(["x", "  "]) == ["x"] and stories.lines(None) == []


def test_weights_parse_and_ignore_garbage():
    assert stories.weights("business_value:3, risk:-1, bad, x:y, :2") == {"business_value": 3.0, "risk": -1.0}


def test_normalize_cleans_every_field():
    r = stories.normalize({"id": "REQ-2", "story": {"as_a": " user "}, "functional": "- one\n- two",
                           "depends_on": "REQ-1, REQ-2, REQ-9", "complexity": "4",
                           "scores": {"clarity": 9, "risk": "0", "junk": "x"}}, ["REQ-1", "REQ-2"])
    assert r["story"] == {"as_a": "user", "i_want": "", "so_that": ""}
    assert r["functional"] == ["one", "two"] and r["edge_cases"] == [] and r["dod"] == []
    assert r["depends_on"] == ["REQ-1"]  # no self, no unknown ids
    assert r["complexity"] in (3, 5) and r["scores"] == {"clarity": 5, "risk": 1}
    assert stories.normalize({"complexity": "lots"})["complexity"] is None


def test_score_is_weighted_sum_of_known_scores():
    assert stories.score(story(), {"business_value": 3, "risk": -1, "user_impact": 2}) == 13.0
    assert stories.score({"scores": {}}, {"clarity": 1}) is None


def test_missing_lists_what_blocks_readiness():
    assert stories.missing(story(), 3) == []
    r = story(story={"as_a": "user"}, acceptance_criteria=[], complexity=None, scores={"clarity": 2})
    assert stories.missing(r, 3) == ["story (As a / I want / So that)", "acceptance criteria", "complexity",
                                     "clarity 2 < 3: needs clarification"]
    assert stories.missing(story(scores={}), 3) == ["clarity score"]


def test_evaluate_adds_derived_fields():
    reqs = [story(), story(id="REQ-2", scores={"clarity": 1}, depends_on=["REQ-1"])]
    stories.evaluate(reqs, "clarity:1, business_value:2", 3)
    assert (reqs[0]["ready"], reqs[0]["score"]) == (True, 14.0)
    assert reqs[1]["ready"] is False and reqs[1]["missing"] == ["clarity 1 < 3: needs clarification"]
    assert reqs[1]["depends_on"] == ["REQ-1"]


def test_brief_renders_the_story_for_agents():
    text = stories.brief(story(edge_cases=["negative numbers"], depends_on=["REQ-0"]))
    assert "As a user, I want to add, so that I save time." in text
    assert "Edge cases:\n    - negative numbers" in text and "Depends on: REQ-0" in text
    assert stories.brief({"title": "plain"}) == ""
