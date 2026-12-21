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


def test_the_rest_is_as_it_was():
    import converter
    assert converter.grams_to_ounces(None) is None
    assert converter.miles_to_kilometers(None) is None
    assert convert(3, "cup", "ml") == 709.764711
    assert convert(10, "kn", "km/h") == 18.52
    assert len(converter._TABLE) == 30
