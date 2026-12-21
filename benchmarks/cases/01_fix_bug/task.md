The test tests/test_textutil.py::test_slugify_collapses fails.

Fix `slugify` in textutil.py: every run of characters that are not letters or digits becomes ONE dash, and the
result has no dash at its start or its end.
