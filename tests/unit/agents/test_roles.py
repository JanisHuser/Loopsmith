import pytest

from app.agents import roles
from app.agents.base import OneShot
from app.agents.reviewer import Reviewer
from app.core import llm, plugins, store
from app.project import skills


class Strict(Reviewer):
    skills = ("review-requirement", "house-rules")


class Lender(plugins.Plugin):
    title = "House"

    def __init__(self, agent):
        self.agent = agent

    def agents(self):
        return {"reviewer": self.agent}

    def context(self, run, role):
        return f"rules for {role}"


@pytest.fixture
def lend(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path / "projects", raising=False)
    pid = store.create_project("p", "x")["id"]

    def go(agent=Strict):
        x = plugins.Loaded("house", tmp_path / "house", False, Lender(agent))
        monkeypatch.setattr(plugins, "active", lambda _pid: [x])
        f = x.path / "skills/house-rules/SKILL.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("---\ndescription: ours\n---\nNo globals.\n")
        return pid
    return go


def test_without_a_plugin_the_built_in_agent_works(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    assert roles.pick(store.create_project("p", "x")["id"], "reviewer", Reviewer) is Reviewer


def test_a_lent_agent_takes_the_role_with_its_skill_and_context(lend):
    pid = lend()
    agent = roles.pick(pid, "reviewer", Reviewer)
    assert agent is Strict
    prompt = agent(pid, {"id": "REQ-1"}, "").system()
    assert "No globals." in prompt and prompt.endswith("=== FROM House ===\nrules for reviewer")


@pytest.mark.parametrize("agent", [dict, "Reviewer", OneShot])
def test_an_agent_that_does_not_fit_the_role_is_not_used(lend, agent):
    pid = lend(agent)
    assert roles.pick(pid, "reviewer", Reviewer) is Reviewer
    assert any("is not a Reviewer" in e["text"] for e in store.read_events(pid, 0)[0])


def test_one_shot_agents_read_the_context_too(lend, monkeypatch):
    class Asker(OneShot):
        name, skills = "thinker", ("concept",)
    seen = []
    monkeypatch.setattr(llm, "ask_json", lambda system, *a, **kw: seen.append(system) or {})
    Asker(lend()).ask("x", lambda d: None)
    assert "rules for thinker" in seen[0]


def test_the_projects_own_skill_wins_over_a_plugins(lend):
    pid = lend()
    assert skills.load(pid)["house-rules"].body == "No globals."
    f = store.main_workspace(pid) / ".loopsmith/skills/house-rules/SKILL.md"
    f.parent.mkdir(parents=True)
    f.write_text("---\ndescription: ours\n---\nGlobals are fine.\n")
    assert skills.load(pid)["house-rules"].body == "Globals are fine."
