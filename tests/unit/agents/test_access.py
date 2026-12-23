import pytest

from app.agents import access
from app.agents.tools import ToolBox

ALLOWED = {
    "builder": ["src/app.py", "tests/test_app.py", "docs/notes/a.md"],
    "verifier": [".loopsmith/acceptance/test_scale.py"],
    "merger": ["anything.py"],
    "architect": ["docs/architecture/recipe-api.md"],
    "requirements": ["docs/requirements/cook-for-more-people/scale-a-recipe.md",
                     "docs/requirements/cook-for-more-people/story.md"],
    "designer": ["api/recipes.py", "web/src/scale.ts", "README.md"],
}
REFUSED = {
    "builder": [(".loopsmith/acceptance/test_scale.py", "dispute_check"), (".loopsmith/quality.json", "run-commands"),
                ("docs/requirements/a/b.md", "ask_clarification"), ("docs/architecture/api.md", "only with the user"),
                ("docs/requirements/a/story.md", "goes into a file of its own outside docs/requirements/")],
    "verifier": [("src/app.py", "register_check"), (".loopsmith/acceptance", "register_check")],
    "reviewer": [("src/app.py", "read-only")],
    "architect": [("api/recipes.py", "docs/architecture/<system>.md"), ("docs/architecture/a/b.md", "one per system"),
                  ("docs/requirements/a/b.md", "system files"), ("docs/architecture/notes.txt", "system files")],
    "requirements": [("docs/requirements/harness.md", "<story>/<name>.md"), ("src/app.py", "requirement and story"),
                     ("docs/requirements/a/b/c.md", "which story"), ("docs/architecture/api.md", "requirement")],
    "designer": [("tests/test_recipes.py", "Verifier"), (".loopsmith/acceptance/test_x.py", "Verifier"),
                 ("web/src/scale.test.ts", "Verifier"), ("docs/requirements/a/b.md", "say in finish"),
                 ("docs/architecture/api.md", "say in finish")],
}


def test_every_kind_of_access_writes_what_is_its_own():
    assert set(ALLOWED) | set(REFUSED) == set(access.RULES)
    for mode, paths in ALLOWED.items():
        for rel in paths:
            assert access.refusal(mode, rel) == "", (mode, rel)


def test_every_refusal_names_what_the_run_can_do_instead():
    for mode, cases in REFUSED.items():
        for rel, hint in cases:
            assert hint in access.refusal(mode, rel), (mode, rel)


def test_the_toolbox_refuses_by_the_table(tmp_path):
    tb = ToolBox(tmp_path, "architect", ["write_file"])
    system = "---\ntitle: Api\nstatus: draft\n---\nServes the recipes.\n\n## Stack\nPython, FastAPI\n"
    assert tb.execute("write_file", {"path": "docs/architecture/api.md", "content": system})[0].startswith("wrote")
    refused = tb.execute("write_file", {"path": "docs/architecture/api.md", "content": "x\n"})[0]
    assert refused.startswith("error: not saved") and "must start with its header" in refused
    assert (tmp_path / "docs/architecture/api.md").read_text() == system  # what breaks the format is not saved
    out = tb.execute("write_file", {"path": "api/main.py", "content": "x\n"})[0]
    assert out.startswith("error: not allowed: api/main.py") and not (tmp_path / "api").exists()


def test_an_unknown_kind_of_access_is_an_error(tmp_path):
    with pytest.raises(KeyError):
        access.refusal("anyone", "a.py")


def test_a_file_is_saved_only_in_the_format_of_its_kind(tmp_path):
    story = "---\ntitle: Cook\n---\nA cook wants the quantities for any number of servings.\n"
    assert access.malformed("requirements", tmp_path, "docs/requirements/cook/story.md", story) == ""
    assert "one sentence" in access.malformed("requirements", tmp_path, "docs/requirements/cook/story.md",
                                             story + "They also want a shopping list.\n")
    assert access.malformed("builder", tmp_path, "README.md", "anything") == ""
    system = "---\ntitle: Recipe API\nstatus: draft\n---\nStores recipes.\n\n## Stack\nPython, FastAPI\n"
    assert access.malformed("architect", tmp_path, "docs/architecture/recipe-api.md", system) == ""
    assert "only the user agrees a system" in access.malformed(
        "architect", tmp_path, "docs/architecture/recipe-api.md", system.replace("draft", "agreed"))
    assert "is not part of the format" in access.malformed(
        "architect", tmp_path, "docs/architecture/recipe-api.md", system + "\n## Classes\n- Recipe\n")
