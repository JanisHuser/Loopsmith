def scale(ingredients: list[dict], factor: float) -> list[dict]:
    """The ingredients for `factor` times the recipe: a new list of new dicts, every "amount" multiplied by
    factor and rounded to 2 decimals. A factor of 0 or below raises ValueError."""
    if factor <= 0:
        raise ValueError("factor must be above 0")
    return [{**item, "amount": round(item["amount"] * factor, 2)} for item in ingredients]
