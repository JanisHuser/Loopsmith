import pytest

from src.app.utils import timeutil


def test_format_minutes():
    assert timeutil.format_minutes(90) == "1 h 30 min"
    assert timeutil.format_minutes(45) == "45 min"
    assert timeutil.format_minutes(120) == "2 h"


def test_parse_duration():
    assert timeutil.parse_duration("1 h 30 min") == 90
    assert timeutil.parse_duration("45 min") == 45
    assert timeutil.parse_duration("2 h") == 120
    with pytest.raises(ValueError):
        timeutil.parse_duration("soon")


def test_parse_duration_more():
    assert timeutil.parse_duration("90 min") == 90
    assert timeutil.parse_duration("10 h 5 min") == 605
    with pytest.raises(ValueError):
        timeutil.parse_duration("")
