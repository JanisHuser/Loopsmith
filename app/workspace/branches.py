"""Branch flow of the build loop (plain git, no LLM).

DEV_BRANCH is the local integration branch; it is the only branch that reaches the remote repository, and only
when a feature ends (app/loop/delivery.py). Every other branch Loopsmith makes is named under PREFIX:

  loopsmith-ai/feature-<n>/<goal>       a feature, off DEV_BRANCH: ONE branch per feature. Every ticket of the
                                        feature is built on it as its own commit ("<ticket id>: <title>") and
                                        checked by QA there; merged into DEV_BRANCH when the feature ends (done or
                                        carried over)
  loopsmith-ai/iteration-<n>/fixes      fix work that belongs to no ticket (the hardening loop without features)

Older projects have loopsmith-ai/sprint-<n>/<goal> branches; they are handled like feature branches. They may also
have loopsmith-ai/ticket-<n>/<title> branches (one per ticket, off the feature branch): a ticket's work on one is
merged into its feature branch the next time the ticket is worked on (app/loop/features.py).

Each branch remembers the branch it came from (git config branch.<name>.loopsmithBase). A run that was stopped
part-way folds an iteration back into development. An unfinished feature is never merged into development early;
the next run picks it up again.
"""
import re
import subprocess
from pathlib import Path

DEV_BRANCH = "development"
PREFIX = "loopsmith-ai"
_BASE_KEY = "loopsmithBase"
# Loopsmith's bookkeeping mirror: rewritten from the project state (outside the repo) on every save
# (app/core/store.py), so a merge conflict in these is settled by writing them again.
REGENERATED = frozenset(f".loopsmith/{n}" for n in (
    "requirements.json", "REQUIREMENTS.md", "tickets.json", "DECISIONS.md", "CONCEPT.md", "plan.json", "CONTRACT.md",
    "guidance.json"))


def _slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:limit].rstrip("-")


def feature_branch(n: int, goal: str = "") -> str:
    """loopsmith-ai/feature-2/add-and-subtract for feature F2."""
    return f"{PREFIX}/feature-{n}/{_slug(goal) or 'feature'}"


def iteration_branch(n: int) -> str:
    return f"{PREFIX}/iteration-{n}/fixes"


def is_feature(name: str) -> bool:
    """A feature's branch (sprint-<n>: older projects)."""
    return name.startswith((f"{PREFIX}/feature-", f"{PREFIX}/sprint-"))


def is_ticket(name: str) -> bool:
    """A ticket's own branch (older projects; tickets are built on their feature's branch now)."""
    return name.startswith(f"{PREFIX}/ticket-")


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


def merged(ws: Path, branch: str, into: str) -> bool:
    """Everything on `branch` is already on `into`."""
    return _git(ws, "merge-base", "--is-ancestor", branch, into).returncode == 0


def published(ws: Path) -> str:
    """What goes to the remote repository: DEV_BRANCH (the finished features), HEAD before there is one."""
    return DEV_BRANCH if exists(ws, DEV_BRANCH) else "HEAD"


def base_of(ws: Path, branch: str) -> str:
    """The branch `branch` was started from ("" when Loopsmith did not start it)."""
    return _git(ws, "config", "--get", f"branch.{branch}.{_BASE_KEY}").stdout.strip()


def _merge(ws: Path, source: str, message: str) -> None:
    """Merge `source` into the checked-out branch. Conflicts only in REGENERATED files are settled with either side
    (the caller writes the mirror again from the project state); any other conflict aborts the merge."""
    r = _git(ws, "merge", "--no-ff", "-m", message, source)
    if r.returncode == 0:
        return
    conflicted = _git(ws, "diff", "--name-only", "--diff-filter=U").stdout.split()
    if conflicted and all(f in REGENERATED for f in conflicted):
        _ok(ws, "checkout", "--theirs", "--", *conflicted)
        _ok(ws, "add", "--", *conflicted)
        _ok(ws, "commit", "-q", "--no-edit", "-m", message)
        return
    _git(ws, "merge", "--abort")
    raise RuntimeError(f"merging {source} into {current_branch(ws)} failed: {(r.stdout + r.stderr)[-400:]}")


def ensure_dev(ws: Path) -> None:
    """Check out DEV_BRANCH. Created at HEAD if missing. Work committed elsewhere since (the plan, the first build,
    an iteration interrupted by a stop) is merged into it; a stopped ticket stays on its branch (QA has not passed
    it), and an unfinished feature is left alone until it ends. Commit pending changes before calling this."""
    cur = current_branch(ws)
    if cur == DEV_BRANCH or not head(ws):
        return
    base = base_of(ws, cur) if cur else ""
    if base and base != DEV_BRANCH and exists(ws, base):  # a ticket or fix branch inside a feature
        if is_ticket(cur):
            _ok(ws, "checkout", "-q", base)  # not verified by QA: it stays on its own branch
        else:
            finish(ws, cur, base)
        cur = base
    elif is_ticket(cur):  # a ticket off development (a ticket given to a worker after its feature ended)
        _ok(ws, "checkout", "-q", base if base and exists(ws, base) else DEV_BRANCH)
        return
    if not exists(ws, DEV_BRANCH):
        _ok(ws, "checkout", "-q", "-b", DEV_BRANCH)
        return
    _ok(ws, "checkout", "-q", DEV_BRANCH)
    if is_feature(cur):
        return  # the feature reaches development when it ends
    source = cur or _ok(ws, "rev-parse", "HEAD@{1}")
    if not merged(ws, source, DEV_BRANCH):
        _merge(ws, source, f"Merge {cur or source[:10]} into {DEV_BRANCH}")


def start(ws: Path, name: str, base: str = DEV_BRANCH) -> str:
    """Check out branch `name` off `base`. A leftover `name` whose work is already on `base` is reset to it; one
    with unmerged work (a feature or ticket stopped part-way) is kept and brought up to date with `base`."""
    if base == DEV_BRANCH:
        ensure_dev(ws)
    else:
        _ok(ws, "checkout", "-q", base)
    if exists(ws, name) and not merged(ws, name, base):
        _ok(ws, "checkout", "-q", name)
        if not merged(ws, base, name):
            _merge(ws, base, f"Merge {base} into {name}")
    else:
        _ok(ws, "checkout", "-q", "-B", name)
    _ok(ws, "config", f"branch.{name}.{_BASE_KEY}", base)
    return name


def switch(ws: Path, name: str) -> None:
    """Check out the existing branch `name`, merging nothing."""
    _ok(ws, "checkout", "-q", name)


def finish(ws: Path, name: str, base: str = "") -> bool:
    """Merge `name` into `base` (default: the branch it was started from, else DEV_BRANCH) and leave `base` checked
    out. Nothing is merged when `base` already has all of it. True when something was merged."""
    base = base or base_of(ws, name) or DEV_BRANCH
    _ok(ws, "checkout", "-q", base)
    if merged(ws, name, base):
        return False
    _merge(ws, name, f"Merge {name} into {base}")
    return True


def drop(ws: Path, name: str) -> None:
    """Delete branch `name` when it is not checked out and everything on it is merged into the current branch."""
    if exists(ws, name) and name != current_branch(ws) and merged(ws, name, "HEAD"):
        _ok(ws, "branch", "-q", "-D", name)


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
