TKT-1: Export the items

Add the route `GET /items/export` to app.py: it answers 200 and the items as CSV text, a first line
`id,name,grams` and one line per item in the order of their ids, the lines joined with a newline.

DONE WHEN this unit test passes:
- tests/test_app.py::test_export
