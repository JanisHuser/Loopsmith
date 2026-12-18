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
