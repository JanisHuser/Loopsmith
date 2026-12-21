"""Feature clones (plain git, no LLM): every feature is built in a clone of its own, with a sandbox of its own.

  projects/<pid>/workspace                     main: Loopsmith's checkout, always on DEV_BRANCH. The hub: clones are
                                               made from it and collected back into it, and only it pushes to the
                                               project's remote (app/loop/delivery.py).
  projects/<pid>/features/<sid>/workspace      the feature's clone, on the feature's branch; its remote `loopsmith`
                                               is main. Its sandbox mounts only this folder, read-write.

ensure() makes the feature branch off DEV_BRANCH in main (if it is new) and clones it; a stopped feature keeps its clone
and continues there. refresh() brings DEV_BRANCH (features finished meanwhile) into the feature, so it is verified on
top of them. collect() fetches the feature's branch into main and merges it into DEV_BRANCH; close() throws the clone
away. Merges into main are serialised per project.

The locked acceptance checks: their authoritative copy is projects/<pid>/checks/, which no sandbox mounts and no git
tree contains. sync_checks() copies it over the workspace's .loopsmith/acceptance/ (main or a clone) right before
anything is verified and before the Verifier works, so nothing a command in a sandbox did to them counts, committed or
not; publish_checks() takes what the Verifier just wrote into the authoritative copy (and commits it in main): the
files it changed since the workspace was synced, not the folder as a whole, because features write checks side by
side. What a Verifier wrote and nobody published is gone with the workspace's next sync. collect() restores them in
main after every merge.
"""
import hashlib
import shutil
import subprocess
import threading
from pathlib import Path

from ..core import store
from . import branches, leases, sandbox

REMOTE = "loopsmith"
CHECKS = f"{store.LS}/acceptance"
_merge_locks: dict[str, threading.Lock] = {}
_check_locks: dict[str, threading.Lock] = {}
_synced: dict[str, dict[str, str]] = {}  # a workspace's checks (file: digest) when it was last synced or published
_guard = threading.Lock()


def _git(ws: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True)


def _ok(ws: Path, *args: str) -> str:
    r = _git(ws, *args)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {(r.stdout + r.stderr)[-400:]}")
    return r.stdout.strip()


def checks_dir(pid: str) -> Path:
    """The authoritative copy of the locked acceptance checks (outside every workspace and sandbox)."""
    return store.project_dir(pid) / "checks"


def merge_lock(pid: str) -> threading.Lock:
    """Held while anything merges into the project's main checkout."""
    with _guard:
        return _merge_locks.setdefault(pid, threading.Lock())


def _checks_lock(pid: str) -> threading.Lock:
    """Held while the authoritative copy of the checks is read or written: lanes sync and publish side by side."""
    with _guard:
        return _check_locks.setdefault(pid, threading.Lock())


def path(pid: str, sid: str) -> Path:
    return store.feature_dir(pid, sid) / "workspace"


def exists(pid: str, sid: str) -> bool:
    return (path(pid, sid) / ".git").exists()


def code_workspace(pid: str, ws: str = "") -> Path:
    """The checkout the Code tab shows: main ('' or 'main'), or a feature's clone, its work in progress."""
    if ws in ("", "main"):
        return store.main_workspace(pid)
    if not exists(pid, ws):
        raise FileNotFoundError(f"{ws} has no clone (it ended or never started)")
    return path(pid, ws)


def listing(pid: str) -> list[dict]:
    """The checkouts the Code tab can show: main, then every feature that has a clone right now. `base` is the ref
    the checkout's commits are compared with ("ahead of development"): in a clone, main's DEV_BRANCH as fetched."""
    out = [{"id": "main", "label": "Main workspace", "branch": branches.DEV_BRANCH, "base": "", "feature": False}]
    for f in (store.load(pid).get("plan") or {}).get("features") or []:
        if exists(pid, f["id"]):
            out.append({"id": f["id"], "label": f"{f['id']} · {f.get('goal', '')}".rstrip(" ·"),
                        "branch": branches.current_branch(path(pid, f["id"])), "feature": True,
                        "base": f"{REMOTE}/{branches.DEV_BRANCH}",
                        "status": f.get("status", "")})
    return out


