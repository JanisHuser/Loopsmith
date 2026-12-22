from app.agents import authors, chat
from app.chat import sessions
from app.core import store


def test_the_requirements_chat_writes_requirement_files_only(recipes):
    a = authors.RequirementsChat(recipes)
    text = a.system()
    assert "SKILL: requirement-files" in text and "SKILL: chat-rules" in text and "you are @requirements" in text
    tb = a.toolbox
    text = "---\ntitle: List ingredients\nstatus: draft\n---\nA recipe shows its ingredients.\n"
    new = {"path": "docs/requirements/cook/list-ingredients.md", "content": text}
    refused = tb.execute("write_file", new)[0]
    assert refused.startswith("error: not saved") and "at least one example" in refused
    new["content"] = text + "\n## Examples\n- a recipe with flour and eggs → both are listed\n"
    assert tb.execute("write_file", new)[0].startswith("wrote")
    agreed = {"path": new["path"], "old": "status: draft", "new": "status: agreed"}
    assert "only the user agrees" in tb.execute("edit_file", agreed)[0]
    orphan = {"path": "docs/requirements/shop/buy.md", "content": new["content"].replace("List ingredients", "Buy")}
    assert "docs/requirements/shop/story.md first" in tb.execute("write_file", orphan)[0]
    assert "docs/requirements/cook/  Cook  [draft]" in a.task() and "cook/list-ingredients.md" in a.task()
    assert "which story" in tb.execute("write_file", {"path": "docs/requirements/loose.md", "content": "x\n"})[0]
    assert tb.execute("write_file", {"path": "recipes/scale.py", "content": "x\n"})[0].startswith("error: not allowed")
    assert "run_command" not in tb.names and "ask_user" in tb.names


def test_a_renamed_requirement_is_its_new_file_and_the_old_one_gone(recipes):
    """RecipeManager2's chat was asked to rename a requirement: it wrote the new file and left the old one, with the
    same four examples, and had no tool to take a file away."""
    tb = authors.RequirementsChat(recipes).toolbox
    ws = store.workspace(recipes)
    body = "A recipe shows its ingredients.\n\n## Examples\n- a recipe with flour and eggs → both are listed\n"
    old = {"path": "docs/requirements/cook/list-ingredients.md",
           "content": f"---\ntitle: List ingredients\nstatus: draft\n---\n{body}"}
    new = {"path": "docs/requirements/cook/show-ingredients.md",
           "content": f"---\ntitle: Show ingredients\nstatus: draft\n---\n{body}"}
    assert tb.execute("write_file", old)[0].startswith("wrote")
    refused = tb.execute("write_file", new)[0]
    assert refused.startswith("error: not saved")
    assert "stands in docs/requirements/cook/list-ingredients.md too" in refused
    assert "delete_file" in refused and not (ws / new["path"]).exists()
    assert tb.execute("delete_file", {"path": old["path"]})[0] == "deleted docs/requirements/cook/list-ingredients.md"
    assert tb.execute("write_file", new)[0].startswith("wrote") and not (ws / old["path"]).exists()
    assert "does not exist" in tb.execute("delete_file", {"path": old["path"]})[0]
    (ws / new["path"]).write_text(new["content"].replace("status: draft", "status: agreed"))
    kept = tb.execute("delete_file", {"path": new["path"]})[0]  # what the user agreed, only the user takes away
    assert kept.startswith("error: not deleted") and "only the user" in kept and (ws / new["path"]).exists()
    story = tb.execute("delete_file", {"path": "docs/requirements/cook/story.md"})[0]
    assert story.startswith("error: not deleted") and "still has requirements" in story
    assert tb.execute("delete_file", {"path": "recipes/scale.py"})[0].startswith("error: not allowed")


def test_a_story_without_requirements_goes_with_its_folder_and_an_agreed_system_stays(recipes):
    tb = authors.RequirementsChat(recipes).toolbox
    ws = store.workspace(recipes)
    story = {"path": "docs/requirements/shop/story.md", "content": "---\ntitle: Shop\n---\nA cook wants a list.\n"}
    assert tb.execute("write_file", story)[0].startswith("wrote")
    assert tb.execute("delete_file", {"path": story["path"]})[0].startswith("deleted")
    assert not (ws / "docs/requirements/shop").exists()
    arch = authors.ArchitectChat(recipes).toolbox
    agreed = arch.execute("delete_file", {"path": "docs/architecture/recipe-api.md"})[0]
    assert agreed.startswith("error: not deleted") and (ws / "docs/architecture/recipe-api.md").exists()
    draft = (ws / "docs/architecture/recipe-api.md").read_text().replace("status: agreed", "status: draft")
    (ws / "docs/architecture/recipe-api.md").write_text(draft)
    assert arch.execute("delete_file", {"path": "docs/architecture/recipe-api.md"})[0].startswith("deleted")


def test_the_architect_chat_writes_system_files_only_and_sees_them(recipes):
    a = authors.ArchitectChat(recipes)
    assert "SKILL: systems" in a.system() and "--- docs/architecture/recipe-api.md" in a.task()
    tb = a.toolbox
    edit = {"path": "docs/architecture/recipe-api.md", "old": "Python", "new": "Python, FastAPI"}
    refused = tb.execute("edit_file", edit)[0]  # the user agreed this system: what an agent changes is a draft again
    assert refused.startswith("error: not saved") and "a changed system is a draft again" in refused
    draft = {"path": edit["path"], "old": "status: agreed", "new": "status: draft"}
    assert tb.execute("edit_file", draft)[0].startswith("edited")
    assert tb.execute("edit_file", edit)[0].startswith("edited")
    sections = {"path": edit["path"], "old": "## Stack", "new": "## Classes\n- Recipe\n\n## Stack"}
    assert 'the section "Classes" is not part of the format' in tb.execute("edit_file", sections)[0]
    assert "system files" in tb.execute("write_file", {"path": "recipes/api.py", "content": "x\n"})[0]


def test_a_chat_addresses_them_by_name(recipes):
    assert chat.CHATS["requirement-files"] is authors.RequirementsChat
    assert chat.CHATS["systems"] is authors.ArchitectChat
    assert chat.addressed("@requirements write them as files") == "requirement-files"
    assert chat.addressed("@architect which systems?") == "systems" and chat.addressed("@thinker hi") == "requirements"
    assert {"requirement-files", "systems"} <= set(sessions.MODES) and "requirement-files" not in sessions.READ_ONLY
    rule = chat.CHATS["ask"](recipes).team_rule()
    assert "@requirements (writes and challenges the requirements" in rule and "@architect (describes" in rule
