from app.core import guidance
from app.workspace import quality


def defaults(**over):
    g = guidance.effective({})
    g.update(over)
    return g


def test_write_configs_follow_the_goals(tmp_path):
    files = quality.write_configs(tmp_path, defaults(Q_MAX_COMPLEXITY=7, Q_SECURITY="off"))
    assert ".loopsmith/quality/ruff.toml" in files
    ruff = (tmp_path / "quality" / "ruff.toml").read_text()
    assert "max-complexity = 7" in ruff and '"C90"' in ruff and '"S"' not in ruff
    eslint = (tmp_path / "quality" / "eslint.config.mjs").read_text()
    assert '"complexity": ["error", 7]' in eslint


def test_builtin_checks(tmp_path):
    body = "\n".join(f"    x = {i}" for i in range(12))
    (tmp_path / "a.py").write_text(f"def long():\n{body}\n    return x  # noqa: F821\n")
    findings, metrics = [], {}
    quality._builtin(tmp_path, ["a.py"], defaults(Q_MAX_FUNC_LINES=10, Q_MAX_FILE_LINES=5), findings, metrics)
    cats = sorted(f["category"] for f in findings)
    assert cats == ["file_length", "func_length", "suppression"]
    assert metrics["suppressions"] == 1


def test_baseline_only_counts_new_findings(tmp_path):
    old = {"category": "lint", "rule": "F401", "file": "a.py", "line": 3, "message": "unused import x"}
    quality.save_baseline(tmp_path, [old], {"coverage": 40.0})
    moved = {**old, "line": 9}  # same finding after the code moved: still known
    new = {"category": "lint", "rule": "F841", "file": "a.py", "line": 4, "message": "unused var"}
    fresh = quality.mark_new([moved, new], quality.load_baseline(tmp_path))
    assert fresh == [new]


def goal(goals, key):
    return next(x for x in goals if x["key"] == key)


def test_goals_respect_thresholds_and_tools():
    new = [{"category": "lint"}, {"category": "complexity"}]
    tools = {"ruff": "ok", "mypy": "missing"}
    goals = quality.evaluate(defaults(Q_MAX_LINT_ERRORS=1), new, {"suppressions": 0, "coverage_state": "not_run"},
                             tools, None, {".py"})
    assert goal(goals, "lint")["passed"]
    assert not goal(goals, "complexity")["passed"]
    assert goal(goals, "typecheck")["skipped"]  # mypy missing: skipped, not failed
    assert goal(goals, "coverage")["skipped"]


def test_coverage_may_not_drop_below_baseline():
    metrics = {"coverage": 45.0, "coverage_state": "measured", "suppressions": 0}
    g = defaults(Q_MIN_COVERAGE=70)
    assert goal(quality.evaluate(g, [], metrics, {}, {"metrics": {"coverage": 40.0}}, set()), "coverage")["passed"]
    assert not goal(quality.evaluate(g, [], metrics, {}, {"metrics": {"coverage": 50.0}}, set()), "coverage")["passed"]
    assert not goal(quality.evaluate(g, [], metrics, {}, None, set()), "coverage")["passed"]


def test_missing_unit_tests_fail_the_coverage_goal():
    goals = quality.evaluate(defaults(), [], {"coverage_state": "no_tests", "suppressions": 0}, {}, None, set())
    cov = goal(goals, "coverage")
    assert not cov["passed"] and "no unit tests" in cov["note"]


def test_analyze_with_gates_off_runs_nothing(tmp_path):
    p = {"guidance": {"QUALITY_GATE": "off", "STRUCTURE_GATE": "off"}}
    (tmp_path / "x.py").write_text("import os\n")
    res = quality.analyze(tmp_path, tmp_path / ".loopsmith", p)
    assert res["quality"]["passed"] is None and res["structure"]["passed"] is None
    assert res["quality"]["tools"] == {}
