"""The contract lines of a function (no LLM): what it serves, calls and refuses, stated in comment lines directly
above it. One parser for every language: it needs the rows of a file, the line a function starts on and the mark a
line comment begins with, and nothing else of the language.

    # @serves manage-recipes/create-a-recipe
    # @calls RecipeService.create_recipe
    # @refuses 400 when the name is empty
    @router.post("/")
    async def create_recipe(recipe: Recipe) -> Recipe:

The lines stand above the function's decorators, with no blank line in between; ordinary comments may stand among
them. Where a function starts, and whether its body is empty, is the language's to say (Python: stubs.py).

Reading is all this module does. Holding a body to its lines while its tests run is contractwatch.py.
"""
import re
from dataclasses import dataclass

SERVES, CALLS, REFUSES = "serves", "calls", "refuses"
TAGS = (SERVES, CALLS, REFUSES)
MARKS = {".py": "#", ".pyi": "#", ".rb": "#", ".sh": "#", ".ts": "//", ".tsx": "//", ".js": "//", ".jsx": "//",
         ".mjs": "//", ".go": "//", ".rs": "//", ".java": "//", ".kt": "//", ".cs": "//", ".swift": "//",
         ".c": "//", ".h": "//", ".cpp": "//"}
_WHAT = re.compile(r"^(?:[A-Za-z_][\w.]*|[1-5]\d\d)$")  # the name of an exception, or an HTTP status
_SAYS = "say it as `@refuses <an exception's name or a status> when <the case>`"


@dataclass(frozen=True)
class Refusal:
    what: str  # "ValueError", "400"
    when: str


@dataclass(frozen=True)
class Contract:
    serves: tuple[str, ...] = ()  # the requirements it serves, <story>/<name>
    calls: tuple[str, ...] = ()  # the project's functions its body will call, as written
    refuses: tuple[Refusal, ...] = ()
    first: int = 0  # the line (from 1) its comment block starts on, 0 when it has no contract line
    problems: tuple[str, ...] = ()  # lines that are no contract, each with what to write instead

    def __bool__(self) -> bool:
        return bool(self.first)

    def refused(self) -> set[str]:
        return {r.what for r in self.refuses}


def mark_of(file: str) -> str:
    """The mark a line comment begins with in this file, '' for a language that is not known."""
    return next((mark for end, mark in MARKS.items() if file.endswith(end)), "")


def _tag(row: str, mark: str) -> tuple[str, str] | None:
    """(tag, the rest of the line) of a comment line that starts with `@word`, None for any other line."""
    text = row.strip()
    if not mark or not text.startswith(mark):
        return None
    m = re.match(r"@(\w+)\b\s*(.*)$", text[len(mark):].strip())
    return (m.group(1), m.group(2).strip()) if m else None


def _names(rest: str) -> list[str]:
    return [x.strip(" `()") for x in re.split(r"[,\s]+", rest) if x.strip(" `()")]


def _requirement(name: str) -> str:
    """A requirement as <story>/<name>, however its file was named."""
    return re.sub(r"^(\./)?docs/requirements/|\.md$", "", name)


def _refusal(rest: str) -> Refusal | str:
    what, sep, when = rest.partition(" when ")
    what = what.strip(" `")
    if not sep or not when.strip():
        return f"`@refuses {rest}` does not say when: {_SAYS}"
    if not _WHAT.match(what):
        return f"`@refuses {rest}` names neither an exception nor a status: {_SAYS}"
    return Refusal(what, when.strip())


def above(rows: list[str], line: int, mark: str) -> Contract:
    """The contract of the function that starts on `line` (from 1, its first decorator when it has any): the comment
    lines directly above it."""
    top = line - 1  # index of the function's first row
    while top > 0 and rows[top - 1].strip().startswith(mark) and mark:
        top -= 1
    serves: list[str] = []
    calls: list[str] = []
    refuses: list[Refusal] = []
    problems: list[str] = []
    tagged = False
    for row in rows[top:line - 1]:
        found = _tag(row, mark)
        if found is None:
            continue
        tag, rest = found
        tagged = True
        if tag == SERVES:
            serves += [_requirement(n) for n in _names(rest)]
        elif tag == CALLS:
            calls += _names(rest)
        elif tag == REFUSES:
            got = _refusal(rest)
            if isinstance(got, Refusal):
                refuses.append(got)
            else:
                problems.append(got)
        else:
            problems.append(f"`@{tag}` is no contract line: there are `@serves`, `@calls` and `@refuses`. Say "
                            f"anything else in the docstring")
    if not tagged:
        return Contract()
    return Contract(tuple(dict.fromkeys(serves)), tuple(dict.fromkeys(calls)), tuple(dict.fromkeys(refuses)),
                    top + 1, tuple(problems))


def detached(rows: list[str], mark: str, starts: set[int]) -> list[tuple[int, str]]:
    """The contract lines that belong to no function, each (its line from 1, its text): `starts` are the lines the
    functions of the file start on. A line belongs to the function its comment block ends at."""
    out = []
    for i, row in enumerate(rows):
        found = _tag(row, mark)
        if found is None or found[0] not in TAGS:
            continue
        end = i
        while end < len(rows) and rows[end].strip().startswith(mark):
            end += 1
        if end + 1 not in starts:
            out.append((i + 1, row.strip()))
    return out
