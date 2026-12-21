from app.domain import leaves


def leaf(**kw):
    return {"title": "Add numbers", "criteria": ["REQ-1.1"], "files": ["calc.py"],
            "done_when": ["tests/test_calc.py::test_add"], **kw}


def test_a_small_specified_leaf_is_valid():
    assert leaves.problems(leaf()) == []
    assert leaves.is_spec(leaf()) and not leaves.is_spec({"title": "old"}) and not leaves.is_spec(leaf(files=[]))


def test_too_many_criteria_or_files_are_split():
    found = leaves.problems(leaf(criteria=["REQ-1.1", "REQ-1.2", "REQ-2.1", "REQ-2.2"]))
    assert len(found) == 1 and found[0].startswith("split it: 4 criteria") and "parent" in found[0]
    files = ["a.py", "b.py", "c.py", "d.py"]
    assert leaves.problems(leaf(files=files))[0].startswith("split it: 4 files (a.py, b.py, c.py, d.py)")
    tests = ["tests/test_a.py", "src/test_b.py", "web/b.test.js", "web/c.spec.ts", "pkg/d_test.py"]
    assert leaves.problems(leaf(files=["a.py", "b.py", "c.py", *tests])) == []  # tests do not count


def test_done_when_names_tests_as_path_and_name():
    assert leaves.problems(leaf(done_when=[]))[0].startswith("name done_when")
    found = leaves.problems(leaf(done_when=["tests/test_calc.py::test_add", "it adds", "::x"]))
    assert found == ["fix done_when: it adds, ::x is not path::test_name (e.g. tests/test_calc.py::test_add)"]
    assert leaves.problems(leaf(done_when=["web/calc.test.js::adds two numbers"])) == []


def test_a_title_joining_two_deliverables_is_split():
    for title in ("Add and subtract", "Add, subtract", "Parse & print"):
        assert leaves.problems(leaf(title=title))[0].startswith("split it: the title")
    assert leaves.problems(leaf(title="Command line parser")) == []


def test_coverage_finds_missing_and_doubled_criteria():
    ls = [{"id": "TKT-1", "criteria": ["REQ-1.1", "REQ-9.9"]}, {"id": "TKT-2", "criteria": ["REQ-1.1"]},
          {"id": "TKT-3"}]
    assert leaves.coverage(["REQ-1.1", "REQ-1.2"], ls) == {"missing": ["REQ-1.2"],
                                                          "twice": {"REQ-1.1": ["TKT-1", "TKT-2"]}}
    assert leaves.coverage(["REQ-1.1"], ls[:1]) == {"missing": [], "twice": {}}
    assert leaves.coverage([], []) == {"missing": [], "twice": {}}


def test_a_leafs_footprint_is_its_files_and_the_files_of_its_tests():
    t = leaf(files=["./calc.py", "app\\ui.py"], done_when=["tests/test_calc.py::test_add", "tests/test_calc.py::t2"])
    assert leaves.footprint(t) == {"calc.py", "app/ui.py", "tests/test_calc.py"}
    assert leaves.footprint({"title": "old"}) == set()


def test_shared_files_by_default_and_from_the_setting(monkeypatch):
    assert not leaves.shared(leaf())
    for f in ("requirements-dev.txt", "pyproject.toml", "web/package.json", "app/__init__.py", "Cargo.lock",
              "go.sum", "app/migrations/0002_x.py", "alembic/versions/a.py"):
        assert leaves.shared(leaf(files=[f])), f
    assert not leaves.shared(leaf(files=["app/migrations.py", "docs/package.json.md"]))
    assert leaves.shared(leaf(done_when=["tests/__init__.py::test_x"]))  # a test's file counts too
    monkeypatch.setenv("LEAF_SHARED_FILES", "# ours\napp/main.py\nschema/**\n")
    assert leaves.shared_patterns() == ["app/main.py", "schema/**"]
    assert leaves.shared(leaf(files=["app/main.py"])) and leaves.shared(leaf(files=["schema/v1/a.sql"]))
    assert not leaves.shared(leaf(files=["pyproject.toml"])) and not leaves.shared(leaf(files=["main.py"]))


def test_a_leafs_tests_by_the_file_they_are_in():
    t = {"files": ["calc.py"], "done_when": ["./tests/test_calc.py::test_add", "tests/test_calc.py::test_sub",
                                             "tests/test_ui.py::test_shown", "::nameless"]}
    assert leaves.tests_by_file(t) == {"tests/test_calc.py": ["./tests/test_calc.py::test_add",
                                                               "tests/test_calc.py::test_sub"],
                                        "tests/test_ui.py": ["tests/test_ui.py::test_shown"]}
    assert leaves.tests_by_file({"title": "old"}) == {}


def test_leaves_run_beside_each_other_only_with_disjoint_footprints():
    a = leaf(id="TKT-1", files=["a.py"], done_when=["tests/test_a.py::test_a"])
    b = leaf(id="TKT-2", files=["b.py"], done_when=["tests/test_b.py::test_b"])
    c = leaf(id="TKT-3", files=["c.py"], done_when=["tests/test_a.py::test_c"])  # shares a's test file
    assert leaves.may_run_beside(a, []) and leaves.may_run_beside(a, [a])  # itself is no other
    assert leaves.may_run_beside(b, [a]) and not leaves.may_run_beside(c, [a]) and leaves.may_run_beside(c, [b])
    shared = leaf(id="TKT-4", files=["requirements.txt"], done_when=["tests/test_d.py::test_d"])
    old = {"id": "TKT-5", "title": "old style"}
    for alone in (shared, old):
        assert leaves.alone(alone) and leaves.may_run_beside(alone, [])
        assert not leaves.may_run_beside(alone, [a]) and not leaves.may_run_beside(a, [alone])


def test_done_when_names_a_test_file_not_the_code():
    found = leaves.problems(leaf(done_when=["calc.py::test_add", "tests/test_calc.py::test_sub"]))
    assert len(found) == 1 and found[0].startswith("fix done_when: calc.py::test_add names a test in a file that is no")
