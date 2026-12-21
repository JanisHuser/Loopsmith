from app.agents import authors, chat


def test_the_requirements_chat_writes_requirement_files_only(recipes):
    a = authors.RequirementsChat(recipes)
    text = a.system()
    assert "SKILL: requirement-files" in text and "SKILL: chat-rules" in text and "you are @requirements" in text
    tb = a.toolbox
    new = {"path": "docs/requirements/cook/list-ingredients.md", "content": "---\ntitle: List ingredients\n---\nx\n"}
    assert tb.execute("write_file", new)[0].startswith("wrote")
    assert "which story" in tb.execute("write_file", {"path": "docs/requirements/loose.md", "content": "x\n"})[0]
    assert tb.execute("write_file", {"path": "recipes/scale.py", "content": "x\n"})[0].startswith("error: not allowed")
    assert "run_command" not in tb.names and "ask_user" in tb.names


def test_the_architect_chat_writes_system_files_only_and_sees_them(recipes):
    a = authors.ArchitectChat(recipes)
    assert "SKILL: systems" in a.system() and "--- docs/architecture/recipe-api.md" in a.task()
    tb = a.toolbox
    edit = {"path": "docs/architecture/recipe-api.md", "old": "Python", "new": "Python, FastAPI"}
    assert tb.execute("edit_file", edit)[0].startswith("edited")
    assert "system files" in tb.execute("write_file", {"path": "recipes/api.py", "content": "x\n"})[0]


def test_they_are_not_offered_in_today_s_chats_yet():
    assert not {authors.RequirementsChat, authors.ArchitectChat} & set(chat.CHATS.values())
