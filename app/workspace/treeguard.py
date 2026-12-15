"""What a shell command really changed in a workspace, and how to undo it (plain git, no LLM).

Judging a command by its text never works (`sed -i`, a Python one-liner, a script of the project), so the files are
compared instead: snapshot() stores the working tree as a git tree object, through an index of its own (the real
index, HEAD and the branch stay untouched), changes() compares two of them, restore() puts files back.

Only for agents that have their workspace to themselves (ToolBox(guard=True)): a chat beside a running job would
undo the job's work. Files git ignores are not seen. Neither are Loopsmith's own (.loopsmith/) and the user's notes
and mockups, which chats may write to the same checkout at any time.
"""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .shell import IGNORE_DIRS, PROTECTED

PATHS = [".", *(f":(exclude){d}" for d in (PROTECTED, "docs/notes", "docs/mockups")),
         *(f":(exclude,glob)**/{d}/**" for d in sorted(IGNORE_DIRS - {".git"}))]

# Files a running app or a test run rewrites, even where a project commits them: no change of the code.
DATA = ("*.db", "*.db-*", "*.sqlite", "*.sqlite-*", "*.sqlite3", "*.sqlite3-*", "*.log", ".coverage")
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git knows it in every repository


@dataclass(frozen=True)
class Change:
    kind: str  # A added, M modified, D deleted, R renamed (and perhaps modified)
    path: str
    old: str = ""  # R: the path it had

    @property
    def paths(self) -> set[str]:
        return {self.path, self.old} - {""}


def _git(ws: Path, *args: str, env: dict[str, str] | None = None) -> bytes | None:
    r = subprocess.run(["git", *args], cwd=ws, capture_output=True, env={**os.environ, **(env or {})})
    return r.stdout if r.returncode == 0 else None


def snapshot(ws: Path) -> str:
    """The working tree as a git tree id; '' when the workspace is no git repository of its own (no guard then)."""
    if not (ws / ".git").exists():
        return ""
    where = _git(ws, "rev-parse", "--git-path", "index")
    if where is None:
        return ""
    with tempfile.TemporaryDirectory(prefix="loopsmith-index-") as tmp:
        index = Path(tmp) / "index"
        real = ws / where.decode().strip()
        if real.exists():  # starting from it, git hashes only what changed
            shutil.copyfile(real, index)
        env = {"GIT_INDEX_FILE": str(index)}
        if _git(ws, "add", "-A", "--", *PATHS, env=env) is None:
            return ""
        return (_git(ws, "write-tree", env=env) or b"").decode().strip()


def changes(ws: Path, before: str, after: str) -> list[Change]:
    """The files that differ between two snapshots; a moved file is one change (R)."""
    if not before or not after or before == after:
        return []
    out = _git(ws, "diff-tree", "-r", "-M", "--name-status", "-z", before, after, "--", *PATHS) or b""
    fields = iter(out.decode(errors="surrogateescape").split("\0"))
    found = []
    for status in fields:
        if not status:
            continue
        first = next(fields)
        found.append(Change("R", next(fields), first) if status[0] == "R" else
                     Change(status[0] if status[0] in "AD" else "M", first))
    return found


def code_state(ws: Path, paths: Iterable[str] = ()) -> str:
    """A fingerprint of the code as it is now, the same in every clone; '' when it cannot be told. Not part of it:
    what PATHS leaves out (Loopsmith's bookkeeping is committed all the time) and the data files of a run. `paths`
    narrows it to those files (a requirement's own code): a file of them that is gone changes it too."""
    tree = snapshot(ws)
    if not tree:
        return ""
    only = sorted(set(paths))
    files = _git(ws, "diff-tree", "-r", "--no-renames", "--raw", "--no-abbrev", "-z", EMPTY_TREE, tree, "--",
                 *(f":(literal){p}" for p in only), *(PATHS[1:] if only else PATHS),
                 *(f":(exclude,glob)**/{d}" for d in DATA))
    if files is None or not (files or only):
        return ""
    return hashlib.sha256("\0".join([*only, ""]).encode() + files).hexdigest()


def read(ws: Path, tree: str, path: str) -> str | None:
    """A file's text in a snapshot, None when it is not in it."""
    out = _git(ws, "cat-file", "blob", f"{tree}:{path}") if tree else None
    return None if out is None else out.decode(errors="replace")


def restore(ws: Path, tree: str, paths: set[str]) -> None:
    """Put `paths` back as they are in the snapshot: files it does not have are removed."""
    for path in sorted(paths):
        if _git(ws, "cat-file", "-e", f"{tree}:{path}") is None:
            (ws / path).unlink(missing_ok=True)
        else:
            _git(ws, "--literal-pathspecs", "restore", f"--source={tree}", "--worktree", "--", path)


def lost_share(original: str, now: str) -> float:
    """The share of the words of `original` that are gone. Words, not lines: a formatter changes most lines of a
    file but keeps its words."""
    words = Counter(re.findall(r"\w+", original))
    return sum((words - Counter(re.findall(r"\w+", now))).values()) / max(1, sum(words.values()))


# Loopsmith's own folder: what it keeps at the top level. Commands may read it, but what they add there is no part of
# the project: copies of plan.json left by one worker sent the next one, and QA, looking for a fault that was gone.
KEPT = {"requirements.json", "REQUIREMENTS.md", "tickets.json", "DECISIONS.md", "CONCEPT.md", "plan.json",
        "CONTRACT.md", "guidance.json", "REPORT.md"}
PLAN = "plan.json"


def own_folder(ws: Path) -> tuple[set[str], str]:
    """The files at the top level of .loopsmith/, and its copy of the plan."""
    d = ws / PROTECTED
    plan = d / PLAN
    return ({f.name for f in d.iterdir() if f.is_file()} if d.is_dir() else set(),
            plan.read_text(errors="replace") if plan.is_file() else "")


def tidy_own_folder(ws: Path, before: tuple[set[str], str], command: str) -> list[str]:
    """Undo what `command` did there since `before`: files it added go, an edited plan.json is put back (only when the
    command names it: Loopsmith writes it too). Returns the names."""
    names, plan = own_folder(ws)
    added = sorted(names - before[0] - KEPT)
    for name in added:
        (ws / PROTECTED / name).unlink(missing_ok=True)
    if before[1] and plan != before[1] and PLAN in command:
        (ws / PROTECTED / PLAN).write_text(before[1])
        added.append(PLAN)
    return added
