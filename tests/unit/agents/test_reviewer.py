from app.agents.reviewer import BodyReviewer


def test_the_reviewer_of_bodies_gets_the_requirement_and_its_stubs(recipes):
    r = BodyReviewer(recipes, "cook/scale-a-recipe", ["recipes/scale.py:scale", "recipes/units.py:to_grams"])
    text = r.task()
    assert r.role == "reviewer:cook/scale-a-recipe" and "SKILL: review-bodies" in r.system()
    assert "REQUIREMENT (cook/scale-a-recipe)" in text and "- 4 → 6: 300 g" in text
    assert "STUBS THAT SERVE IT:\n- recipes/scale.py:scale\n- recipes/units.py:to_grams" in text
    tb = r.toolbox
    assert tb.mode == "reviewer" and not {"write_file", "edit_file"} & set(tb.names)
