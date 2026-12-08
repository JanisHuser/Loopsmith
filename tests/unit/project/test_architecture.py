from app.project import architecture

TOP = ["README.md", "calc/", "tests/"]


def _plan(layout=(), tasks=(), features=()):
    return {"structure": {"layout": list(layout)}, "tasks": list(tasks), "features": list(features)}


def test_a_plan_that_extends_the_existing_code_keeps_the_architecture():
    plan = _plan(["README.md", "calc/", "calc/core.py", "calc/history.py", "tests/test_history.py", "docs/usage.md"],
                 [{"id": "T1", "title": "Add history", "details": "extend calc/core.py with a history list"}],
                 [{"id": "F1", "goal": "History"}])
    assert architecture.findings(plan, TOP) == []


def test_new_top_level_directories_change_the_layout():
    plan = _plan(["src/", "src/calc/core.py", "app/main.py", "calc/x.py", "setup.cfg", ".github/workflows/ci.yml"])
    found = architecture.findings(plan, TOP)
    assert [(f["file"], f["rule"], f["category"]) for f in found] == [
        ("src/", "layout", "architecture"), ("app/", "layout", "architecture")]
    assert "codebase-analysis.md" in found[0]["message"]


def test_restructuring_tasks_and_features_are_refused():
    plan = _plan(tasks=[{"id": "T1", "title": "Restructure the package", "details": ""},
                        {"id": "T2", "title": "History", "details": "Rewrite calc.py from scratch"},
                        {"id": "T3", "title": "Support history", "details": "port numbers to the report"}],
                 features=[{"id": "F0", "goal": "Architecture: walking skeleton of the whole system"},
                           {"id": "F1", "goal": "Migrate to FastAPI"}])
    found = architecture.findings(plan, TOP)
    assert [(f["file"], f["rule"]) for f in found] == [
        ("T1", "restructure"), ("T2", "restructure"), ("F0", "restructure"), ("F1", "restructure")]
    assert "'Restructure'" in found[0]["message"]


def test_features_the_planner_wrote_are_checked_too():
    plan = {"structure": {"layout": []}, "tasks": [], "features": [{"id": "F1", "goal": "Re-architect storage"}]}
    assert architecture.findings(plan, TOP)[0]["file"] == "F1"
