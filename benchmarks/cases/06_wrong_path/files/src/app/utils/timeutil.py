"""Cooking times as people write them."""


def format_minutes(minutes: int) -> str:
    """90 -> '1 h 30 min', 45 -> '45 min', 120 -> '2 h'."""
    if minutes < 0:
        raise ValueError("minutes must not be negative")
    hours, rest = divmod(minutes, 60)
    parts = ([f"{hours} h"] if hours else []) + ([f"{rest} min"] if rest or not hours else [])
    return " ".join(parts)
