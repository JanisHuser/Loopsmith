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


def test_new_code_outside_the_projects_source_tree_is_stray():
    """The recipe manager's app is in src/app/, with one stray app/db/x.py; 25 open leaves of its F6 named recipes/,
    sync/, db/ and auth/ at the top, and 20 of F3 and F5 app/."""
    have = [f"src/app/{d}/{n}.py" for d in ("api", "db", "services", "utils") for n in ("a", "b", "c")]
    have += ["src/models/recipe.py", "src/models/vendor.py", "app/db/session.py", "tests/test_a.py", "debug_db.py",
             "templates/import.html", "README.md"]
    assert structure.stray(have, "recipes/import_service.py") == ["src/app/", "src/models/", "app/"]
    assert structure.stray(have, "./app/services/pantry.py")[0] == "src/app/"  # one file there is not a home
    assert structure.stray(have, "src/app/sync/cloud.py") == [] and structure.stray(have, "src/sync/cloud.py") == []
    assert structure.stray(have, "static/js/view_switcher.js") == []  # the project has no file of that language yet
    assert structure.stray(have, "static/css/ipad.css") == [] and structure.stray(have, "import_tool.py") == []
    assert structure.stray(have, "e2e/test_import.py") == []  # a test
    assert structure.stray(["src/a.py", "src/b.py"], "lib/c.py") == []  # hardly any code: no tree to keep to yet
    assert structure.stray(["src/a.py", "src/b.py", "lib/c.py"], "lib/d.py") == []  # a third of the code is a home
    why = structure.misplaced(have, "recipes/import_service.py")
    assert why.startswith("recipes/import_service.py would start `recipes/`") and "src/app/" in why
    assert "second module named like src/models/recipe.py" in structure.misplaced(have, "recipes/recipe.py")  # first
    assert structure.misplaced(have, "src/app/api/d.py") == ""


def test_loopsmiths_own_files_are_not_held_to_the_projects_rules(tmp_path):
    """A story's folder is named after its title, with hyphens, in a project whose folders are snake_case."""
    rules = structure.parse_rules("naming: files=snake_case dirs=snake_case\nmax: files_per_dir=1")
    files = ["docs/requirements/add-in-the-shell/print-a-sum.md", "docs/requirements/add-in-the-shell/story.md",
             "docs/architecture/recipe-api.md", "my-pkg/core.py"]
    for f in files:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("")
    assert [x["file"] for x in structure.check(tmp_path, rules, files)] == ["my-pkg"]
    assert structure.check_path("docs/requirements/add-in-the-shell/story.md", rules) == []
