from app.project import requirement_files as rf

STORY = "---\ntitle: Cook for more people\n---\nA cook with guests wants the quantities for any number of servings.\n"
REQ = ("---\ntitle: Scale a recipe\nstatus: draft\n---\nQuantities follow the number of servings.\n\n"
       "## Examples\n- 4 servings, 200 g flour → 6 servings: 300 g flour\n- 4 servings → 0 servings: refused\n")
OTHER = REQ.replace("4 servings", "8 servings")  # the same requirement with examples of its own
S, R = "docs/requirements/cook-for-more-people/story.md", "docs/requirements/cook-for-more-people/scale-a-recipe.md"


def one(rel: str, text: str, **kw) -> str:
    found = rf.problems(rel, text, **kw)
    assert len(found) == 1, found
    return found[0]


def test_a_requirement_and_a_story_as_the_format_states_them_are_kept():
    assert rf.problems(R, REQ) == [] and rf.problems(S, STORY) == []
    assert rf.problems(R, REQ.replace("draft", "agreed")) == []  # the user's status, read back
    assert rf.slug("Scale a recipe") == "scale-a-recipe" and rf.slug("Don't lose  a recipe!") == "don-t-lose-a-recipe"


def test_a_malformed_requirement_is_refused_with_what_to_fix():
    assert "at least one example" in one(R, REQ.split("## Examples")[0])
    assert "at least one example" in one(R, REQ.split("- 4 servings, 200")[0])
    both = one(R, REQ.replace("Scale a recipe", "Scale recipes"))
    assert "Scale recipes" in both and "`scale-a-recipe`" in both and "`scale-recipes`" in both
    assert "`owner`" in one(R, REQ.replace("status: draft", "status: draft\nowner: me"))
    assert "status: draft" in one(R, REQ.replace("status: draft\n", ""))
    assert "status: open" in one(R, REQ.replace("status: draft", "status: open"))
    assert "must start with its header" in one(R, "Quantities follow the servings.\n")


def test_a_requirement_is_one_sentence_and_its_examples_nothing_more():
    assert "one sentence" in one(R, REQ.replace("servings.\n", "servings. Units stay as they are.\n"))
    assert "is one line" in one(R, REQ.replace("300 g flour\n", "300 g flour\n  and 3 eggs\n"))
    assert '"## Notes"' in one(R, REQ + "\n## Notes\nOnly metric units.\n")
    six = REQ + "".join(f"- {n} servings → {n} portions\n" for n in range(4))
    assert "Split the requirement" in one(R, six)
    assert "arrow" in one(R, REQ.replace("→ 0 servings: refused", "to 0 servings is refused"))
    assert rf.problems(R, REQ.replace("servings.\n", "servings, e.g. for 6 guests.\n")) == []  # no second sentence


def test_only_the_user_agrees_a_requirement():
    assert "only the user agrees" in one(R, REQ.replace("draft", "agreed"), by_agent=True)
    assert "only the user agrees" in one(R, REQ.replace("draft", "done"), by_agent=True)
    assert rf.problems(R, REQ, by_agent=True) == []


def test_a_malformed_story_is_refused_with_what_to_fix():
    assert "`status`" in one(S, STORY.replace("---\nA cook", "status: draft\n---\nA cook"))
    assert "one sentence" in one(S, STORY + "They also want a shopping list.\n")
    both = one(S, STORY.replace("Cook for more people", "Cooking"))
    assert "Cooking" in both and "`cook-for-more-people`" in both
    assert "no sections and no examples" in one(S, STORY + "\n## Examples\n- 4 → 6\n")
    assert "no sentence" in one(S, "---\ntitle: Cook for more people\n---\n")


def test_an_agent_s_save_is_refused_until_the_story_has_its_file(tmp_path):
    first = rf.refusal(tmp_path, R, REQ)
    assert first.startswith("not saved") and "story.md first" in first and "save it again" in first
    (tmp_path / S).parent.mkdir(parents=True)
    (tmp_path / S).write_text(STORY)
    assert rf.refusal(tmp_path, R, REQ) == "" and rf.refusal(tmp_path, S, STORY) == ""
    assert "at least one example" in rf.refusal(tmp_path, R, REQ.split("## Examples")[0])


def test_the_files_of_a_workspace_are_read_listed_and_checked(tmp_path):
    assert rf.read(tmp_path) == [] and rf.listing(tmp_path) == "(none yet)" and rf.tree_problems(tmp_path) == []
    for rel, text in ((S, STORY), (R, REQ), ("docs/requirements/shop/buy.md", OTHER.replace("draft", "agreed")),
                      ("docs/requirements/harness.md", "# Notes beside the stories\n")):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    cook, shop = rf.read(tmp_path)
    assert cook["title"] == "Cook for more people" and cook["has_story"] and not shop["has_story"]
    (scale,) = cook["requirements"]
    assert (scale["name"], scale["title"], scale["status"]) == ("cook-for-more-people/scale-a-recipe",
                                                                "Scale a recipe", "draft")
    assert rf.status(cook) == "draft" and rf.status(shop) == "agreed" and rf.status({"requirements": []}) == "draft"
    assert rf.status({"requirements": [{"status": "done"}, {"status": "done"}]}) == "done"
    text = rf.listing(tmp_path)
    assert "docs/requirements/cook-for-more-people/  Cook for more people  [draft]" in text
    assert "  cook-for-more-people/scale-a-recipe.md  Scale a recipe  [draft]" in text and "(no story.md yet)" in text
    found = rf.tree_problems(tmp_path)
    assert found[0] == "docs/requirements/shop: the folder has no story.md"
    assert len(found) == 2 and found[1].startswith("docs/requirements/shop/buy.md: the title \"Scale a recipe\"")


