"""Cooking times as people write them."""
import re



def format_minutes(minutes: int) -> str:
    """90 -> '1 h 30 min', 45 -> '45 min', 120 -> '2 h'."""
    if minutes < 0:
        raise ValueError("minutes must not be negative")
    hours, rest = divmod(minutes, 60)
    parts = ([f"{hours} h"] if hours else []) + ([f"{rest} min"] if rest or not hours else [])
    return " ".join(parts)


def parse_duration(text: str) -> int:
    """The minutes in '1 h 30 min' (90), '45 min' (45) or '2 h' (120); any other text raises ValueError."""
    match = re.fullmatch(r"(?:(\d+) h)?\s*(?:(\d+) min)?", text.strip())
    if not match or not text.strip():
        raise ValueError(f"not a duration: {text!r}")
    return int(match.group(1) or 0) * 60 + int(match.group(2) or 0)
