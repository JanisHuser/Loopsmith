"""Whether files still parse: a cheap check of files an agent rewrote as a whole (a merge's resolved conflicts),
before the code goes on. Only parses, never runs anything: Python with ast, JSON with json. Other files pass."""
import ast
import json
from pathlib import Path


def _python(text: str, name: str) -> str:
    try:
        ast.parse(text, filename=name)
    except SyntaxError as e:
        return f"line {e.lineno}: {e.msg}"
    return ""


def _json(text: str, name: str) -> str:
    try:
        json.loads(text)
    except ValueError as e:
        return str(e)
    return ""


CHECKS = {".py": _python, ".json": _json}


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
