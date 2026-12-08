"""Commit messages for the work Loopsmith's agents do (plain text, no LLM).

A worker's commit reads like one a person would write:

    TKT-3: Add the login form

    Adds a LoginForm component and wires it into the app shell.
    Validation errors show next to the fields.

    Tests: 12 passed
    Agent: builder:TKT-3

The subject names the ticket (or task, or fix); the body is the worker's finish summary.
"""
import re
import textwrap

SUBJECT_MAX = 72
BODY_MAX_LINES = 15
WIDTH = 72


def subject(text: str) -> str:
    """One line of at most SUBJECT_MAX characters, without a trailing period."""
    line = re.sub(r"\s+", " ", (text or "").strip()).rstrip(".")
    return line if len(line) <= SUBJECT_MAX else line[:SUBJECT_MAX - 3].rstrip() + "..."


def _wrap(text: str) -> list[str]:
    """Wrap each line of `text` at WIDTH, keeping list markers and blank lines, dropping markdown headings' #."""
    out: list[str] = []
    for raw in (text or "").strip().splitlines():
        line = re.sub(r"^#+\s*", "", raw.rstrip())
        if not line.strip():
            if out and out[-1]:
                out.append("")
            continue
        marker = re.match(r"\s*([-*]|\d+[.)])\s+", line)
        indent = " " * len(marker.group(0)) if marker else ""
        out.extend(textwrap.wrap(line, WIDTH, subsequent_indent=indent, break_long_words=False,
                                 break_on_hyphens=False) or [""])
    return out


def message(title: str, summary: str = "", tests: str = "", agent: str = "") -> str:
    """'<title>' as the subject, then the summary (at most BODY_MAX_LINES lines) and short trailers."""
    body = _wrap(summary)
    first = subject(summary.splitlines()[0]) if summary.strip() else ""
    if body and first and first.lower() == subject(title).lower():
        body = body[1:]  # the summary only repeats the subject
        while body and not body[0]:
            body = body[1:]
    if len(body) > BODY_MAX_LINES:
        body = [*body[:BODY_MAX_LINES], "[...]"]
    trailers = [f"Tests: {subject(tests)}"] if tests.strip() else []
    trailers += [f"Agent: {agent}"] if agent else []
    parts = [subject(title) or "Update", "\n".join(body).strip(), "\n".join(trailers)]
    return "\n\n".join(p for p in parts if p)
