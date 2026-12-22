"""Requirement files and system files (docs/requirements/, docs/architecture/): what is there, and the one thing only
the user does: agreeing. Agents write drafts; what the user agreed is what the loop builds (project/filed.py)."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..core import store
from ..loop import pipeline, runner
from ..project import filed, requirement_files, system_files
from .deps import guard, project

router = APIRouter()


class NameIn(BaseModel):
    name: str  # a story (`cook-for-more-people`), a requirement (`cook-for-more-people/scale-a-recipe`) or a system


@router.get("/api/projects/{pid}/requirement-files")
def listing(pid: str):
    """The stories with their requirements and the systems, as their files say, each requirement with the handle
    the loop knows it by (`id`, "" while nothing is built from it) and whether it passed."""
    p = guard(store.load, pid)
    root = store.main_workspace(pid)
    known = {r[filed.FILE]: r for r in p.get("requirements") or [] if r.get(filed.FILE)}
    stories = []
    for s in requirement_files.read(root):
        reqs = [{**r, "id": known.get(r["name"], {}).get("id", ""),
                 "passed": bool((known.get(r["name"], {}).get("result") or {}).get("passed"))}
                for r in s["requirements"]]
        stories.append({**s, "status": requirement_files.status(s), "requirements": reqs})
    return {"stories": stories, "systems": system_files.read(root),
            "problems": requirement_files.tree_problems(root), "waiting": filed.waiting(root)}


@router.post("/api/projects/{pid}/requirement-files/agree")
def agree(pid: str, body: NameIn):
    """The user agrees a requirement, or every draft of a story. The project follows (project/filed.py): at once
    when the loop does not run, at its next iteration boundary when it does, where the checks of what is new are
    written too."""
    guard(store.load, pid)
    agreed = guard(requirement_files.agree, store.main_workspace(pid), body.name)
    if agreed:
        store.git_commit(pid, f"agreed: {', '.join(agreed)}")
        store.emit(pid, "info", f"You agreed {len(agreed)} requirement(s): {', '.join(agreed)}")
    if not runner.is_running(pid):
        pipeline.read_files(pid)
    return {**project(pid), "agreed": agreed}


class RenameIn(BaseModel):
    name: str
    title: str


@router.post("/api/projects/{pid}/requirement-files/rename")
def rename(pid: str, body: RenameIn):
    """The user renames a requirement or a story; whatever refers to it follows. Refused while a build runs: a story in
    work has a copy of the files."""
    guard(store.load, pid)
    if runner.is_running(pid):
        raise HTTPException(400, "stop the build first: a story in work has a copy of the files")
    name = guard(requirement_files.rename, store.main_workspace(pid), body.name, body.title)
    store.mutate(pid, lambda p: filed.renamed(p, body.name.strip("/"), name))
    store.git_commit(pid, f"renamed: {body.name} is {name}")
    pipeline.read_files(pid)
    return {**project(pid), "name": name}


@router.post("/api/projects/{pid}/systems/agree")
def agree_system(pid: str, body: NameIn):
    """The user agrees a system: the designer may run for it."""
    guard(store.load, pid)
    if guard(system_files.agree, store.main_workspace(pid), body.name):
        store.git_commit(pid, f"agreed: the system {body.name}")
        store.emit(pid, "info", f"You agreed the system {body.name}")
    return {**project(pid), "agreed": [body.name]}
