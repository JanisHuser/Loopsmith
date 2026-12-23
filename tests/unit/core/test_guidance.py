import pytest

from app.core import config, guidance


def test_project_overrides_win_over_settings():
    config.update({"QUALITY_GATE": "block"})
    p = {"guidance": {"QUALITY_GATE": "off", "Q_MIN_COVERAGE": 90}}
    g = guidance.effective(p)
    assert g["QUALITY_GATE"] == "off"
    assert g["Q_MIN_COVERAGE"] == 90
    assert guidance.effective({})["QUALITY_GATE"] == "block"
    assert guidance.sources(p)["QUALITY_GATE"] == "project"
    assert guidance.sources(p)["RUN_POLICY"] == "default"


def test_set_overrides_validates_and_removes():
    p = {"guidance": {"QUALITY_GATE": "block"}}
    guidance.set_overrides(p, {"Q_MAX_COMPLEXITY": "12", "QUALITY_GATE": None})
    assert p["guidance"] == {"Q_MAX_COMPLEXITY": 12}
    with pytest.raises(ValueError):
        guidance.set_overrides(p, {"NOT_A_KEY": 1})
    with pytest.raises(ValueError):
        guidance.set_overrides(p, {"STRUCTURE_PRESET": "made-up"})


def test_auto_preset_uses_the_planners_choice():
    p = {"plan": {"structure": {"preset": "python-package"}}}
    assert guidance.preset_name(p) == "python-package"
    assert "pyproject.toml" in guidance.rules_text(p)
    assert guidance.preset_name({}) == "auto"


def test_extra_rules_are_appended_to_the_preset():
    p = {"guidance": {"STRUCTURE_PRESET": "node-ts", "STRUCTURE_RULES": "forbid: *.tmp"}}
    r = guidance.rules(p)
    assert "*.tmp" in r.forbid and "*.bak" in r.forbid


def test_prompt_sections_depend_on_role():
    builder = guidance.prompt({}, "builder")
    for section in ("## Structure", "## Test", "## Quality goals", "## Run"):
        assert section in builder
    assert "run_tests" in builder and "run_app" in builder
    verifier = guidance.prompt({}, "verifier")
    assert "## Structure" not in verifier and "## Run" not in verifier


def test_a_designer_reads_where_files_belong_and_nothing_else():
    picked = {"plan": {"structure": {"preset": "python-package"}}}
    designer = guidance.prompt(picked, "designer")
    assert "## Structure (preset: python-package" in designer and "require: README.md, pyproject.toml" in designer
    assert "## Test" not in designer and "## Quality goals" not in designer and "## Run" not in designer


def test_the_presets_are_listed_only_while_none_is_picked():
    assert "Preset fastapi-service:" in guidance.prompt({}, "planner")
    picked = guidance.prompt({"plan": {"structure": {"preset": "custom"}}}, "planner")
    assert "Preset fastapi-service:" not in picked and "Pick the preset" not in picked


def test_quality_section_disappears_when_gate_is_off():
    assert "## Quality goals" not in guidance.prompt({"guidance": {"QUALITY_GATE": "off"}}, "builder")
