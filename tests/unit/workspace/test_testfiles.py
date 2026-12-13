from app.workspace import testfiles


def test_which_files_are_unit_tests():
    for rel in ("tests/unit/test_vendor.py", "app/vendor_test.py", "src/a.test.ts", "web/b.spec.jsx",
                "tests/helpers.py", "__tests__/x.js", "pkg/x_test.go", "src/FooTest.java"):
        assert testfiles.is_test_file(rel), rel
    for rel in ("app/vendor.py", "tests/conftest.py", "tests/__init__.py", ".loopsmith/acceptance/test_req.py",
                "tests/data.json", ""):
        assert not testfiles.is_test_file(rel), rel
