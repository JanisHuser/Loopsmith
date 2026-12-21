import pytest

from inventory import Inventory


def stocked() -> Inventory:
    inv = Inventory()
    inv.add("salt", 3, 0.99)
    inv.add("flour", 10, 1.25)
    inv.add("butter", 1, 2.49)
    return inv


def test_add_and_remove():
    inv = stocked()
    inv.remove("salt", 3)
    assert inv.get("salt") is None
    with pytest.raises(ValueError):
        inv.remove("flour", 11)


def test_total_value():
    assert stocked().total_value() == 17.96


def test_low_stock():
    assert stocked().low_stock(5) == ["butter", "salt"]


def test_edges():
    assert Inventory().total_value() == 0
    assert Inventory().low_stock(5) == []
    assert stocked().low_stock(3) == ["butter"]