def _identity(src: Path, dst: Path) -> None:
    for key in ("user.name", "user.email"):
        value = _git(src, "config", "--get", key).stdout.strip()
        if value:
            _ok(dst, "config", key, value)


def ensure(pid: str, sid: str, branch: str) -> Path:
    """The feature's clone on `branch`, made now if it does not exist yet (the branch off DEV_BRANCH in main)."""
    clone = path(pid, sid)
    if exists(pid, sid):
        return clone
    main = store.main_workspace(pid)
    with merge_lock(pid):
        with store.on_main(pid):
            store.git_commit(pid, f"save before {branch}")
        branches.ensure_dev(main)
        if not branches.exists(main, branch):
            _ok(main, "branch", branch, branches.DEV_BRANCH)
            _ok(main, "config", f"branch.{branch}.{branches.BASE_KEY}", branches.DEV_BRANCH)
    clone.parent.mkdir(parents=True, exist_ok=True)
    if clone.exists():
        shutil.rmtree(clone)  # a clone that was never finished
    r = subprocess.run(["git", "clone", "-q", "-o", REMOTE, "--branch", branch, str(main), str(clone)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"cloning {branch} failed: {(r.stdout + r.stderr)[-400:]}")
    _identity(main, clone)
    _ok(clone, "config", f"branch.{branch}.{branches.BASE_KEY}", branches.DEV_BRANCH)
    return clone


def refresh(pid: str, sid: str) -> bool:
    """Merge main's DEV_BRANCH into the feature (conflicts go to the job's resolver). True when anything came in.
    Commit pending work in the clone before calling this."""
    clone = path(pid, sid)
    _ok(clone, "fetch", "-q", REMOTE, branches.DEV_BRANCH)
    upstream = f"{REMOTE}/{branches.DEV_BRANCH}"
    if branches.merged(clone, upstream, "HEAD"):
        return False
    branches.merge(clone, upstream, f"Merge {branches.DEV_BRANCH} into {branches.current_branch(clone)}")
    return True


def lacks(pid: str, branch: str) -> bool:
    """Whether the workspace in use (a feature's clone, or a leaf's) is without the work of `branch`, a branch main
    has: its tip is not among the commits the workspace's HEAD has. False in main itself, and where main has no
    such branch (nothing to compare with)."""
    main, ws = store.main_workspace(pid), store.workspace(pid)
    if ws == main:
        return False
    tip = _git(main, "rev-parse", "-q", "--verify", f"refs/heads/{branch}")
    return tip.returncode == 0 and not branches.merged(ws, tip.stdout.strip(), "HEAD")


def collect(pid: str, sid: str, branch: str) -> bool:
    """Fetch the feature's branch from its clone into main and merge it into DEV_BRANCH. True when it merged
    anything. Commit pending work in the clone before calling this."""
    main = store.main_workspace(pid)
    with merge_lock(pid):
        with store.on_main(pid):
            store.git_commit(pid, f"save before collecting {branch}")
        branches.ensure_dev(main)
        _ok(main, "fetch", "-q", str(path(pid, sid)), f"+{branch}:{branch}")
        merged = branches.finish(main, branch, branches.DEV_BRANCH)
        if _restore(pid, main):  # whatever the feature's branch did to the checks
            with store.on_main(pid):
                store.git_commit(pid, f"locked acceptance checks restored after {branch}")
        return merged


def close(pid: str, sid: str) -> None:
    """Throw the feature's clone and its sandbox away (its work is in main once collected), and the clones and
    sandboxes of its leaves left over (app/workspace/leafclones.py)."""
    leaves = store.feature_dir(pid, sid) / "leaves"
    for leaf in sorted(leaves.iterdir()) if leaves.exists() else []:
        sandbox.remove_feature(pid, sandbox.leaf_box(sid, leaf.name))
        leases.forget(pid, sandbox.leaf_box(sid, leaf.name))
    sandbox.remove_feature(pid, sid)
    leases.forget(pid, sid)
    shutil.rmtree(store.feature_dir(pid, sid), ignore_errors=True)


def _copy_dir(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    if src.exists():
        shutil.copytree(src, dst)
    else:
        dst.mkdir(parents=True)


_CACHES = ("__pycache__", ".pytest_cache", "node_modules")  # what a run of the tests leaves behind: no check


def _tree(d: Path) -> dict[str, bytes]:
    """The files of a checks folder, without what running them left there."""
    if not d.exists():
        return {}
    return {str(f.relative_to(d)): f.read_bytes() for f in d.rglob("*")
            if f.is_file() and f.suffix != ".pyc" and not set(f.relative_to(d).parts) & set(_CACHES)}


def _marks(tree: dict[str, bytes]) -> dict[str, str]:
    return {rel: hashlib.sha256(data).hexdigest() for rel, data in tree.items()}


def _put(dst: Path, written: dict[str, bytes], gone: set[str]) -> None:
    for rel in gone:
        (dst / rel).unlink(missing_ok=True)
    for rel, data in written.items():
        (dst / rel).parent.mkdir(parents=True, exist_ok=True)
        (dst / rel).write_bytes(data)


def _restore(pid: str, ws: Path) -> bool:
    """Make ws's checks the authoritative ones. True when anything changed. A project from before the authoritative
    copy existed starts it from main's checks."""
    auth = checks_dir(pid)
    with _checks_lock(pid):
        if not auth.exists():
            _copy_dir(store.main_workspace(pid) / CHECKS, auth)
        locked = _tree(auth)
        _synced[str(ws)] = _marks(locked)  # what a publish from here is compared with
        if locked == _tree(ws / CHECKS):
            return False
        _copy_dir(auth, ws / CHECKS)
        return True


def publish_checks(pid: str, message: str) -> None:
    """The Verifier just wrote checks in the current workspace: what it changed there since the workspace was synced
    goes into the authoritative copy, and into main (when the Verifier worked in a feature's clone), where it is
    committed. Only the files it wrote, changed or deleted: features write checks side by side, and a copy of the
    whole folder took out again what another lane had published meanwhile. A workspace that was never synced (a
    project's first checks) publishes all it has."""
    ws = store.workspace(pid)
    main = store.main_workspace(pid) / CHECKS
    with merge_lock(pid):
        with _checks_lock(pid):
            auth, mine = checks_dir(pid), _tree(ws / CHECKS)
            marks = _marks(mine)
            base = _synced.get(str(ws)) if auth.exists() else None
            if base is None:
                _copy_dir(ws / CHECKS, auth)
                if store.lane(pid):
                    _copy_dir(auth, main)
            else:
                written = {rel: data for rel, data in mine.items() if base.get(rel) != marks[rel]}
                gone = base.keys() - mine.keys()
                _put(auth, written, gone)
                if store.lane(pid):
                    _put(main, written, gone)
            _synced[str(ws)] = marks
        with store.on_main(pid):
            store.git_commit(pid, message)


def checks_mark(pid: str) -> str:
    """A fingerprint of the locked checks as they are now: it changes when one is written, revised or deleted."""
    with _checks_lock(pid):
        marks = _marks(_tree(checks_dir(pid)))
    return hashlib.sha256(repr(sorted(marks.items())).encode()).hexdigest()


def sync_checks(pid: str) -> bool:
    """Replace the current workspace's acceptance checks (main's or a clone's) with the authoritative ones. True when
    anything had changed."""
    return _restore(pid, store.workspace(pid))
