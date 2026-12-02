"""Branch flow of the build loop (plain git, no LLM).

The loop works on DEV_BRANCH. In sprint mode each sprint's build happens on `sprint-<n>` and is merged into
DEV_BRANCH before it is verified. Iteration n branches `iteration-<n>` off it; every fix agent lands exactly one
commit there (anything the agent committed itself is squashed into it). When the iteration's fixes are done the
branch is merged into DEV_BRANCH, and that merged state is what the next verification round tests.
"""
import subprocess
from pathlib import Path

DEV_BRANCH = "development"


def iteration_branch(n: int) -> str:
    return f"iteration-{n}"


def sprint_branch(n: int) -> str:
    return f"sprint-{n}"


def _git(ws: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True)


def _ok(ws: Path, *args: str) -> str:
    r = _git(ws, *args)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {(r.stdout + r.stderr)[-400:]}")
    return r.stdout.strip()


def current_branch(ws: Path) -> str:
    """Name of the checked-out branch, "" when HEAD is detached or there are no commits yet."""
    r = _git(ws, "symbolic-ref", "-q", "--short", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else ""


def head(ws: Path) -> str:
    r = _git(ws, "rev-parse", "-q", "--verify", "HEAD")
    return r.stdout.strip() if r.returncode == 0 else ""


def exists(ws: Path, branch: str) -> bool:
    return _git(ws, "rev-parse", "-q", "--verify", f"refs/heads/{branch}").returncode == 0


def _merge(ws: Path, source: str, message: str) -> None:
    r = _git(ws, "merge", "--no-ff", "-m", message, source)
    if r.returncode != 0:
        _git(ws, "merge", "--abort")
        raise RuntimeError(f"merging {source} into {current_branch(ws)} failed: {(r.stdout + r.stderr)[-400:]}")


def ensure_dev(ws: Path) -> None:
    """Check out DEV_BRANCH. Created at HEAD if missing; work committed elsewhere since (the plan, the first build,
    an iteration interrupted by a stop) is merged into it. Commit pending changes before calling this."""
    cur = current_branch(ws)
    if cur == DEV_BRANCH or not head(ws):
        return
    if not exists(ws, DEV_BRANCH):
        _ok(ws, "checkout", "-q", "-b", DEV_BRANCH)
        return
    _ok(ws, "checkout", "-q", DEV_BRANCH)
    source = cur or _ok(ws, "rev-parse", "HEAD@{1}")
    if _git(ws, "merge-base", "--is-ancestor", source, DEV_BRANCH).returncode != 0:
        _merge(ws, source, f"Merge {cur or source[:10]} into {DEV_BRANCH}")


def start(ws: Path, name: str) -> str:
    """Branch `name` off DEV_BRANCH and check it out (reset if it is left over from an earlier run)."""
    ensure_dev(ws)
    _ok(ws, "checkout", "-q", "-B", name)
    return name


def finish(ws: Path, name: str) -> None:
    """Merge `name` into DEV_BRANCH and leave DEV_BRANCH checked out."""
    _ok(ws, "checkout", "-q", DEV_BRANCH)
    if _git(ws, "merge-base", "--is-ancestor", name, DEV_BRANCH).returncode != 0:
        _merge(ws, name, f"Merge {name} into {DEV_BRANCH}")


def start_iteration(ws: Path, n: int) -> str:
    return start(ws, iteration_branch(n))


def finish_iteration(ws: Path, n: int) -> None:
    finish(ws, iteration_branch(n))


def changed_files(ws: Path, base: str) -> list[str]:
    """Files changed between `base` and HEAD (empty when there is nothing to compare)."""
    if not base or not head(ws):
        return []
    r = _git(ws, "diff", "--name-only", base, "HEAD")
    return [x for x in r.stdout.splitlines() if x] if r.returncode == 0 else []


def squash_since(ws: Path, base: str) -> None:
    """Fold commits made after `base` back into the index, so the caller's next commit is the only one."""
    if base and head(ws) != base:
        _ok(ws, "reset", "-q", "--soft", base)
