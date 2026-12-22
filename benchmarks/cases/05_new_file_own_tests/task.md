TKT-1: Scale a recipe's ingredients

INTERFACE:
recipes/scaling.py: scale(ingredients: list[dict], factor: float) -> list[dict]
An ingredient is {"name": str, "amount": float, "unit": str}. The result is a new list of new dicts: every
amount multiplied by factor and rounded to 2 decimals, names and units as they are. A factor of 0 or below
raises ValueError. The list that was given is not changed.

DONE WHEN these unit tests pass (write them first):
- tests/test_scaling.py::test_scale_doubles
- tests/test_scaling.py::test_scale_rejects_zero

ITS FILES:
--- recipes/scaling.py (new file)
--- tests/test_scaling.py (new file)
