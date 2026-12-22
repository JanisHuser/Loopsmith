"""What reaches the remote repository: a story, once it is done.

All work happens on local branches (app/workspace/branches.py), a story's in its own clone (app/workspace/clones.py).
When a story is done its branch is collected into the main checkout and merged into the development branch there, the
clone is thrown away, and development is pushed to the project's remote branch. Nothing else is pushed by the loop: no
story's branch, and no commit in between. The last check of the whole project is delivered the same way when it ends.
"""
from ..core import store
from ..workspace import branches, clones, github
from . import build


def end_feature(pid: str, branch: str, label: str) -> None:
    """Inside a story's lane: merge its branch from its clone into development, deliver development, and throw the
    clone away."""
    sid = store.lane(pid)
    store.git_commit(pid, f"{label}: ended")
    merged = clones.collect(pid, sid, branch)
    with store.on_main(pid):
        build.remirror(pid, f"{label}: bookkeeping")
        if merged:
            store.emit(pid, "info", f"{label}: merged {branch} into {branches.DEV_BRANCH}")
        deliver(pid, label)
    clones.close(pid, sid)


def take_in(pid: str) -> str:
    """What others pushed comes into development before a story starts: the project's branch on the remote and the one
    it was started from. A conflict is resolved as any other; whether the result works, the story's gates decide.
    Returns what came in, "" when nothing did."""
    repo = store.load(pid).get("repo") or {}
    if not repo.get("url"):
        return ""
    ws, came = store.main_workspace(pid), []
    with clones.merge_lock(pid), store.on_main(pid):
        store.git_commit(pid, "save before taking in the remote")
        branches.ensure_dev(ws)
        for branch in dict.fromkeys(b for b in (repo.get("branch"), repo.get("base")) if b):
            if not github.fetch(ws, branch):
                continue  # not there yet, or the remote cannot be reached: the push says so
            if not branches.merged(ws, f"origin/{branch}", branches.DEV_BRANCH):
                branches.merge(ws, f"origin/{branch}", f"Merge origin/{branch} into {branches.DEV_BRANCH}")
                came.append(branch)
    if came:
        store.emit(pid, "info", f"Took in what others pushed to {' and '.join(came)}")
    return " and ".join(came)


def deliver(pid: str, label: str) -> bool:
    """Push the development branch to the project's remote branch (when it has a remote and auto-push is on).
    True when it was pushed."""
    repo = store.load(pid).get("repo") or {}
    if not (repo.get("url") and repo.get("auto_push")):
        return False
    ws = store.workspace(pid)
    if not branches.exists(ws, branches.DEV_BRANCH):
        return False
    code, out = github.push(ws, repo["branch"], branches.DEV_BRANCH)
    if code != 0:
        store.emit(pid, "warn", f"{label}: git push of {branches.DEV_BRANCH} failed: {out[-400:]}")
        return False
    store.emit(pid, "info", f"{label}: pushed {branches.DEV_BRANCH} to {repo['branch']} on the remote")
    return True
