"""Where the plan's directories are in the repository.

A plan lays the code out under a top-level directory (`app/`); the workers of the first features may have built it
one level down (`src/app/`, because the run command became `uvicorn src.app.main:app`). Tickets written from the plan
then name files in a directory that holds nothing, and a worker who trusts them starts a second app beside the real
one. moved() finds such a directory; path() and text() say where it is.
"""
import re
from collections.abc import Iterable
from pathlib import Path

from .shell import IGNORE_DIRS

NOT_CODE = IGNORE_DIRS | {"tests", "test", "docs"}  # never a home of the app's code, and never moved themselves


def _holds_files(d: Path) -> bool:
    """Whether anything but placeholders (.gitkeep) is in `d`."""
    if not d.is_dir():
        return False
    for x in d.iterdir():
        if x.name.startswith(".") or x.name in IGNORE_DIRS:
            continue
        if x.is_file() or _holds_files(x):
            return True
    return False


def moved(ws: Path, files: Iterable[str]) -> dict[str, str]:
    """The top-level directories `files` name that hold nothing in `ws` while exactly one directory below the top
    level has the same name and holds files: {"app": "src/app"}."""
    out: dict[str, str] = {}
    if not ws.is_dir():
        return out
    for top in dict.fromkeys(f.split("/", 1)[0] for f in files if "/" in f):
        if not top or top.startswith(".") or top in NOT_CODE or _holds_files(ws / top):
            continue
        homes = [d.name for d in sorted(ws.iterdir())
                 if d.is_dir() and not d.name.startswith(".") and d.name not in NOT_CODE and _holds_files(d / top)]
        if len(homes) == 1:
            out[top] = f"{homes[0]}/{top}"
    return out


def path(rel: str, where: dict[str, str]) -> str:
    """The file `rel` where its directory really is."""
    top, _, rest = rel.partition("/")
    return f"{where[top]}/{rest}" if rest and top in where else rel


def text(s: str, where: dict[str, str]) -> str:
    """`s` with every path into a moved directory pointing to where it is (a path that is there already stays)."""
    for top, home in where.items():
        s = re.sub(rf"(?<![\w./-]){re.escape(top)}/(?=[\w.*])", f"{home}/", s)
    return s
