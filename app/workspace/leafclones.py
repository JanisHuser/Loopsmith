"""Leaf clones (plain git, no LLM): leaves of one feature built side by side, each in a clone of its own
(docs/parallel-leaves.md §2, §3). The feature's clone is to its leaves what main is to its features (clones.py):

  projects/<pid>/features/<sid>/workspace                the feature's clone, on the feature branch: the leaves' hub
  projects/<pid>/features/<sid>/leaves/<tid>/workspace   a leaf's clone, on leaf/<tid> off the feature branch's head;
                                                         its remote `feature` is the feature's clone. Its sandbox is
                                                         sandbox.leaf_box(sid, tid).

ensure() clones the feature branch's head onto leaf/<tid>; a leaf that failed keeps its clone and refresh() merges the
feature branch into it before its next run. merge() brings a leaf that passed into the feature branch, one leaf at a
time per feature, and tests it there once more: a conflict or a red test undoes the merge. close() throws the clone
and its sandbox away. Inside store.in_leaf(pid, sid, tid) the project's workspace is the leaf's clone, so
store.git_commit and clones.sync_checks work on it.
"""
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from ..core import store
from . import appstate, branches, clones, leases, playbooks, sandbox

REMOTE = "feature"
PREFIX = "leaf/"
_merge_locks: dict[tuple[str, str], threading.Lock] = {}
_guard = threading.Lock()

Verify = Callable[[Path], tuple[bool, str]]


def _git(ws: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True)


def _ok(ws: Path, *args: str) -> str:
    r = _git(ws, *args)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {(r.stdout + r.stderr)[-400:]}")
    return r.stdout.strip()


def branch(tid: str) -> str:
    """The leaf's branch, in its clone and (once merged or fetched) in the feature's clone."""
    return f"{PREFIX}{tid}"


def path(pid: str, sid: str, tid: str) -> Path:
    return store.leaf_dir(pid, sid, tid) / "workspace"


def exists(pid: str, sid: str, tid: str) -> bool:
    return (path(pid, sid, tid) / ".git").exists()


def box(sid: str, tid: str) -> str:
    """The name of the leaf's workspace for its sandbox and its leases (sandbox.name(pid, box(sid, tid), prof))."""
    return sandbox.leaf_box(sid, tid)


def listing(pid: str, sid: str) -> list[str]:
    """The leaves of the feature that have a clone right now."""
    root = store.feature_dir(pid, sid) / "leaves"
    return sorted(d.name for d in root.iterdir() if (d / "workspace" / ".git").exists()) if root.exists() else []


def merge_lock(pid: str, sid: str) -> threading.Lock:
    """Held while anything is cloned from or merged into the feature's clone."""
    with _guard:
        return _merge_locks.setdefault((pid, sid), threading.Lock())


def _hub(pid: str, sid: str) -> Path:
    hub = clones.path(pid, sid)
    if not clones.exists(pid, sid):
        raise RuntimeError(f"{sid} has no clone: its leaves are cloned from it")
    return hub


def _save_feature(pid: str, sid: str, message: str) -> None:
    with store.in_feature(pid, sid):
        store.git_commit(pid, message)


def _save_leaf(pid: str, sid: str, tid: str, message: str) -> None:
    with store.in_leaf(pid, sid, tid):
        store.git_commit(pid, message)


def _identity(src: Path, dst: Path) -> None:
    for key in ("user.name", "user.email", "commit.gpgsign"):
        value = _git(src, "config", "--get", key).stdout.strip()
        if value:
            _ok(dst, "config", key, value)


