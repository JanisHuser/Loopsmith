import pytest

from app.agents import builder
from app.agents.tools import DEFS
from app.core import store
from app.project import skills

TEXT = "---\ndescription: When the API changes\ntools: run_quality, use_x\n---\nDo this.\n"


@pytest.fixture
def pid(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("api", "an api")["id"]


def own(pid, name, text):
    f = store.main_workspace(pid) / ".loopsmith/skills" / name / "SKILL.md"
    f.parent.mkdir(parents=True)
    f.write_text(text)


def test_parse():
    s = skills.parse(TEXT, "api-change", ("work",))
    assert s == skills.Skill("api-change", "When the API changes", "Do this.", ("run_quality", "use_x"), ("work",))
    assert skills.parse(TEXT.replace("---\nDo", "jobs: review, admin\n---\nDo"), "x", ("work",)).jobs == ("review",)
    for text, folder in (("no front", "x"), (TEXT, "Bad Name"), ("---\ntools: a\n---\nx", "x"),
                         ("---\ndescription: d\n---\n \n", "x")):
        assert skills.parse(text, folder) is None


def test_the_built_in_skills_are_complete():
    found = skills.load()
    folders = [f.parent.name for f in skills.BUILT_IN.rglob("SKILL.md")]
    assert len(folders) == len(set(folders))  # a name is unique over all groups
    assert set(found) == set(folders)  # every one of them parses, and each sits in a group
    assert {f.name for f in skills.BUILT_IN.iterdir() if f.is_dir()} == {
        "attacker", "builder", "chat", "devops", "planner", "product", "reviewer"}
    assert builder  # its import defines write_playbook
    for s in found.values():
        assert set(s.tools) <= set(DEFS), s.name
        assert len(s.description) < 200, s.name


def test_a_project_adds_skills_and_replaces_the_text_of_a_built_in_one(pid):
    own(pid, "api-change", TEXT)
    own(pid, "debugging", "---\ndescription: mine\ntools: write_playbook\njobs: review\n---\nOur way.\n")
    found = skills.load(pid)
    assert found["api-change"].jobs == ("work", "chat")
    d = found["debugging"]
    assert (d.description, d.body) == ("mine", "Our way.") and d.tools == () and d.jobs == ("work",)
    assert skills.load()["debugging"].body != "Our way."


def test_values_are_filled_in(pid):
    own(pid, "x", "---\ndescription: d\n---\nRun {{cmd}} on {\"a\": 1}\n")
    assert skills.text("x", pid, cmd="make") == "Run make on {\"a\": 1}"
