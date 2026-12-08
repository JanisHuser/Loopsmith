from app.core import guidance
from app.agents import architect
from app.loop import planning
from app.loop import verify


def test_plan_gets_separate_test_run_and_structure_blocks():
    plan = {"contract": "c", "tasks": [{"title": "t"}], "run": {"start": "serve", "extra": 1}}
    architect.validate_plan(plan)
    assert plan["test"] == {"command": ""}
    assert plan["run"] == {"start": "serve", "ready": "", "smoke": ""}
    assert plan["structure"] == {"preset": "", "layout": []}


def test_tests_and_run_always_block_structure_and_quality_only_with_block():
    gates = {"tests": {"passed": False}, "run": {"skipped": True, "passed": None},
             "structure": {"passed": False}, "quality": {"passed": False}}
    g = guidance.effective({})  # structure + quality default to "report"
    assert verify.failing_gates(gates, g) == ["tests"]
    g.update(STRUCTURE_GATE="block", QUALITY_GATE="block")
    assert verify.failing_gates(gates, g) == ["tests", "structure", "quality"]


def test_plan_violations_respect_the_gate():
    plan = {"structure": {"preset": "python-package", "layout": ["main.py"]}}
    assert planning.plan_violations({}, plan)  # report mode still checks the plan
    assert planning.plan_violations({"guidance": {"STRUCTURE_GATE": "off"}}, plan) == []


def test_plan_violations_on_existing_code_add_the_architecture_rules():
    plan = {"structure": {"preset": "custom", "layout": ["calc/core.py", "src/new.py"]},
            "tasks": [{"id": "T1", "title": "Rewrite calc from scratch"}]}
    assert planning.plan_violations({}, plan) == []  # a new project: only the structure rules
    found = planning.plan_violations({}, plan, ["calc/"])
    assert [(f["category"], f["rule"]) for f in found] == [("architecture", "layout"), ("architecture", "restructure")]
    off = planning.plan_violations({"guidance": {"STRUCTURE_GATE": "off"}}, plan, ["calc/"])
    assert len(off) == 2  # the existing architecture is kept even with the structure gate off
