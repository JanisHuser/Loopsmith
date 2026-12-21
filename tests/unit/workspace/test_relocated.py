from app.workspace import relocated


def _tree(ws, *files):
    for f in files:
        (ws / f).parent.mkdir(parents=True, exist_ok=True)
        (ws / f).write_text("x\n")


def test_a_directory_the_plan_names_that_was_built_one_level_down_is_found(tmp_path):
    _tree(tmp_path, "app/db/.gitkeep", "src/app/main.py", "src/app/api/__init__.py", "tests/test_main.py")
    files = ["app/api/vendors.py", "app/services/vendor_service.py", "tests/unit/test_vendors.py", "README.md"]
    assert relocated.moved(tmp_path, files) == {"app": "src/app"}


def test_a_directory_that_holds_code_or_has_no_single_home_stays(tmp_path):
    _tree(tmp_path, "app/main.py", "src/app/main.py")
    assert relocated.moved(tmp_path, ["app/api/vendors.py"]) == {}  # the plan's directory is in use
    other = tmp_path / "two"
    _tree(other, "src/app/main.py", "backend/app/main.py")
    assert relocated.moved(other, ["app/api/vendors.py"]) == {}  # two candidates: nobody guesses
    new = tmp_path / "new"
    _tree(new, "README.md")
    assert relocated.moved(new, ["app/api/vendors.py"]) == {}  # nothing built yet: the plan's layout holds
    assert relocated.moved(tmp_path / "missing", ["app/a.py"]) == {}
    tests = tmp_path / "tests-only"
    _tree(tests, "src/tests/test_a.py")
    assert relocated.moved(tests, ["tests/test_b.py"]) == {}  # tests and docs are never moved


def test_paths_and_text_point_to_where_the_directory_is():
    where = {"app": "src/app"}
    assert relocated.path("app/api/vendors.py", where) == "src/app/api/vendors.py"
    assert relocated.path("src/app/api/vendors.py", where) == "src/app/api/vendors.py"
    assert relocated.path("tests/test_a.py", where) == "tests/test_a.py" and relocated.path("app", where) == "app"
    text = "Add notes, in app/models/vendor.py (see src/app/main.py and webapp/x.py); the app/ runs."
    assert relocated.text(text, where) == ("Add notes, in src/app/models/vendor.py (see src/app/main.py and "
                                           "webapp/x.py); the app/ runs.")
