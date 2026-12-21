Add two methods to `Inventory` in inventory.py:

- `total_value() -> float`: the sum of quantity * price over all items, rounded to 2 decimals.
- `low_stock(threshold: int) -> list[str]`: the names of the items whose quantity is below the threshold,
  in alphabetical order.

Their tests are in tests/test_inventory.py and fail now.
