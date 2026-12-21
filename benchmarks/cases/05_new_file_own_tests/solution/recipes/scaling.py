def scale(ingredients: list[dict], factor: float) -> list[dict]:
    """The ingredients for `factor` times the recipe."""
    if factor <= 0:
        raise ValueError("factor must be above 0")
    return [{**item, "amount": round(item["amount"] * factor, 2)} for item in ingredients]
