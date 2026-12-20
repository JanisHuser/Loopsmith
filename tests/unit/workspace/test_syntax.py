from app.workspace import syntax


def test_files_that_do_not_parse_are_named_with_what_is_wrong(tmp_path):
    """RecipeManager: a merge left app/services/recipe_service.py starting with an indented `raise`."""
    (tmp_path / "svc.py").write_text("    raise HTTPException(\n")
    (tmp_path / "ok.py").write_text("x = 1\n")
    (tmp_path / "bad.json").write_text("{nope")
    (tmp_path / "ok.json").write_text("{}")
    (tmp_path / "notes.md").write_text("<<< anything")
    found = syntax.errors(tmp_path, ["svc.py", "ok.py", "bad.json", "ok.json", "notes.md", "gone.py"])
    assert sorted(found) == ["bad.json", "svc.py"]
    assert found["svc.py"].startswith("line 1:")
    assert syntax.text({"svc.py": "line 1: unexpected indent"}) == "- svc.py: line 1: unexpected indent"


def test_undecodable_python_counts_as_broken(tmp_path):
    (tmp_path / "bin.py").write_bytes(b"\xff\xfe\x00")
    assert "cannot be read" in syntax.errors(tmp_path, ["bin.py"])["bin.py"]


def test_the_problem_of_one_text_comes_with_its_line():
    why, at = syntax.problem('def f():\n    x = """\n    return 1\n', "tests/test_f.py")
    assert at == 2 and why.startswith("line 2: unterminated triple-quoted string")
    assert syntax.problem("x = 1\n", "a.py") == ("", 0)
    assert syntax.problem("def (:\n", "notes.md") == ("", 0)  # not a kind that is checked
    why, at = syntax.problem('{"a": 1,}', "a.json")
    assert why and at == 0  # JSON says where in its own words
    assert syntax.problem("x = 1\x00\n", "a.py")[0]
