import re


def slugify(text: str) -> str:
    """Lower-case words joined by single dashes: 'Hello,  World!' -> 'hello-world'."""
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    return text.strip("-")


def initials(name: str) -> str:
    """The first letter of every word, in capitals: 'ada lovelace' -> 'AL'."""
    return "".join(word[0].upper() for word in name.split())