def tree(tmp_path, status="draft"):
    folder = tmp_path / "docs/requirements/cook-for-more-people"
    folder.mkdir(parents=True)
    (folder / "story.md").write_text(STORY)
    (folder / "scale-a-recipe.md").write_text(REQ.replace("draft", status))
    return folder


def test_what_the_files_say_is_read_by_story_and_requirement(tmp_path):
    tree(tmp_path)
    (story,) = rf.read(tmp_path)
    assert (story["name"], story["title"], story["has_story"]) == ("cook-for-more-people", "Cook for more people", True)
    assert story["sentence"].startswith("A cook with guests")
    (req,) = story["requirements"]
    assert req == {"name": "cook-for-more-people/scale-a-recipe", "title": "Scale a recipe", "status": "draft",
                   "sentence": "Quantities follow the number of servings.", "sound": True,
                   "examples": ["4 servings, 200 g flour → 6 servings: 300 g flour",
                                "4 servings → 0 servings: refused"]}
    assert rf.status(story) == "draft"


def test_the_user_agrees_a_requirement_or_every_draft_of_a_story(tmp_path):
    folder = tree(tmp_path)
    (folder / "round-a-quantity.md").write_text(REQ.replace("Scale a recipe", "Round a quantity"))
    assert rf.agree(tmp_path, "cook-for-more-people/scale-a-recipe") == ["cook-for-more-people/scale-a-recipe"]
    assert "status: agreed" in (folder / "scale-a-recipe.md").read_text()
    assert rf.problems(R, (folder / "scale-a-recipe.md").read_text()) == []
    assert rf.status(rf.read(tmp_path)[0]) == "draft"  # one draft is left
    assert rf.agree(tmp_path, "cook-for-more-people") == ["cook-for-more-people/round-a-quantity"]
    assert rf.status(rf.read(tmp_path)[0]) == "agreed" and rf.agree(tmp_path, "cook-for-more-people") == []
    assert rf.with_status(REQ, "done").count("status: done") == 1 and "## Examples" in rf.with_status(REQ, "done")


def test_what_cannot_be_agreed_is_refused_with_the_reason_and_nothing_changes(tmp_path):
    import pytest
    folder = tree(tmp_path)
    (folder / "no-examples.md").write_text(REQ.replace("Scale a recipe", "No examples").split("## Examples")[0])
    with pytest.raises(ValueError, match=r"no-examples: .*at least one example"):
        rf.agree(tmp_path, "cook-for-more-people")
    assert "status: draft" in (folder / "scale-a-recipe.md").read_text()
    with pytest.raises(ValueError, match="there is no requirement or story 'cook-for-more-people/nope'"):
        rf.agree(tmp_path, "cook-for-more-people/nope")
    (folder / "story.md").unlink()
    with pytest.raises(ValueError, match=r"has no story\.md"):
        rf.agree(tmp_path, "cook-for-more-people/scale-a-recipe")


def test_no_example_stands_in_two_requirements_and_only_a_draft_is_deleted(tmp_path):
    """RecipeManager2: a renamed requirement was left under both names, each with the same four examples."""
    folder = tree(tmp_path)
    rel = "docs/requirements/cook-for-more-people/resize-a-recipe.md"
    again = REQ.replace("Scale a recipe", "Resize a recipe")
    refused = rf.refusal(tmp_path, rel, again)
    assert "stands in docs/requirements/cook-for-more-people/scale-a-recipe.md too" in refused
    assert "delete_file" in refused and refused.count("stands in docs/") == 1
    assert rf.twice(tmp_path, "docs/requirements/cook-for-more-people/scale-a-recipe.md", REQ) == []  # itself
    assert rf.refusal(tmp_path, rel, again.replace("4 servings", "8 servings")) == ""
    assert rf.tree_problems(tmp_path) == []
    (folder / "resize-a-recipe.md").write_text(again.replace("4 servings, 200", "4  Servings, 200"))  # the same example
    assert len(rf.tree_problems(tmp_path)) == 2 and "stands in" in rf.tree_problems(tmp_path)[0]
    assert rf.kept(tmp_path, rel) == ""
    assert "still has requirements" in rf.kept(tmp_path, "docs/requirements/cook-for-more-people/story.md")
    (folder / "resize-a-recipe.md").write_text(again.replace("draft", "done"))
    assert "is done, and only the user" in rf.kept(tmp_path, rel)
    (folder / "resize-a-recipe.md").unlink()
    (folder / "scale-a-recipe.md").unlink()
    assert rf.kept(tmp_path, "docs/requirements/cook-for-more-people/story.md") == ""

