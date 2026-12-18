from app.domain import criteria


def req(rid, *texts, **kw):
    return {"id": rid, "acceptance_criteria": list(texts), **kw}


def test_new_criteria_are_numbered_from_one():
    r = criteria.stamp(req("REQ-1", "adds", "subtracts"))
    assert r["criteria_ids"] == ["REQ-1.1", "REQ-1.2"] and r["criteria_next"] == 2
    assert criteria.ids(r) == ["REQ-1.1", "REQ-1.2"]


def test_an_unchanged_text_keeps_its_id_and_a_number_is_never_given_twice():
    before = criteria.stamp(req("REQ-1", "adds", "subtracts", "divides"))
    after = criteria.stamp(req("REQ-1", "divides", "multiplies"), before)  # reordered, one dropped, one new
    assert after["criteria_ids"] == ["REQ-1.3", "REQ-1.4"]
    again = criteria.stamp(req("REQ-1", "adds"), after)  # "adds" came back: it is a new criterion now
    assert again["criteria_ids"] == ["REQ-1.5"] and again["criteria_next"] == 5


def test_a_changed_text_is_a_new_criterion():
    before = criteria.stamp(req("REQ-2", "imports a recipe from a URL"))
    after = criteria.stamp(req("REQ-2", "imports a recipe from a URL or a PDF"), before)
    assert after["criteria_ids"] == ["REQ-2.2"]


def test_the_same_text_twice_gets_two_ids():
    r = criteria.stamp(req("REQ-1", "x", "x"))
    assert r["criteria_ids"] == ["REQ-1.1", "REQ-1.2"]
    assert criteria.stamp(req("REQ-1", "x", "x"), r)["criteria_ids"] == ["REQ-1.1", "REQ-1.2"]


def test_older_requirements_are_numbered_by_position_and_ids_follow_a_renumbered_requirement():
    old = req("REQ-3", "a", "b")  # from before the ids
    assert criteria.ids(old) == ["REQ-3.1", "REQ-3.2"]
    assert criteria.ids({**criteria.stamp(req("REQ-3", "a")), "id": "REQ-7"}) == ["REQ-7.1"]
    assert criteria.ids({**criteria.stamp(req("REQ-3", "a")), "acceptance_criteria": ["a", "b"]}) == \
        ["REQ-3.1", "REQ-3.2"]  # stored ids that no longer fit: by position


def test_every_criterion_of_a_project_by_id():
    p = {"requirements": [criteria.stamp(req("REQ-1", "adds")), req("REQ-2", "shows", "saves")]}
    assert criteria.of(p) == {"REQ-1.1": "adds", "REQ-2.1": "shows", "REQ-2.2": "saves"}
    assert criteria.requirement("REQ-12.3") == "REQ-12"


def test_a_brief_shows_criteria_by_id_and_marks_a_later_features_and_edits_drop_the_ids():
    from app.agents.briefs import LATER, req_brief
    from app.project.requirements import normalize_criteria
    r = {**criteria.stamp(req("REQ-1", "adds", "imports from the web")), "title": "t", "later_criteria": ["REQ-1.2"]}
    text = req_brief(r)
    assert "- REQ-1.1: adds\n" in text and f"- REQ-1.2: imports from the web {LATER}" in text
    assert normalize_criteria(["REQ-1.1: adds", "- REQ-1.2: imports"]) == ["adds", "imports"]
