import pytest

from app.agents import architect
from app.agents.architect import Architect
from app.core import llm, store


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    p = store.create_project("arch", "test")
    p["requirements"] = [{"id": "REQ-1", "title": "Add", "description": "", "acceptance_criteria": ["2+3=5"]}]
    store.save(p)
    return p["id"]


def test_a_new_project_gets_no_existing_code_rules(project):
    assert "EXISTING CODEBASE" not in Architect(project).brief()


def test_an_imported_repository_is_planned_on_top_of_its_code(project):
    p = store.load(project)
    p["repo"]["mode"] = "clone"
    store.save(p)
    b = Architect(project).brief()
    assert "EXISTING CODEBASE" in b


def test_an_imported_repository_keeps_its_architecture(project):
    p = store.load(project)
    p["repo"]["mode"] = "fork"
    store.save(p)
    b = Architect(project).brief()
    assert "THE ARCHITECTURE IS FIXED" in b and "codebase-analysis.md" in b and '"custom"' in b


def test_the_plan_holds_no_stories(project, monkeypatch):
    said = {"stack": "Python", "contract": "calc.py: main(argv)", "features": [{"id": "F1"}], "tasks": [{"title": "x"}],
            "structure": {"preset": "custom", "layout": ["calc.py"]}}
    monkeypatch.setattr(llm, "ask_json", lambda system, user, check, meter=None: check(said) or said)
    plan = Architect(project).write_plan("u")
    assert plan["stack"] == "Python" and plan["structure"]["layout"] == ["calc.py"]
    assert "features" not in plan and "tasks" not in plan  # they come from the requirement files


def test_a_contract_given_as_a_list_is_kept_as_text():
    plan = {"contract": ["calc.py: the entry point", "calc.py add A B: prints the sum"]}
    architect.validate_plan(plan)
    assert plan["contract"] == "calc.py: the entry point\ncalc.py add A B: prints the sum"
