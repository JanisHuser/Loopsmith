TKT-1: Read a cooking time

Add `parse_duration(text: str) -> int`: the minutes in a text like "1 h 30 min" (90), "45 min" (45) or "2 h"
(120). A text it cannot read raises ValueError.

DONE WHEN this unit test passes:
- tests/test_timeutil.py::test_parse_duration

ITS FILES:
--- utils/time_utils.py (new file)
