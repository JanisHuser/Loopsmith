import pytest

from converter import convert


def test_known_conversions():
    assert convert(1, "m", "ft") == 3.28084
    assert convert(2, "kg", "lb") == 4.409246
    assert convert(5, "km", "km") == 5


def test_unknown_conversion_raises():
    with pytest.raises(ValueError, match="cannot convert m to kg"):
        convert(1, "m", "kg")


def test_grams_and_ounces():
    assert convert(100, "g", "oz") == pytest.approx(3.527396)
    assert convert(2, "oz", "g") == pytest.approx(56.699046)
