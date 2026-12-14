"""What reaches the remote repository: a feature, once it ends.

All work happens on local branches (app/workspace/branches.py), a feature's in its own clone (app/workspace/clones.py).
When a feature ends its branch is collected into the main checkout and merged into the development branch there, the
clone is thrown away, and development is pushed to the project's remote branch. Nothing else is pushed by the loop:
no ticket, iteration or feature branch, and no commit in between. The hardening loop after the last feature is
delivered the same way when it ends.
"""
from ..core import store
from ..workspace import branches, clones, github
from . import build, exchange


def end_feature(pid: str, branch: str, label: str) -> None:
    """Merge a finished feature's branch into development, then deliver development. Inside the feature's lane the
    branch comes from its clone, which is thrown away afterwards."""
    sid = store.lane(pid)
    if sid and clones.exists(pid, sid):
        store.git_commit(pid, f"{label}: ended")
        merged = clones.collect(pid, sid, branch)
        with store.on_main(pid):
            build.remirror(pid, f"{label}: bookkeeping")
            if merged:
                store.emit(pid, "info", f"{label}: merged {branch} into {branches.DEV_BRANCH}")
            deliver(pid, label)
        clones.close(pid, sid)
        return
    ws = store.workspace(pid)
    store.git_commit(pid, f"{label}: ended")
    if not branches.exists(ws, branch):
        branches.ensure_dev(ws)
    else:
        branches.finish(ws, branch, branches.DEV_BRANCH)
        build.remirror(pid, f"{label}: bookkeeping")
        store.emit(pid, "info", f"{label}: merged {branch} into {branches.DEV_BRANCH}")
    deliver(pid, label)


def deliver(pid: str, label: str) -> bool:
    """Let the project's plugins write what they export, then push the development branch to
    the project's remote branch (when it has a remote and auto-push is on).
    True when it was pushed."""
    repo = store.load(pid).get("repo") or {}
    remote = bool(repo.get("url") and repo.get("auto_push"))
    exchange.give(pid, published=remote)  # what other systems get travels with the delivery
    if not remote:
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
