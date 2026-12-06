import pytest

from app.agents import architect
from app.core import store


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