def ensure(pid: str, sid: str, tid: str) -> Path:
    """The leaf's clone on leaf/<tid>, made now off the feature branch's head if it does not exist yet. A leaf that
    keeps its clone continues there (refresh() brings the feature branch in)."""
    clone = path(pid, sid, tid)
    if exists(pid, sid, tid):
        return clone
    hub = _hub(pid, sid)
    feature = branches.current_branch(hub)
    clone.parent.mkdir(parents=True, exist_ok=True)
    if clone.exists():
        shutil.rmtree(clone)  # a clone that was never finished
    with merge_lock(pid, sid):
        _save_feature(pid, sid, f"save before {branch(tid)}")
        r = subprocess.run(["git", "clone", "-q", "-o", REMOTE, "--branch", feature, str(hub), str(clone)],
                           capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"cloning {feature} for {tid} failed: {(r.stdout + r.stderr)[-400:]}")
    _identity(hub, clone)
    _ok(clone, "checkout", "-q", "-b", branch(tid))
    _ok(clone, "config", f"branch.{branch(tid)}.{branches.BASE_KEY}", feature)
    return clone


def _feature_branch(clone: Path) -> str:
    """The feature branch the leaf was started from (recorded when its clone was made)."""
    base = branches.base_of(clone, branches.current_branch(clone))
    if not base:
        raise RuntimeError(f"{clone} is no leaf clone (no feature branch recorded)")
    return base


def refresh(pid: str, sid: str, tid: str) -> bool:
    """Merge the feature branch's head into the leaf (leaves merged meanwhile), for its next run. True when anything
    came in. Pending work in the leaf's clone is committed first; a conflict raises RuntimeError (or goes to the
    resolver of the caller's branches.resolving block)."""
    clone = path(pid, sid, tid)
    feature = _feature_branch(clone)
    _save_leaf(pid, sid, tid, f"save before refreshing {branch(tid)}")
    with merge_lock(pid, sid):
        _ok(clone, "fetch", "-q", REMOTE, feature)
    upstream = f"{REMOTE}/{feature}"
    if branches.merged(clone, upstream, "HEAD"):
        return False
    # the feature's playbooks win a conflict: they are DevOps', and the merge agent cannot settle YAML it did not
    # write (the recipe manager's TKT-11 refresh went round in circles over ansible/dev.yml)
    branches.merge(clone, upstream, f"Merge {feature} into {branch(tid)}",
                   incoming_wins=(f"{playbooks.PLAYBOOK_DIR}/",))
    return True


def merge(pid: str, sid: str, tid: str, verify: Verify) -> tuple[bool, str]:
    """Merge the leaf into the feature branch, one leaf at a time per feature, then `verify(feature_clone)` (the
    caller's run of the leaf's done_when tests and the feature's checks there). (True, "") when it merged and verify
    passed. (False, "conflict: ...") when git could not merge it, (False, verify's output) when verify failed: either
    way the feature branch is back where it was. Pending work in both clones is committed first; the locked checks
    are restored in the feature's clone after the merge, as clones.collect does in main."""
    leaf = path(pid, sid, tid)
    hub = _hub(pid, sid)
    _save_leaf(pid, sid, tid, f"save before merging {branch(tid)}")
    with merge_lock(pid, sid):
        _ok(hub, "fetch", "-q", str(leaf), f"+{branch(tid)}:{branch(tid)}")
        with store.writes_held():  # the feature's job keeps mirroring its bookkeeping into the clone
            _save_feature(pid, sid, f"save before merging {branch(tid)}")
            feature = branches.current_branch(hub)
            before = branches.head(hub)
            try:
                with branches.resolving(_refuse):  # a leaf in conflict is rebuilt on the new head, not resolved here
                    branches.merge(hub, branch(tid), f"Merge {branch(tid)} into {feature}")
            except RuntimeError as e:
                _undo(hub, before)
                return False, f"conflict: {e}"
        with store.in_feature(pid, sid):
            if clones.sync_checks(pid):  # whatever the leaf's branch did to the locked checks
                store.git_commit(pid, f"locked acceptance checks restored after {branch(tid)}")
        _fresh_state(pid, hub, f"the feature's clone, before {tid} is tested there")
        try:
            ok, out = verify(hub)
        except Exception as e:  # a verify that cannot run is no pass
            ok, out = False, f"verify failed to run: {e}"
        if not ok:
            _undo(hub, before)
            return False, out
        return True, ""


