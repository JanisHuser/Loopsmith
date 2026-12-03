from app.core import guidance
from app.loop import pipeline


def test_plan_gets_separate_test_run_and_structure_blocks():
    plan = {"contract": "c", "tasks": [{"title": "t"}], "run": {"start": "serve", "extra": 1}}
    pipeline._validate_plan(plan)
    assert plan["test"] == {"command": ""}
    assert plan["run"] == {"start": "serve", "ready": "", "smoke": ""}
    assert plan["structure"] == {"preset": "", "layout": []}


def test_tests_and_run_always_block_structure_and_quality_only_with_block():
    gates = {"tests": {"passed": False}, "run": {"skipped": True, "passed": None},
             "structure": {"passed": False}, "quality": {"passed": False}}
    g = guidance.effective({})  # structure + quality default to "report"
    assert pipeline.failing_gates(gates, g) == ["tests"]
    g.update(STRUCTURE_GATE="block", QUALITY_GATE="block")
    assert pipeline.failing_gates(gates, g) == ["tests", "structure", "quality"]


def test_plan_violations_respect_the_gate():
    plan = {"structure": {"preset": "python-package", "layout": ["main.py"]}}
    assert pipeline._plan_violations({}, plan)  # report mode still checks the plan
    assert pipeline._plan_violations({"guidance": {"STRUCTURE_GATE": "off"}}, plan) == []
