"""Routes of a web app that are never reached: declared after a route that matches the same URL. FastAPI and
Starlette ask the routes in the order they were declared and the first match answers, so `/recipes/import` after
`/recipes/{recipe_id}` runs the function of the latter with recipe_id = "import". Reads the decorators of a Python
file in their order; runs nothing.

The recipe manager's main.py declared GET /api/v1/recipes/{recipe_id} first. Four tickets were to serve a page at
GET /api/v1/recipes/import: each added the route below it, each test got a 500 ("database connection not
available", from the function that looks a recipe up), three of them were FAILED for the user, and the supervisor's
diagnosis called the database error unrelated.
"""
import re
from dataclasses import dataclass
from pathlib import Path

METHODS = ("get", "post", "put", "delete", "patch")
_ROUTE = re.compile(rf"""^[ \t]*@(\w+)\.({'|'.join(METHODS)})\(\s*(?:path\s*=\s*)?["']([^"']*)["']""", re.M)
_PARAM = re.compile(r"^\{(\w+)(?::(\w+))?\}$")
MAX_BYTES = 400_000  # a longer file is no hand-written module


@dataclass(frozen=True)
class Shadow:
    """Route `method path` (declared at `line`) is never reached: `by` (at `by_line`) takes its URL, with `value`
    as its parameter `param`."""
    method: str
    path: str
    line: int
    by: str
    by_line: int
    param: str
    value: str


def declared(text: str) -> list[tuple[str, str, str, int]]:
    """The routes of a module in the order they are declared: (the app or router they are on, METHOD, path, line)."""
    return [(m[1], m[2].upper(), m[3], text.count("\n", 0, m.start()) + 1) for m in _ROUTE.finditer(text)]


def _takes(earlier: str, later: str) -> tuple[str, str] | None:
    """(parameter, the value it gets) when the route path `earlier` matches every URL of `later`: the same number of
    parts, each the same text or a parameter of `earlier`. None when it does not, when the paths are the same, or
    when a parameter of `earlier` has a converter ({id:int}, {rest:path}): what that matches is not read here."""
    a, b = earlier.strip("/").split("/"), later.strip("/").split("/")
    if len(a) != len(b):
        return None
    hit: tuple[str, str] | None = None
    for x, y in zip(a, b, strict=True):
        param = _PARAM.match(x)
        if param is None:
            if x != y:
                return None
        elif param[2] not in (None, "str"):
            return None
        elif hit is None and not _PARAM.match(y):
            hit = (param[1], y)
    return hit


def shadowed(text: str) -> list[Shadow]:
    """The routes of a module that an earlier route of the same app or router and method takes the URL of."""
    out: list[Shadow] = []
    seen: list[tuple[str, str, str, int]] = []
    for owner, method, path, line in declared(text):
        for o, m, p, at in seen:
            if (o, m) == (owner, method) and (hit := _takes(p, path)):
                out.append(Shadow(method, path, line, p, at, *hit))
                break
        seen.append((owner, method, path, line))
    return out


def added(before: str, after: str) -> list[Shadow]:
    """The routes never reached in `after` that were not in `before` already: what a write did."""
    old = {(s.method, s.path) for s in shadowed(before)}
    return [s for s in shadowed(after) if (s.method, s.path) not in old]


def in_files(ws: Path, files: list[str]) -> list[tuple[str, Shadow]]:
    """(file, route) for every route never reached in the Python files among `files` (workspace-relative)."""
    out: list[tuple[str, Shadow]] = []
    for f in files:
        path = ws / f
        if not f.endswith(".py") or not path.is_file() or path.stat().st_size > MAX_BYTES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        out += [(f, s) for s in shadowed(text)]
    return out


def note(rel: str, s: Shadow) -> str:
    """What a worker is told about a route that is never reached, with what to do."""
    return (f"{rel}:{s.line}: {s.method} {s.path} is never reached. {s.method} {s.by} (line {s.by_line}) is declared "
            f"before it and matches the same URL, with {s.param} = \"{s.value}\": the first route that matches "
            f"answers, so a request for {s.path} runs that other function, and what a test of {s.path} gets (a 404, "
            f"422 or 500) comes from there. Move the whole {s.path} route, its decorator and its function, above "
            f"line {s.by_line}.")