def _refuse(ws: Path, source: str, files: list[str]) -> None:
    raise RuntimeError(f"{source} conflicts with the feature branch in {', '.join(files)}")


def _undo(hub: Path, before: str) -> None:
    with store.writes_held():
        if (hub / ".git" / "MERGE_HEAD").exists():
            _git(hub, "merge", "--abort")
        _ok(hub, "reset", "-q", "--hard", before)


def is_leaf(clone: Path) -> bool:
    """Whether `clone` is a leaf's clone (on its leaf branch, started from a feature branch)."""
    if not (clone / ".git").exists():
        return False
    branch = branches.current_branch(clone)
    return branch.startswith(PREFIX) and bool(branches.base_of(clone, branch))


def from_feature(clone: Path, paths: list[str]) -> list[str]:
    """Put `paths` (files or folders) in the leaf's clone back as the feature branch had them at the leaf's last
    refresh, a file the feature does not have goes; returns the files changed, nothing is committed. Not back to the
    ticket's start: DevOps fixes the feature's playbooks while a leaf runs, and that version is the one that works."""
    upstream = f"{REMOTE}/{_feature_branch(clone)}"
    differ = _ok(clone, "diff", "--name-only", upstream, "--", *paths).split()
    there = set(_ok(clone, "ls-tree", "-r", "--name-only", upstream, "--", *paths).split())
    for f in differ:
        if f in there:
            _ok(clone, "checkout", upstream, "--", f)
        else:
            _ok(clone, "rm", "-q", "-f", "--ignore-unmatch", "--", f)
            (clone / f).unlink(missing_ok=True)
    return differ


def feature_playbooks(pid: str, sid: str, tid: str) -> list[str]:
    """Put the leaf's playbooks back as the feature branch has them now; returns the files put back ([] when they
    were the same). TKT-11's leaf broke base.yml, and neither the leaf model nor the builder model put it back, though
    the refusal said how: the feature's playbooks are DevOps', and they worked."""
    clone = path(pid, sid, tid)
    folder = f"{playbooks.PLAYBOOK_DIR}/"
    feature = _feature_branch(clone)
    _save_leaf(pid, sid, tid, f"save before putting {folder} back")
    with merge_lock(pid, sid):
        _ok(clone, "fetch", "-q", REMOTE, feature)
    if differ := from_feature(clone, [folder]):
        _save_leaf(pid, sid, tid, f"{tid}: {', '.join(differ)} back as {feature} has them")
    return differ


def fresh_sandbox(pid: str, sid: str, tid: str) -> None:
    """The leaf's next run starts in a new sandbox: what an earlier run installed by hand no longer hides a package the
    dependency files lack (TKT-17 passed its checks beside a hand-installed httpx and failed on the feature branch).
    The declared dependencies are installed again with its first command (deps.py). Nor does a database an earlier
    run left in its clone answer for the app (appstate.py)."""
    sandbox.remove_feature(pid, box(sid, tid))
    if exists(pid, sid, tid):
        _fresh_state(pid, path(pid, sid, tid), f"{tid}'s clone, before its next run")


def _fresh_state(pid: str, clone: Path, where: str) -> None:
    if gone := appstate.clear(clone):
        store.emit(pid, "info", f"{', '.join(gone[:4])} removed from {where}: git ignores it, so it is in no merge, "
                                f"and a check is run on what a fresh checkout has")


def close(pid: str, sid: str, tid: str) -> None:
    """Throw the leaf's clone and its sandbox away (its work is on the feature branch once merged), and its branch
    in the feature's clone."""
    sandbox.remove_feature(pid, box(sid, tid))
    leases.forget(pid, box(sid, tid))
    if clones.exists(pid, sid):
        _git(clones.path(pid, sid), "branch", "-q", "-D", branch(tid))
    shutil.rmtree(store.leaf_dir(pid, sid, tid), ignore_errors=True)
