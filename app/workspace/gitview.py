"""Read-only git browser for a project workspace: branches, history per branch, a commit's changes as diffs."""
import re
import subprocess
from pathlib import Path
from typing import Any

from .branches import DEV_BRANCH, PREFIX

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
MAX_FILE_PATCH = 200_000  # characters per file before the diff is cut
MAX_TOTAL_PATCH = 1_500_000  # characters per commit; later files are listed without a diff
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,200}$")
_SEP = "\x1f"


def _git(ws: Path, *args: str) -> str:
    r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=ws, capture_output=True, text=True,
                       errors="replace")
    if r.returncode != 0:
        raise ValueError(f"git {args[0]} failed: {r.stderr.strip()[-300:]}")
    return r.stdout


def resolve(ws: Path, ref: str) -> str:
    """Full hash of a branch name or commit hash; ValueError for anything else (no options, no revision syntax)."""
    if not _REF.match(ref or "") or ".." in ref:
        raise ValueError(f"not a branch or commit: {ref!r}")
    return _git(ws, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}").strip()


_KINDS = {"feature": 1, "sprint": 1, "ticket": 2, "iteration": 3}


def _branch_order(name: str) -> tuple:
    """development, then features (older: sprints), tickets and iterations (loopsmith-ai/<kind>-<n>/…, or the
    older <kind>-<n>), each newest first, then everything else by name."""
    if name == DEV_BRANCH:
        return (0, 0, "")
    m = re.fullmatch(rf"(?:{PREFIX}/)?(feature|sprint|ticket|iteration)-(\d+)(?:/.*)?", name)
    return (_KINDS[m.group(1)], -int(m.group(2)), "") if m else (4, 0, name)


def branches(ws: Path) -> list[dict]:
    out = _git(ws, "for-each-ref", f"--format=%(refname:short){_SEP}%(objectname:short){_SEP}%(HEAD)"
               f"{_SEP}%(committerdate:relative)", "refs/heads")
    rows: list[dict[str, Any]] = []
    for line in filter(None, out.splitlines()):
        name, sha, current, when = line.split(_SEP)
        rows.append({"name": name, "head": sha, "current": current == "*", "when": when})
    return sorted(rows, key=lambda r: _branch_order(r["name"]))


def _path(ws: Path, path: str) -> str:
    """A repository-relative file path for `git log -- <path>`; ValueError for anything outside the workspace."""
    full = (ws / path).resolve()
    if not path or path.startswith("-") or (full != ws.resolve() and ws.resolve() not in full.parents):
        raise ValueError(f"not a path in this repository: {path!r}")
    return str(full.relative_to(ws.resolve()))


def log(ws: Path, ref: str, n: int = 200, path: str = "") -> list[dict]:
    """Commits on `ref`, newest first; with `path` only those that touched that file (following renames).
    `t` is the commit time (unix seconds) for grouping by day."""
    fmt = _SEP.join(("%H", "%h", "%P", "%s", "%ar", "%D", "%ct", "%an"))
    extra = ["--follow", "--", _path(ws, path)] if path else ["--"]
    out = _git(ws, "log", "--topo-order", f"-{max(1, min(n, 1000))}", f"--format={fmt}", resolve(ws, ref), *extra)
    rows = []
    for line in out.splitlines():
        h, short, parents, subject, when, refs, stamp, who = (line.split(_SEP) + [""] * 8)[:8]
        rows.append({"hash": h, "short": short, "parents": parents.split(), "subject": subject, "when": when,
                     "t": int(stamp) if stamp.isdigit() else 0, "author": who,
                     "refs": [r.strip().removeprefix("HEAD -> ") for r in refs.split(",") if r.strip()],
                     "merge": len(parents.split()) > 1})
    return rows


def file_at(ws: Path, ref: str, path: str) -> str:
    """A file's content as it was in commit `ref`."""
    return _git(ws, "show", f"{resolve(ws, ref)}:{_path(ws, path)}")


def _name_status(raw: str) -> list[dict[str, Any]]:
    parts, i = raw.split("\0"), 0
    files: list[dict[str, Any]] = []
    while i < len(parts) and parts[i]:
        status = parts[i]
        if status[0] in "RC":
            files.append({"status": status[0], "old_path": parts[i + 1], "path": parts[i + 2]})
            i += 3
        else:
            files.append({"status": status[0], "old_path": None, "path": parts[i + 1]})
            i += 2
    return files


def _split_patch(patch: str) -> list[str]:
    chunks = re.split(r"^(?=diff --git )", patch, flags=re.M)
    return [c for c in chunks if c.startswith("diff --git ")]


def _counts(chunk: str) -> tuple[int, int]:
    body = chunk.split("\n@@", 1)
    if len(body) < 2:
        return 0, 0
    lines = ("@@" + body[1]).splitlines()
    return (sum(1 for x in lines if x.startswith("+")), sum(1 for x in lines if x.startswith("-")))


def commit(ws: Path, ref: str) -> dict:
    """A commit's metadata and its changes against the first parent (for a merge: everything the merge brought in)."""
    sha = resolve(ws, ref)
    meta = _git(ws, "show", "-s", f"--format=%H{_SEP}%P{_SEP}%an{_SEP}%ar{_SEP}%aI{_SEP}%s{_SEP}%b", sha)
    h, parents, author, when, date, subject, body = (meta.rstrip("\n").split(_SEP, 6) + [""] * 7)[:7]
    base = parents.split()[0] if parents.split() else EMPTY_TREE
    files = _name_status(_git(ws, "diff", "--name-status", "-z", "-M", base, sha, "--"))
    chunks = _split_patch(_git(ws, "diff", "--no-color", "--no-ext-diff", "-M", base, sha, "--"))
    total = 0
    for f, chunk in zip(files, chunks + [""] * (len(files) - len(chunks)), strict=False):
        f["add"], f["del"] = _counts(chunk)
        f["binary"] = "\nBinary files " in chunk
        if total >= MAX_TOTAL_PATCH:
            f["patch"], f["truncated"] = "", True
            continue
        f["truncated"] = len(chunk) > MAX_FILE_PATCH
        f["patch"] = chunk[:MAX_FILE_PATCH]
        total += len(f["patch"])
    return {"hash": h, "parents": parents.split(), "author": author, "when": when, "date": date,
            "subject": subject, "body": body.strip(), "merge": len(parents.split()) > 1, "files": files,
            "add": sum(f["add"] for f in files), "del": sum(f["del"] for f in files)}
