from app.workspace import survey
from tests.unit import gitrepo


def _repo(tmp_path, files):
    gitrepo.init(tmp_path)
    gitrepo.commit(tmp_path, files, "init")
    return tmp_path


def test_survey_lists_languages_manifests_tests_and_entry_points(tmp_path):
    ws = _repo(tmp_path, {
        "README.md": "# calc", "pyproject.toml": "[project]", "src/calc/__main__.py": "", "src/calc/core.py": "",
        "tests/test_core.py": "", "web/index.js": "", "web/index.test.js": "", ".loopsmith/plan.json": "{}",
        "docs/notes/codebase-analysis.md": "old", "deep/a/b/c/main.py": ""})
    s = survey.survey(ws)
    assert ".loopsmith/plan.json" not in s["files"] and "docs/notes/codebase-analysis.md" not in s["files"]
    assert s["languages"] == {"Python": 4, "JavaScript": 2}
    assert s["manifests"] == ["pyproject.toml"]
    assert s["tests"] == ["tests/test_core.py", "web/index.test.js"]
    assert s["entry_points"] == ["src/calc/__main__.py", "web/index.js"]  # too deep: not an entry point
    assert s["top_level"] == ["README.md", "deep/", "pyproject.toml", "src/", "tests/", "web/"]
    assert survey.has_code(s)


def test_a_repo_with_only_a_readme_has_no_code(tmp_path):
    s = survey.survey(_repo(tmp_path, {"README.md": "# x", "LICENSE": "MIT", ".gitignore": "*.pyc"}))
    assert not survey.has_code(s)


def test_survey_walks_a_folder_that_is_not_a_repository(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "mod.py").write_text("")
    assert survey.survey(tmp_path)["files"] == ["pkg/mod.py"]


def test_is_test_recognises_common_layouts():
    for path in ("tests/x.py", "pkg/test_x.py", "x_test.go", "src/__tests__/a.js", "a.spec.ts", "FooTest.java",
                 "spec/user_spec.rb"):
        assert survey.is_test(path), path
    assert not survey.is_test("src/contest.py")


def test_inventory_is_markdown_and_capped(tmp_path):
    s = {"files": ["a"] * 3, "languages": {"Python": 3}, "manifests": [], "tests": [f"t{i}" for i in range(5)],
         "entry_points": ["main.py"], "top_level": ["a"]}
    text = survey.inventory(s, limit=2)
    assert "- Languages: Python (3 files)" in text
    assert "- t1\n- … and 3 more" in text
    assert "Build and dependency manifests:\n- (none)" in text
