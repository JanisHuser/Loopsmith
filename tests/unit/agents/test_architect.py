import pytest

from app.agents import architect
from app.core import store
from app.project import skills


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("arch", "test")
    p["requirements"] = [{"id": "REQ-1", "title": "Add", "description": "", "acceptance_criteria": ["2+3=5"]}]
    store.save(p)
    return p["id"]


def test_a_new_project_gets_no_existing_code_rules(project):
    assert "EXISTING CODEBASE" not in architect.brief(project)


def test_an_imported_repository_is_planned_on_top_of_its_code(project):
    p = store.load(project)
    p["repo"]["mode"] = "clone"
    store.save(p)
    b = architect.brief(project)
    assert "EXISTING CODEBASE" in b and "Never recreate" in b and "no task recreates" in b


def test_an_imported_repository_keeps_its_architecture(project):
    p = store.load(project)
    p["repo"]["mode"] = "fork"
    store.save(p)
    b = architect.brief(project)
    assert "THE ARCHITECTURE IS FIXED" in b and "codebase-analysis.md" in b and '"custom"' in b
    assert "No feature restructures the code" in b


def test_write_plan_makes_f0_groundwork_on_existing_code(project, monkeypatch):
    systems = []
    monkeypatch.setattr(architect.llm, "ask_json", lambda system, user, check, meter=None: systems.append(system) or {})
    architect.write_plan(project, "u", True, existing=True)
    architect.write_plan(project, "u", True)
    architect.write_plan(project, "u", False, existing=True)
    assert "GROUNDWORK, not a new architecture" in systems[0] and "walking skeleton" not in systems[0]
    assert "walking skeleton of the whole system" in systems[1] and "GROUNDWORK" not in systems[1]
    assert systems[2] == skills.text("architecture")
