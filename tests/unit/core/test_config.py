import pytest

from app.core import config


def test_guidance_fields_are_part_of_settings():
    keys = {f["key"] for f in config.public()}
    assert set(config.GUIDANCE_KEYS) <= keys


def test_select_fields_expose_their_options():
    row = next(f for f in config.public() if f["key"] == "QUALITY_GATE")
    assert row["type"] == "select"
    assert row["options"] == ["off", "report", "block"]
    assert row["value"] == "report"


@pytest.mark.parametrize("raw, expected", [(True, True), ("true", True), ("on", True), ("0", False), (False, False)])
def test_bool_cast(raw, expected):
    assert config._cast("bool", raw) is expected


def test_update_validates_select_values():
    with pytest.raises(ValueError, match="must be one of"):
        config.update({"QUALITY_GATE": "sometimes"})


def test_update_rejects_negative_numbers():
    with pytest.raises(ValueError, match="negative"):
        config.update({"Q_MAX_COMPLEXITY": -1})


def test_update_and_reset_roundtrip():
    config.update({"QUALITY_GATE": "block", "TEST_AFTER_CHANGE": False, "Q_MIN_COVERAGE": "80"})
    assert config.value("QUALITY_GATE") == "block"
    assert config.value("TEST_AFTER_CHANGE") is False
    assert config.value("Q_MIN_COVERAGE") == 80
    config.reset("QUALITY_GATE")
    assert config.value("QUALITY_GATE") == "report"


def test_empty_text_is_kept_not_reset():
    """Clearing a policy text is a real choice; only an explicit reset brings the default back."""
    config.update({"QUALITY_POLICY": ""})
    assert config.value("QUALITY_POLICY") == ""
    config.reset("QUALITY_POLICY")
    assert config.value("QUALITY_POLICY").startswith("- Clear")


def test_every_settings_group_belongs_to_a_section():
    assert {f["section"] for f in config.public()} <= set(config.SECTIONS)
    assert "Other" not in {config.section_of(spec[0]) for spec in config.FIELDS.values()}


def test_settings_come_in_table_of_contents_order():
    groups = [g for _, gs in config.SECTIONS.values() for g in gs]
    seen = [f["group"] for f in config.public()]
    order = [groups.index(g) for g in seen]
    assert order == sorted(order)
    assert len(seen) == len(config.FIELDS)


def test_settings_saved_under_the_old_sprint_names_still_apply(monkeypatch):
    monkeypatch.setenv("SPRINT_MAX_ITERATIONS", "7")
    monkeypatch.setenv("BUILD_MODE", "sprints")
    assert config.FEATURE_MAX_ITERATIONS == 7 and config.BUILD_MODE == "features"
    monkeypatch.delenv("SPRINT_MAX_ITERATIONS")
    config.SETTINGS_FILE.write_text('{"SPRINT_ON_FAIL": "carry_over"}')
    config._cache["mtime"] = None
    assert config.FEATURE_ON_FAIL == "carry_over"
    assert next(r for r in config.public() if r["key"] == "FEATURE_ON_FAIL")["source"] == "settings"
    config.update({"FEATURE_ON_FAIL": "stop"})  # saving under the new name drops the old one
    assert config.FEATURE_ON_FAIL == "stop" and "SPRINT_ON_FAIL" not in config.SETTINGS_FILE.read_text()


def test_the_leaf_worker_falls_back_to_the_builder_model_then_the_default(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "default-model")
    assert config.model_for("leaf:TKT-3") == "default-model"
    monkeypatch.setenv("MODEL_BUILDER", "coder-30b")
    assert config.model_for("leaf:TKT-3") == "coder-30b" and config.model_for("builder:TKT-3") == "coder-30b"
    monkeypatch.setenv("MODEL_LEAF", "coder-7b")
    assert config.model_for("leaf:TKT-3") == "coder-7b" and config.model_for("builder:TKT-3") == "coder-30b"
    assert ("MODEL_LEAF", "Leaf worker") in config.ROLES and config.FIELDS["MODEL_LEAF"][0] == "Models per role"
    leaf = next(r for r in config.role_models() if r["key"] == "MODEL_LEAF")
    assert leaf["effective"] == "coder-7b"
