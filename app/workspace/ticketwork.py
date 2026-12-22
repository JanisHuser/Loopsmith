"""What one ticket changed, over all its runs, and taking it back (plain git, no LLM).

A ticket is worked on in several runs, each committed as "TKT-n: <title>" (app/loop/build.py). Every run starts from
what the last one left, so a mistake of an earlier run looks like code that was always there. The commits tell them
apart: the ticket started at the parent of its first one.
"""
import difflib
import re
import subprocess
from pathlib import Path

from . import branches, treeguard
from .shell import PROTECTED

_TICKET = re.compile(r"(TKT-\d+): ")


def _git(ws: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True, errors="replace")
    return r.stdout if r.returncode == 0 else ""


def start(ws: Path, tid: str) -> str:
    """The commit the ticket started from: HEAD before its first run is committed, '' without a repository."""
    rows = (ln.split(" ", 1) for ln in _git(ws, "log", "--first-parent", "--format=%H %s").splitlines())
    own = [sha for sha, subject in rows if subject.startswith(f"{tid}: ")]
    return _git(ws, "rev-parse", "--verify", "-q", f"{own[-1]}^").strip() if own else branches.head(ws)


def files(ws: Path, tids: set[str]) -> set[str]:
    """The files the tickets' own commits ("TKT-n: ...") changed, over the whole history, merges of other branches
    included. Loopsmith's own are left out."""
    if not tids:
        return set()
    out: set[str] = set()
    for entry in _git(ws, "log", "--no-renames", "--name-only", "--format=%x01%s").split("\x01"):
        subject, _, names = entry.partition("\n")
        if (m := _TICKET.match(subject)) and m.group(1) in tids:
            out.update(n for n in names.splitlines() if n and n != PROTECTED and not n.startswith(PROTECTED + "/"))
    return out


def changed(ws: Path, base: str) -> list[str]:
    """The files that differ from `base` now, one line each: "M app/x.py (+12 -3)". Loopsmith's own are left out."""
    now = treeguard.snapshot(ws)
    if not base or not now:
        return []
    out = []
    for c in treeguard.changes(ws, f"{base}^{{tree}}", now):
        counts = _git(ws, "diff", "--numstat", "--no-renames", base, now, "--", c.path).split("\t")
        out.append(f"{c.kind} {c.path}" + (f" (+{counts[0]} -{counts[1]})" if len(counts) > 2 else ""))
    return out


def others(ws: Path, base: str, tid: str, path: str) -> list[str]:
    """The other tickets that changed `path` since `base`: going back to it would take their work along."""
    subjects = _git(ws, "log", "--format=%s", f"{base}..HEAD", "--", path).splitlines()
    return sorted({m.group(1) for s in subjects if (m := _TICKET.match(s))} - {tid})


def undo(ws: Path, tid: str, base: str, path: str) -> str:
    """Put `path` back as it was before the ticket (a file it made goes). Returns what was done, or an error."""
    if not base or path == PROTECTED or path.startswith(PROTECTED + "/"):
        return f"error: {path} cannot be put back; change it with edit_file"
    if also := others(ws, base, tid, path):
        return (f"error: {', '.join(also)} changed {path} too since your ticket started. Take back only your part, "
                f"with edit_file; `git diff {base[:10]} -- {path}` shows all of it")
    before, full = treeguard.read(ws, base, path), ws / path
    if before is None and not full.exists():
        return f"error: {path} exists neither now nor before your ticket"
    if before is not None and full.is_file() and full.read_text(errors="replace") == before:
        return f"{path} is already as it was before your ticket"
    treeguard.restore(ws, base, {path})
    return f"{path}: " + ("removed, it did not exist before your ticket" if before is None else
                          "back as it was before your ticket")


def lost(ws: Path, base: str, path: str) -> int:
    """How many lines of `path` the ticket added or changed since it started: what undo() takes away. 0 when that
    cannot be told (no start, no such file)."""
    full = ws / path
    if not base or not full.is_file():
        return 0
    before = (treeguard.read(ws, base, path) or "").splitlines()
    now = full.read_text(errors="replace").splitlines()
    return sum(1 for row in difflib.unified_diff(before, now, lineterm="", n=0)
               if row[:1] in "+-" and not row.startswith(("+++", "---")))

