"""Git history, branches and GitHub (push, publish, pull, pull request)."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..core import store
from ..loop import delivery, report, runner
from ..workspace import branches, clones, github, gitview
from .deps import guard

router = APIRouter()


@router.get("/api/projects/{pid}/git")
def git_info(pid: str):
    p = store.load(pid)
    return {"repo": p["repo"], "log": store.git_log(pid)}


@router.get("/api/projects/{pid}/git/branches")
def git_branches(pid: str, ws: str = ""):
    """ws: '' / 'main' for the main checkout, or a feature id for its clone (its commits before they reach main)."""
    return guard(gitview.branches, guard(clones.code_workspace, pid, ws))


@router.get("/api/projects/{pid}/git/log")
def git_branch_log(pid: str, ref: str, n: int = 200, path: str = "", ws: str = ""):
    return guard(gitview.log, guard(clones.code_workspace, pid, ws), ref, n, path)


@router.get("/api/projects/{pid}/git/commit/{ref}")
def git_commit_diff(pid: str, ref: str, ws: str = ""):
    return guard(gitview.commit, guard(clones.code_workspace, pid, ws), ref)


@router.post("/api/projects/{pid}/git/push")
def git_push(pid: str):
    """Push the development branch (the finished features) to the project's remote; a GitHub repo that no longer
    exists is created again first."""
    p = store.load(pid)
    if not p["repo"].get("url"):
        raise HTTPException(400, "project has no remote repository: publish it to GitHub first")
    store.git_commit(pid, "manual save")
    code, out, _ = guard(github.push_or_create, store.workspace(pid), p["repo"]["url"], p["repo"]["branch"],
                          True, p.get("description", ""), branches.published(store.workspace(pid)))
    return {"ok": code == 0, "output": out[-2000:]}


class PublishIn(BaseModel):
    name: str = ""  # repo name without the loopsmith- prefix; empty = project name
    private: bool = True
    reuse: bool = False  # a repository of that name exists, and the user wants this one


@router.post("/api/projects/{pid}/git/publish")
def git_publish(pid: str, body: PublishIn):
    """Give a local project a GitHub remote, loopsmith-<name>, and push."""
    p = store.load(pid)
    if p["repo"].get("url"):
        raise HTTPException(400, "project already has a remote repository")
    url, created = guard(github.ensure_repo, body.name.strip() or p["name"], body.private, p.get("description", ""),
                         body.reuse)
    ws = store.workspace(pid)
    github.set_remote(ws, url)
    p["repo"].update(mode="new", url=url)
    store.save(p)
    store.git_commit(pid, "connect GitHub repository")
    code, out = github.push(ws, p["repo"]["branch"], branches.published(ws))
    note = f"{'Created' if created else 'Using existing'} {url}\n"
    return {"ok": code == 0, "created": created, "repo_url": url, "output": (note + out)[-2000:]}


@router.post("/api/projects/{pid}/git/pull")
def git_pull(pid: str):
    p = store.load(pid)
    if not p["repo"].get("url"):
        raise HTTPException(400, "project has no remote repository")
    if runner.is_running(pid):
        raise HTTPException(400, "stop the build loop first")
    came = guard(delivery.take_in, pid)
    return {"ok": True, "output": f"Merged {came} into {branches.DEV_BRANCH}" if came else "Nothing new"}


@router.post("/api/projects/{pid}/git/pr")
def git_pr(pid: str):
    p = store.load(pid)
    repo = p["repo"]
    if not repo.get("url") or repo["branch"] == repo.get("base"):
        raise HTTPException(400, "PRs need a cloned repo with a working branch")
    store.git_commit(pid, "save before PR")
    ws = store.workspace(pid)
    code, out = github.push(ws, repo["branch"], branches.published(ws))
    if code != 0:
        raise HTTPException(400, f"push failed: {out[-500:]}")
    url = guard(github.open_pr, repo["url"], repo["branch"], repo["base"], f"Loopsmith: {p['name']}",
                report.proposal(p))
    return {"url": url}
