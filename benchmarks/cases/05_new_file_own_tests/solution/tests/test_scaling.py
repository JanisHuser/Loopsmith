import pytest

from recipes.scaling import scale


def test_scale_doubles():
    assert scale([{"name": "flour", "amount": 125.5, "unit": "g"}], 2) == [
        {"name": "flour", "amount": 251.0, "unit": "g"}]


def test_scale_rejects_zero():
    with pytest.raises(ValueError):
        scale([], 0)
