from app.agents import base
from app.agents.designer import Designer


def test_the_task_holds_the_system_the_story_and_its_requirements(recipes):
    text = Designer(recipes, "recipe-api", "cook").task()
    assert "THE SYSTEM (recipe-api)" in text and "## Stack\nPython" in text
    assert "--- docs/requirements/cook/story.md" in text and "- 4 → 6: 300 g" in text and "recipes/" in text


def test_an_entry_point_is_linked_to_agreed_requirements_only(recipes):
    d = Designer(recipes, "recipe-api", "cook")
    assert d.link_entry_point("recipes/scale.py:scale", "cook/scale-a-recipe") == \
        "linked recipes/scale.py:scale to cook/scale-a-recipe"
    missing = d.link_entry_point("recipes/scale.py:scale", "cook/no-such")
    assert missing.startswith("error: there is no requirement cook/no-such") and "<story>/<name>" in missing
    draft = d.link_entry_point("recipes/scale.py:round", "cook/round-quantities")
    assert draft.startswith("error: cook/round-quantities is still a draft") and "agreed requirements only" in draft
    assert d.link_entry_point("", "cook/scale-a-recipe").startswith("error: give the entry point")
    assert d.links == {"recipes/scale.py:scale": ["cook/scale-a-recipe"]}


def test_it_writes_stubs_and_nothing_else(recipes, monkeypatch):
    def agent(pid, role, system, task, tb, **kw):
        assert role == "designer:recipe-api" and "SKILL: design-stubs" in system
        assert tb.execute("write_file", {"path": "recipes/units.py", "content": "x = 1\n"})[0].startswith("wrote")
        assert "Verifier" in tb.execute("write_file", {"path": "tests/test_units.py", "content": "x\n"})[0]
        assert "error" in tb.execute("write_file", {"path": "docs/requirements/cook/new.md", "content": "x\n"})[0]
        tb.execute("link_entry_point", {"entry": "recipes/scale.py:scale", "requirements": "cook/scale-a-recipe"})
        return {"ok": True, "result": "added units"}

    monkeypatch.setattr(base, "run_agent", agent)
    assert Designer(recipes, "recipe-api", "cook").design() == {
        "links": {"recipes/scale.py:scale": ["cook/scale-a-recipe"]}, "summary": "added units"}


def test_a_disputed_signature_is_answered_in_a_run_of_its_own(recipes, monkeypatch):
    seen = []
    monkeypatch.setattr(base, "run_agent", lambda pid, role, system, task, tb, **kw: seen.append(task) or {
        "ok": True, "result": "kept: servings is all it needs"})
    d = Designer(recipes, "recipe-api", "cook")
    assert d.review_dispute("recipes/scale.py:scale", "it needs the unit") == "kept: servings is all it needs"
    assert "disputes its signature" in seen[0] and "it needs the unit" in seen[0]
