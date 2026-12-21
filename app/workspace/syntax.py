"""Whether files still parse: a cheap check of files an agent rewrote as a whole (a merge's resolved conflicts),
before the code goes on. Only parses, never runs anything: Python with ast, JSON with json. Other files pass."""
import ast
import json
import re
from pathlib import Path


def _python(text: str, name: str) -> str:
    try:
        ast.parse(text, filename=name)
    except SyntaxError as e:
        return f"line {e.lineno}: {e.msg}"
    except ValueError as e:  # a null byte in the source
        return str(e)
    return ""


def _json(text: str, name: str) -> str:
    try:
        json.loads(text)
    except ValueError as e:
        return str(e)
    return ""


CHECKS = {".py": _python, ".json": _json}
_LINE = re.compile(r"^line (\d+)\b")


def problem(text: str, name: str) -> tuple[str, int]:
    """(what is wrong, the line it is at or 0) when `text`, the content of the file `name`, does not parse;
    ("", 0) when it does, or is of a kind that is not checked."""
    check = CHECKS.get(Path(name).suffix)
    why = check(text, name) if check else ""
    at = _LINE.match(why)
    return why, int(at.group(1)) if at else 0


def errors(ws: Path, files: list[str]) -> dict[str, str]:
    """{file: what is wrong} for those of `files` (workspace-relative) that do not parse. Deleted files pass."""
    out = {}
    for f in files:
        check = CHECKS.get(Path(f).suffix)
        path = ws / f
        if check is None or not path.is_file():
            continue
        try:
            problem = check(path.read_text(encoding="utf-8"), f)
        except (OSError, UnicodeDecodeError) as e:
            problem = f"cannot be read: {e}"
        if problem:
            out[f] = problem
    return out


def text(found: dict[str, str]) -> str:
    return "\n".join(f"- {f}: {why}" for f, why in found.items())
