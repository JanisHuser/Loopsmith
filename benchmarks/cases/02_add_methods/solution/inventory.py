from dataclasses import dataclass


@dataclass
class Item:
    name: str
    quantity: int
    price: float


class Inventory:
    """What is in stock, by name."""

    def __init__(self) -> None:
        self._items: dict[str, Item] = {}

    def add(self, name: str, quantity: int, price: float) -> Item:
        """Put an item in stock; the same name again adds to its quantity and sets the new price."""
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        item = self._items.get(name)
        if item is None:
            item = self._items[name] = Item(name, 0, price)
        item.quantity += quantity
        item.price = price
        return item

    def remove(self, name: str, quantity: int) -> None:
        """Take some of an item out; an item that reaches zero is gone."""
        item = self._items.get(name)
        if item is None or item.quantity < quantity:
            raise ValueError(f"not enough {name}")
        item.quantity -= quantity
        if item.quantity == 0:
            del self._items[name]

    def get(self, name: str) -> Item | None:
        return self._items.get(name)

    def total_value(self) -> float:
        """The sum of quantity * price over all items, rounded to 2 decimals."""
        return round(sum(item.quantity * item.price for item in self._items.values()), 2)

    def low_stock(self, threshold: int) -> list[str]:
        """The names of the items whose quantity is below the threshold, in alphabetical order."""
        return sorted(item.name for item in self._items.values() if item.quantity < threshold)
