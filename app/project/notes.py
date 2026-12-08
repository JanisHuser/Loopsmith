"""Project notes: decisions, conventions, domain facts and API details every agent reads before it works.

They are ordinary markdown files in the project's code, under docs/notes/, so they sit next to the source they
describe, show up in the Code tab, travel with the repository and can be edited by the builder like any other
doc. Older projects kept them hidden in .loopsmith/knowledge/; `migrate` moves them over once (one commit).
"""
import re
from pathlib import Path

from ..core import store

NOTES_DIR = "docs/notes"
_OLD_DIR = "knowledge"  # under .loopsmith/
ANALYSIS = "codebase-analysis.md"  # the codebase analyst's note (app/loop/analysis.py): always shown first, in full
ANALYSIS_LIMIT = 10000
_migrated: set[str] = set()


def name_of(name: str) -> str:
    """A safe file name: lower-case, dashes, always .md."""
    base = re.sub(r"[^a-zA-Z0-9._-]+", "-", name.strip()).strip("-.").lower()[:60] or "note"
    return base if base.endswith(".md") else base + ".md"


def folder(pid: str) -> Path:
    return store.workspace(pid) / NOTES_DIR


def migrate(pid: str) -> list[str]:
    """Move notes from .loopsmith/knowledge/ to docs/notes/ (once per project and process). Returns the moved names;
    a note that already exists in docs/notes/ is left in place and not overwritten."""
    if pid in _migrated:
        return []
    _migrated.add(pid)
    old = store.lsdir(pid) / _OLD_DIR
    files = sorted(old.glob("*.md")) if old.is_dir() else []
    moved = []
    for f in files:
        target = folder(pid) / f.name
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        f.rename(target)
        moved.append(f.name)
    if old.is_dir() and not any(p for p in old.iterdir() if p.name != ".gitkeep"):
        for p in old.iterdir():
            p.unlink()
        old.rmdir()
    if moved:
        store.git_commit(pid, f"notes: move {len(moved)} note(s) from {store.LS}/{_OLD_DIR}/ to {NOTES_DIR}/")
    return moved


def list_(pid: str) -> list[dict]:
    migrate(pid)
    d = folder(pid)
    if not d.is_dir():
        return []
    return [{"name": f.name, "path": f"{NOTES_DIR}/{f.name}", "size": f.stat().st_size,
             "preview": f.read_text(errors="replace")[:160]} for f in sorted(d.glob("*.md"))]


def read(pid: str, name: str) -> str:
    migrate(pid)
    return (folder(pid) / name_of(name)).read_text()


def write(pid: str, name: str, content: str, commit: bool = True) -> str:
    migrate(pid)
    n = name_of(name)
    f = folder(pid) / n
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content)
    if commit:
        store.git_commit(pid, f"notes: {n}")
    return n


def delete(pid: str, name: str) -> None:
    (folder(pid) / name_of(name)).unlink(missing_ok=True)
    store.git_commit(pid, f"notes: remove {name_of(name)}")


def context(pid: str, limit: int = 6000) -> str:
    """The notes for an agent prompt: the codebase analysis first and always inlined (up to ANALYSIS_LIMIT), the rest
    inlined up to `limit` characters, beyond that by path."""
    items = sorted(list_(pid), key=lambda k: k["name"] != ANALYSIS)
    if not items:
        return ""
    out, used = [], 0
    for k in items:
        body = read(pid, k["name"])
        if k["name"] == ANALYSIS:
            out.append(f"### {k['path']}\n{body[:ANALYSIS_LIMIT]}")
        elif used + len(body) <= limit:
            out.append(f"### {k['path']}\n{body}")
            used += len(body)
        else:
            out.append(f"### {k['path']} (not inlined; read_file {k['path']})")
    return "\n\nPROJECT NOTES (decisions, conventions, domain facts — follow them):\n" + "\n\n".join(out)
