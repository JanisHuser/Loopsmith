"""Question cards: what the assistant asks with ask_user, and the user's answers (pure functions, no I/O).

The assistant writes its questions as plain text, one per line, with the kind of input in brackets:

    Floats or integers only? [one: Integers only | Floats too]
    Which other operations? [many: Multiply | Divide | Power]
    What should the command be called? [text]

  one   radio buttons, one choice      many   checkboxes, any number      text   a free-text input (default)

A JSON list of {"question", "type", "options"} works too (local models get either right more often than nested
tool-call arrays). The chat shows the questions as a card and stays blocked until the user answers it
(app/chat/sessions.py). Choice questions also take a free-text "Other" answer.
"""
import json
import re
from typing import Any

KINDS = ("one", "many", "text")
_ALIASES = {"one": "one", "single": "one", "radio": "one", "choice": "one", "select": "one",
            "many": "many", "multi": "many", "multiple": "many", "checkbox": "many", "checkboxes": "many",
            "text": "text", "input": "text", "free": "text", "string": "text"}
MAX_QUESTIONS, MAX_OPTIONS = 6, 12
_LINE = re.compile(r"^\s*(?:[-*•]|\d+[.)])?\s*(?P<q>.*?)\s*(?:\[(?P<kind>[a-zA-Z ]+)\s*(?::(?P<opts>[^\]]*))?\])?\s*$")


def _options(raw: Any) -> list[str]:
    items = raw if isinstance(raw, list) else re.split(r"\s*[|;]\s*|\n", str(raw or ""))
    out = list(dict.fromkeys(str(x).strip() for x in items if str(x).strip()))
    return [o[:200] for o in out[:MAX_OPTIONS]]


def _question(text: str, kind: str, options: Any, n: int) -> dict:
    text = str(text or "").strip()
    if not text:
        raise ValueError(f"question {n} has no text")
    k = _ALIASES.get(str(kind or "text").strip().lower())
    if k is None:
        raise ValueError(f"question {n}: unknown input kind {kind!r}; use one of {', '.join(KINDS)}")
    opts = _options(options) if k != "text" else []
    if k != "text" and len(opts) < 2:
        raise ValueError(f"question {n} ({text[:60]}) is a {k} choice but has fewer than 2 options")
    return {"id": f"q{n}", "text": text[:1000], "kind": k, "options": opts}


def _from_list(items: list) -> list[dict]:
    out: list[dict] = []
    for n, x in enumerate(items, 1):
        if isinstance(x, dict):
            out.append(_question(x.get("question") or x.get("text") or "", x.get("type") or x.get("kind") or "text",
                                 x.get("options"), n))
        else:
            out += _from_text(str(x), start=n)
    return out


def _from_text(raw: str, start: int = 1) -> list[dict]:
    out: list[dict] = []
    for line in str(raw).splitlines():
        m = _LINE.match(line)
        if not m or not m["q"]:
            continue
        out.append(_question(m["q"], m["kind"] or "text", m["opts"], start + len(out)))
    return out


def parse(raw: Any) -> list[dict]:
    """The questions of one ask_user call. ValueError (with a message for the model) when they are unusable."""
    if isinstance(raw, str) and raw.strip()[:1] in "[{":
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            pass
    if isinstance(raw, dict):
        raw = raw.get("questions") or [raw]
    items = _from_list(raw) if isinstance(raw, list) else _from_text(str(raw or ""))
    if not items:
        raise ValueError("no questions given")
    if len(items) > MAX_QUESTIONS:
        raise ValueError(f"at most {MAX_QUESTIONS} questions at a time")
    return [{**q, "id": f"q{n}"} for n, q in enumerate(items, 1)]


def _answer(q: dict, value: Any) -> str:
    if q["kind"] == "many":
        values = value if isinstance(value, list) else [value] if value else []
        return ", ".join(str(v).strip() for v in values if str(v).strip())
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value)
    return str(value or "").strip()


def answers(card: list[dict], given: dict[str, Any]) -> dict[str, str]:
    """Every question's answer as text ('' = not answered). ValueError when nothing at all is answered."""
    out = {q["id"]: _answer(q, given.get(q["id"]))[:4000] for q in card}
    if not any(out.values()):
        raise ValueError("answer at least one question, or skip the card")
    return out


def message(card: list[dict], given: dict[str, str] | None) -> str:
    """The user's reply as the assistant reads it. `given` None = the user skipped the card."""
    if given is None:
        return "I'd rather not answer these questions now; go on with what you know, and list what is still open."
    lines = ["My answers:"]
    for n, q in enumerate(card, 1):
        lines.append(f"{n}. {q['text']}\n   → {given.get(q['id']) or '(no answer)'}")
    return "\n".join(lines)
