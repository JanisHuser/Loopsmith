from app.workspace import structure
from app.workspace.structure import match, parse_rules


def rules_of(findings):
    return sorted({f["rule"] for f in findings})


def test_parse_rules_collects_errors_and_values():
    r = parse_rules("""
        require: README.md, src/   # comment
        naming: files=snake_case dirs=Weird
        layers: api
        max: depth=3 files_per_dir=x
        nonsense here
    """)
    assert r.require == ["README.md", "src/"]
    assert r.naming == {"files": "snake_case"}
    assert len(r.errors) == 4


def test_parse_rules_adds_up_across_lines():
    r = parse_rules("forbid: *.bak\nforbid: *.orig")
    assert r.forbid == ["*.bak", "*.orig"]


def test_glob_matching():
    assert match("src/pkg/a.py", "src/**/*.py")
    assert match("src/a.py", "src/**/*.py")
    assert not match("lib/a.py", "src/**/*.py")
    assert match("deep/dir/x.bak", "*.bak")  # no slash: matches the basename anywhere
    assert match("tests/unit/test_a.py", "tests/**")
    assert not match("src/tests_helper.py", "tests/**")


def test_validate_layout_reports_missing_and_misplaced_files():
    r = parse_rules("require: README.md, tests/\ntests: tests/**\nnaming: files=snake_case\nmax: depth=2")
    found = structure.validate_layout(["src/pkg/sub/deep/Core.py", "src/test_core.py"], r)
    assert rules_of(found) == ["depth", "naming", "require", "tests"]


def test_validate_layout_accepts_a_clean_plan():
    r = parse_rules("require: README.md, src/, tests/\ntests: tests/**\nnaming: files=snake_case dirs=snake_case")
    assert structure.validate_layout(["README.md", "src/app/core.py", "tests/unit/test_core.py"], r) == []


def test_naming_ignores_ecosystem_files():
    r = parse_rules("naming: files=kebab-case")
    assert structure.validate_layout(["src/index.ts", "src/__init__.py", "Dockerfile", "src/my-util.ts"], r) == []


def test_check_on_workspace(tmp_path):
    (tmp_path / "app" / "api").mkdir(parents=True)
    (tmp_path / "app" / "db").mkdir(parents=True)
    (tmp_path / "app" / "api" / "routes.py").write_text("from app.db import store\n")
    (tmp_path / "app" / "db" / "store.py").write_text("from ..api import routes\n")
    (tmp_path / "old.bak").write_text("")
    r = parse_rules("forbid: *.bak\nlayers: app/api -> app/db\nmax: files_per_dir=1")
    found = structure.check(tmp_path, r)
    layer = [f for f in found if f["rule"] == "layers"]
    assert [(f["file"], f["line"]) for f in layer] == [("app/db/store.py", 1)]
    assert "old.bak" in {f["file"] for f in found if f["rule"] == "forbid"}


def test_js_relative_imports_are_resolved(tmp_path):
    (tmp_path / "src" / "ui").mkdir(parents=True)
    (tmp_path / "src" / "data").mkdir(parents=True)
    (tmp_path / "src" / "data" / "repo.js").write_text("import { x } from '../ui/button.js';\n")
    found = structure.check(tmp_path, parse_rules("layers: ui -> data"))
    assert [f["file"] for f in found] == ["src/data/repo.js"]


def test_check_path_only_reports_single_file_rules():
    r = parse_rules("require: README.md\nforbid: *.bak\nnaming: files=snake_case")
    assert rules_of(structure.check_path("src/BadName.py", r)) == ["naming"]
    assert structure.check_path("node_modules/x/Y.js", r) == []


def test_a_new_module_with_the_name_of_an_existing_one_is_a_twin():
    """The recipe manager: src/models/vendor.py beside src/app/db/models.py, src/repositories/ beside src/app/db/."""
    have = ["src/models/recipe.py", "src/repositories/recipe_repository.py", "src/app/db/models.py",
            "src/app/__init__.py", "tests/test_recipe.py", "web/recipe.ts", "src/app/main.py"]
    assert structure.twins(have, "src/app/models/recipe.py") == ["src/models/recipe.py"]
    assert structure.twins(have, "./src/app/repositories/recipe_repository.py") == [
        "src/repositories/recipe_repository.py"]
    assert structure.twins(have, "src/models/recipe.py") == []  # the file itself
    assert structure.twins(have, "src/models/models.py") == []  # a name every package has
    assert structure.twins(have, "src/models/__init__.py") == [] and structure.twins(have, "src/main.py") == []
    assert structure.twins(have, "tests/unit/test_recipe.py") == []  # tests are not modules of the app
    assert structure.twins(have, "docs/recipe.md") == [] and structure.twins(have, "src/recipe.js") == []
