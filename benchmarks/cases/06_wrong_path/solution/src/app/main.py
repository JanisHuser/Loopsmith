from src.app.utils.timeutil import format_minutes


def describe(title: str, minutes: int) -> str:
    return f"{title} ({format_minutes(minutes)})"
