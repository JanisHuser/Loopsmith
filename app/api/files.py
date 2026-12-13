"""Workspace files (Code tab) and project notes (docs/notes/*.md, app/project/notes.py)."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..project import notes
from ..workspace import clones
from ..workspace.shell import IGNORE_DIRS
from .deps import guard

router = APIRouter()


@router.get("/api/projects/{pid}/workspaces")
def workspaces(pid: str):
    """What the Code tab can show: main and each feature's clone (its work before it is collected into main)."""
    return guard(clones.listing, pid)


@router.get("/api/projects/{pid}/tree")
def tree(pid: str, ws: str = ""):
    """The files of main ('' / 'main') or of feature `ws`'s clone."""
    notes.migrate(pid)  # older projects: notes move into the code, where this listing shows them
    root = guard(clones.code_workspace, pid, ws)
    out = []
    for f in sorted(root.rglob("*")):
        rel = f.relative_to(root)
        if any(part in IGNORE_DIRS for part in rel.parts) or not f.is_file():
            continue
        out.append(str(rel).replace("\\", "/"))
        if len(out) > 3000:
            break
    return out


@router.get("/api/projects/{pid}/file")
def file(pid: str, path: str, ws: str = ""):
    root = guard(clones.code_workspace, pid, ws).resolve()
    f = (root / path).resolve()
    if root not in f.parents or not f.is_file():
        raise HTTPException(404, "not found")
    if f.stat().st_size > 2_000_000:
        return {"path": path, "content": "(file too large to display)"}
    return {"path": path, "content": f.read_text(errors="replace")}


# --------------------------------------------------------------------------- notes (docs/notes/*.md, see notes.py)
class KnowledgeIn(BaseModel):
    content: str


@router.get("/api/projects/{pid}/knowledge")
def knowledge(pid: str):
    return notes.list_(pid)


@router.get("/api/projects/{pid}/knowledge/{name}")
def get_knowledge(pid: str, name: str):
    return {"name": name, "content": guard(notes.read, pid, name)}


@router.put("/api/projects/{pid}/knowledge/{name}")
def put_knowledge(pid: str, name: str, body: KnowledgeIn):
    return {"name": notes.write(pid, name, body.content)}


@router.delete("/api/projects/{pid}/knowledge/{name}")
def del_knowledge(pid: str, name: str):
    notes.delete(pid, name)
    return {"ok": True}
