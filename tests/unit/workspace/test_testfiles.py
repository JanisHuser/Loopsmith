from app.workspace import testfiles


def test_which_files_are_unit_tests():
    for rel in ("tests/unit/test_vendor.py", "app/vendor_test.py", "src/a.test.ts", "web/b.spec.jsx",
                "tests/helpers.py", "__tests__/x.js", "pkg/x_test.go", "src/FooTest.java"):
        assert testfiles.is_test_file(rel), rel
    for rel in ("app/vendor.py", "tests/conftest.py", "tests/__init__.py", ".loopsmith/acceptance/test_req.py",
                "tests/data.json", ""):
        assert not testfiles.is_test_file(rel), rel


def test_two_files_test_the_same_code_when_they_import_the_same_project_module():
    a = "import pytest\nfrom unittest.mock import Mock\nfrom app.services.vendor_service import VendorService\n"
    b = "from datetime import datetime\nfrom app.services.vendor_service import VendorService\nimport json\n"
    c = "import pytest\nfrom app.services.recipe_service import RecipeService\n"
    assert testfiles.shared_subject(a, b) == {"app.services.vendor_service"}
    assert testfiles.shared_subject(a, c) == set()  # pytest alone says nothing
    js1 = "import { render } from '@testing-library/react';\nimport Cart from '../src/Cart';\n"
    js2 = "const Cart = require('../src/Cart');\nconst assert = require('assert');\n"
    assert testfiles.shared_subject(js1, js2) == {"../src/Cart"}
