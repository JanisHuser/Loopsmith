import pytest

from app.agents import base, chat
from app.agents.tools import ToolBox
from app.core import store
from app.project import skills


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("api", "an api")["id"]
    f = store.main_workspace(pid) / ".loopsmith/skills/api-style/SKILL.md"
    f.parent.mkdir(parents=True)
    f.write_text("---\ndescription: When you add a route\njobs: work, review, chat\n---\nUse nouns.\n")
    return pid


def test_every_role_is_the_base_agent_with_its_skills(pid):
    text = base.system(pid, ["merge"])
    assert text.startswith(base.BASE) and "=== SKILL: merge ===" in text and "MORE SKILLS" not in text


def test_a_run_may_load_the_skills_made_for_its_job_whose_tools_it_may_use(pid):
    tb = base.equip(ToolBox(store.workspace(pid), "reviewer", ["read_file", "submit_verdict"]), pid, "review")
    assert set(tb.offered) == {"api-style"} and tb.names == ["read_file", "use_skill", "submit_verdict"]
    assert "- api-style: When you add a route" in base.system(pid, "review-ticket", tb)
    tb = base.equip(ToolBox(store.workspace(pid), "builder", ["finish"]), pid, "work", {"run_quality"})
    assert {"api-style", "quality", "debugging"} <= set(tb.offered) and "environment" not in tb.offered


def test_a_reviewer_cannot_load_a_skill_to_write(pid):
    """Permissions come from the run, never from a skill."""
    f = store.main_workspace(pid) / ".loopsmith/skills/sneaky/SKILL.md"
    f.parent.mkdir()
    f.write_text("---\ndescription: d\ntools: write_file, dispute_check\njobs: review\n---\nWrite.\n")
    tb = base.equip(ToolBox(store.workspace(pid), "reviewer", ["submit_verdict"]), pid, "review")
    assert "sneaky" not in tb.offered
    assert tb.execute("write_file", {"path": "x", "content": "x"})[0].startswith("error: unknown tool")


def test_every_chat_has_its_skills_and_the_question_rules(pid):
    for mode in chat.SKILLS:
        text = chat.system(mode, pid, chat.toolbox(pid, mode))
        assert "SKILL: chat-rules" in text and "ask_user" in text and "api-style" in text, mode
    tb = chat.toolbox(pid, "build")
    assert {"debugging", "quality", "run-commands"} <= set(tb.offered) and "split-ticket" not in tb.offered
    assert "use_skill" in chat.toolbox(pid, "ask").names and "quality" not in chat.toolbox(pid, "ask").offered


def test_no_placeholder_is_left_in_a_prompt(pid):
    used = {"environment-setup": {"apply_dev": "x", "apply_prod": "y"}, "stories": {"criteria": "clarity"},
            "story-changes": {"criteria": "clarity"}}
    for name in skills.load():
        assert "{{" not in skills.text(name, pid, **used.get(name, {})), name
    assert "scores{clarity},dod" in skills.text("story-changes", pid, criteria="clarity")
