from app.agents import context

P = {"id": "p", "requirements": [
    {"id": "REQ-1", "title": "Import recipes", "acceptance_criteria": ["imports a PDF", "imports a web page"]},
    {"id": "REQ-2", "title": "Search recipes", "acceptance_criteria": ["finds by title"]},
    {"id": "REQ-3", "title": "Share recipes", "acceptance_criteria": ["sends a link"]}]}
LEAF = {"id": "TKT-4", "title": "PDF import", "description": "parse a PDF into a recipe",
        "criteria": ["REQ-1.1"], "files": ["app/pdf.py", "app/recipe.py"], "interface": "def parse(path) -> Recipe",
        "done_when": ["tests/test_pdf.py::test_parses_title", "tests/test_pdf.py::test_parses_steps"]}


def workspace(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app/recipe.py").write_text("class Recipe:\n    pass\n")
    (tmp_path / "app/store.py").write_text("")
    (tmp_path / "app/__pycache__").mkdir()
    return tmp_path


def test_a_leaf_is_a_ticket_that_names_its_files():
    assert context.is_leaf(LEAF)
    assert not context.is_leaf({"id": "TKT-1", "title": "old style"}) and not context.is_leaf(None)


def test_the_bundle_has_the_leaf_its_criteria_files_and_tests(tmp_path):
    ws = workspace(tmp_path)
    (ws / "tests").mkdir()
    (ws / "tests/test_pdf.py").write_text("def test_parses_title():\n    assert False\n")
    text, shown = context.bundle(P, LEAF, ws, set())
    assert "TKT-4: PDF import" in text and "parse a PDF into a recipe" in text
    assert "- REQ-1.1 (REQ-1: Import recipes): imports a PDF" in text and "imports a web page" not in text
    assert "def parse(path) -> Recipe" in text and "- tests/test_pdf.py::test_parses_steps" in text
    assert "--- app/recipe.py ---\n    1| class Recipe:\n    2|     pass" in text  # as read_file shows it
    assert "--- app/pdf.py (new file)" in text
    assert "--- tests/test_pdf.py ---\n    1| def test_parses_title():" in text
    assert text.count("--- tests/test_pdf.py") == 1  # named twice in done_when, shown once
    assert "- REQ-2: Search recipes\n- REQ-3: Share recipes" in text and "- REQ-1: Import" not in text
    assert "app/: __pycache__" not in text and "app/: recipe.py, store.py" in text
    assert "tests/: test_pdf.py" in text
    assert shown == {"app/recipe.py", "tests/test_pdf.py"}  # a new file is not in it in full


def test_a_missing_test_file_and_a_new_directory(tmp_path):
    text, shown = context.bundle(P, {**LEAF, "files": ["lib/pdf.py"]}, tmp_path, {"REQ-1.1"})
    assert "--- tests/test_pdf.py (new file)" in text and "lib/: (new directory)" in text
    assert "imports a PDF (delivered by a later feature" in text
    assert shown == set()


def test_over_the_budget_the_leaf_stays_and_files_are_named(tmp_path):
    ws = workspace(tmp_path)
    (ws / "app/pdf.py").write_text("x = 1\n" * 1500)  # about 6.5k tokens with line numbers
    text, shown = context.bundle(P, LEAF, ws, set(), budget=2000)
    assert "TKT-4: PDF import" in text and "imports a PDF" in text
    assert f"--- app/pdf.py {context.NOT_SHOWN}" in text and "x = 1" not in text
    assert "--- app/recipe.py ---" in text  # the next one still fits
    assert shown == {"app/recipe.py"}
    text, shown = context.bundle(P, LEAF, ws, set())
    assert shown == {"app/pdf.py", "app/recipe.py"} and context.tokens(text) < context.BUDGET


def test_the_contract_of_a_leaf_is_its_interface():
    text = context.contract(LEAF)
    assert text.startswith("def parse(path) -> Recipe") and "CONTRACT.md" in text
    assert "(no interface of its own)" in context.contract({**LEAF, "interface": ""})


def test_a_leaf_that_names_new_code_outside_the_source_tree_says_where_it_goes(tmp_path):
    """The recipe manager's F6: 25 leaves specified before the rule name recipes/, sync/ and db/ at the top, while the
    app is in src/app/. Their worker is told where the code goes, and a leaf in the tree is told nothing."""
    for d in ("api", "db", "services"):
        (tmp_path / "src/app" / d).mkdir(parents=True)
        for n in ("a", "b"):
            (tmp_path / "src/app" / d / f"{n}.py").write_text("x = 1\n")
    stray = {**LEAF, "files": ["recipes/import_service.py", "src/app/db/a.py"]}
    text, _ = context.bundle(P, stray, tmp_path, set())
    assert "=== WHERE THIS CODE GOES ===" in text and context.MISPLACED in text
    assert "- recipes/import_service.py would start `recipes/`" in text and "src/app/" in text.split("WHERE THIS")[1]
    assert text.count("would start") == 1  # the file that exists is where it is
    inside, _ = context.bundle(P, {**LEAF, "files": ["src/app/services/importer.py"]}, tmp_path, set())
    assert "WHERE THIS CODE GOES" not in inside
