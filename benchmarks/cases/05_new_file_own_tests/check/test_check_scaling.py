import re
from pathlib import Path

import pytest

from recipes.scaling import scale


def test_its_own_tests_are_there():
    own = (Path(__file__).parent / "test_scaling.py").read_text()
    assert re.search(r"^def test_scale_doubles\(", own, re.M)
    assert re.search(r"^def test_scale_rejects_zero\(", own, re.M)


def test_scale():
    given = [{"name": "flour", "amount": 125.0, "unit": "g"}, {"name": "milk", "amount": 0.333, "unit": "l"}]
    out = scale(given, 1.5)
    assert out == [{"name": "flour", "amount": 187.5, "unit": "g"}, {"name": "milk", "amount": 0.5, "unit": "l"}]
    assert given[0]["amount"] == 125.0 and out[0] is not given[0]


@pytest.mark.parametrize("factor", [0, -1])
def test_scale_rejects(factor):
    with pytest.raises(ValueError):
        scale([{"name": "salt", "amount": 1.0, "unit": "tsp"}], factor)
