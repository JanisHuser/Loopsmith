"""Branch flow of the build loop (plain git, no LLM).

DEV_BRANCH is the local integration branch; it is the only branch that reaches the remote repository, and only
when a story is done (app/loop/delivery.py). Every other branch Loopsmith makes is named under PREFIX:

  loopsmith-ai/feature-<n>/<goal>       a story, off DEV_BRANCH: one branch per story. Every stub and every ticket
                                        of it is a commit there; merged into DEV_BRANCH when the story is done.

An unfinished story is never merged into development; the next run picks it up again.

A merge that conflicts is settled in this order: the bookkeeping mirror (REGENERATED) takes either side, a chat
(.loopsmith/sessions/) keeps the side that was saved last, a Python test file keeps both sides when that parses, and
what is left goes to the resolver the caller set with
resolving() (the loop's merge agent, app/loop/merging.py). With no resolver, or when it leaves conflicts behind, the
merge is aborted.
"""
import ast
import hashlib
import json
import re
import subprocess
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

DEV_BRANCH = "development"
PREFIX = "loopsmith-ai"


# Loopsmith's bookkeeping mirror: rewritten from the project state (outside the repo) on every save
# (app/core/store.py), so a merge conflict in these is settled by writing them again. The first two are no longer
# written (store.GONE): a branch from before may still bring them, and the next save removes them.
REGENERATED = frozenset(f".loopsmith/{n}" for n in (
    "requirements.json", "REQUIREMENTS.md", "tickets.json", "DECISIONS.md", "CONCEPT.md", "plan.json", "CONTRACT.md",
    "guidance.json", "REPORT.md"))  # REPORT.md: written again at every QA (a merge agent spent minutes on it)
SESSIONS = ".loopsmith/sessions/"  # chats: a conflict keeps the side saved last (its "updated" time)
MARKER = re.compile(r"^(<{7}|>{7})( |$)", re.M)

# (workspace, source branch, conflicted files): edits the files in place until no conflict is left in them; raises
# when it cannot. The merge is aborted when it raises or leaves a conflict marker behind.
Resolver = Callable[[Path, str, list[str]], None]
_resolver: ContextVar[Resolver | None] = ContextVar("merge_resolver", default=None)
_resolving: set[Path] = set()  # workspaces whose merge conflicts a resolver is working on right now


@contextmanager
def resolving(fn: Resolver | None) -> Iterator[None]:
    """Merges inside the block hand conflicts that are left after the automatic rules to fn; with None they raise."""
    token = _resolver.set(fn)
    try:
        yield
    finally:
        _resolver.reset(token)


def _slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:limit].rstrip("-")


def feature_branch(n: int, goal: str = "") -> str:
    """loopsmith-ai/feature-2/add-and-subtract for feature F2."""
    return f"{PREFIX}/feature-{n}/{_slug(goal) or 'feature'}"


def is_feature(name: str) -> bool:
    """The branch of a story."""
    return name.startswith(f"{PREFIX}/feature-")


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


def code(ws: Path) -> str:
    """What HEAD holds besides Loopsmith's own records (REGENERATED, the chats), as one value: a commit that only
    saves those, as before every leaf's start and merge, leaves it as it was. '' without a commit."""
    r = _git(ws, "ls-tree", "-r", "HEAD")
    if r.returncode != 0:
        return ""
    rows = [row for row in r.stdout.splitlines()
            if (path := row.partition("\t")[2]) not in REGENERATED and not path.startswith(SESSIONS)]
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def exists(ws: Path, branch: str) -> bool:
    return _git(ws, "rev-parse", "-q", "--verify", f"refs/heads/{branch}").returncode == 0


def merged(ws: Path, branch: str, into: str) -> bool:
    """Everything on `branch` is already on `into`."""
    return _git(ws, "merge-base", "--is-ancestor", branch, into).returncode == 0


def published(ws: Path) -> str:
    """What goes to the remote repository: DEV_BRANCH (the finished features), HEAD before there is one."""
    return DEV_BRANCH if exists(ws, DEV_BRANCH) else "HEAD"


def _side(ws: Path, path: str, stage: int) -> bytes | None:
    """One side of a conflicted file: stage 2 is the checked-out branch, 3 the branch being merged in (None when
    that side deleted it)."""
    r = subprocess.run(["git", "show", f":{stage}:{path}"], cwd=ws, capture_output=True)
    return r.stdout if r.returncode == 0 else None


def _updated(data: bytes) -> float:
    try:
        return float(json.loads(data).get("updated") or 0)
    except (ValueError, TypeError, AttributeError):
        return 0.0


def latest(ours: bytes | None, theirs: bytes | None) -> bytes | None:
    """The chat saved last (its "updated" time; the incoming side on a tie). A side that deleted it loses to one
    that still has it."""
    if ours is None or theirs is None:
        return ours if theirs is None else theirs
    return ours if _updated(ours) > _updated(theirs) else theirs


def _take(ws: Path, path: str, data: bytes | None) -> None:
    if data is None:
        _ok(ws, "rm", "-q", "--cached", "--ignore-unmatch", "--", path)
        (ws / path).unlink(missing_ok=True)
        return
    (ws / path).parent.mkdir(parents=True, exist_ok=True)
    (ws / path).write_bytes(data)
    _ok(ws, "add", "--", path)


# A Python test file: leaves add their tests to the same one (tests/test_repositories.py held every repository's), so
# a conflict in it is mostly two sides adding tests; the merge agent spent 18 minutes on one and left markers
_PY_TEST = re.compile(r"(?:^|/)(?:tests?/.*|test_[^/]*|[^/]*_test)\.py$")


_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_IMPORTS = (ast.Import, ast.ImportFrom)


def py_union(ours: str, theirs: str) -> str | None:
    """Both sides' tests in one Python file: `theirs` as it is, with the imports, functions, classes and other
    statements only `ours` has added (a name both have keeps theirs). Whole definitions, never interleaved lines: two
    leaves that each rewrote the same tests into their own (shopping list, meal plan) make a line union that does not
    parse. None when a side or the result does not parse."""
    try:
        mine, other = ast.parse(ours), ast.parse(theirs)
    except (SyntaxError, ValueError):
        return None
    lines = ours.splitlines(keepends=True)

    def text(node: ast.stmt) -> str:
        first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        return "".join(lines[first - 1:node.end_lineno]).rstrip() + "\n"
    names = {n.name for n in other.body if isinstance(n, _DEFS)}
    docstring = mine.body[:1] if mine.body and isinstance(mine.body[0], ast.Expr) and isinstance(
        getattr(mine.body[0], "value", None), ast.Constant) else []
    imports, added = [], []
    for node in mine.body:
        if node in docstring:
            continue
        if isinstance(node, _IMPORTS):
            if text(node).strip() not in theirs:
                imports.append(text(node))
        elif isinstance(node, _DEFS):
            if node.name not in names:
                added.append(text(node))
        elif text(node).strip() not in theirs:
            added.append(text(node))
    if not imports and not added:
        return theirs
    body = theirs.splitlines(keepends=True)
    after = max((n.end_lineno or n.lineno for n in other.body if isinstance(n, _IMPORTS)), default=0)
    out = "".join(body[:after]) + "".join(imports) + "".join(body[after:]).rstrip("\n") + "\n"
    out += "".join(f"\n\n{x}" for x in added)
    try:
        ast.parse(out)
    except SyntaxError:
        return None
    return out


def _union(ws: Path, path: str) -> bytes | None:
    """Both sides of a conflicted Python test file (py_union: the incoming side plus what only ours added); None
    when a side deleted it or it cannot be put together."""
    ours, theirs = _side(ws, path, 2), _side(ws, path, 3)
    if ours is None or theirs is None:
        return None
    try:
        both = py_union(ours.decode("utf-8"), theirs.decode("utf-8"))
    except UnicodeDecodeError:
        return None
    return None if both is None else both.encode("utf-8")


def _settle(ws: Path, conflicted: list[str], incoming_wins: tuple[str, ...] = ()) -> list[str]:
    """Settle the conflicts Loopsmith knows how to: the bookkeeping mirror takes the incoming side (the caller writes
    it again), a chat keeps the side saved last, a file under one of `incoming_wins` (path prefixes the caller says
    the incoming side owns) takes the incoming side, a Python test file keeps both sides when that still parses (the
    tests run after the merge). Returns the files still in conflict."""
    rest = []
    for f in conflicted:
        if f in REGENERATED or f.startswith(incoming_wins):
            theirs = _side(ws, f, 3)
            _take(ws, f, theirs if theirs is not None else _side(ws, f, 2))
        elif f.startswith(SESSIONS):
            ours, theirs = _side(ws, f, 2), _side(ws, f, 3)
            _take(ws, f, latest(ours, theirs) if f.endswith(".json") else (theirs if theirs is not None else ours))
        elif _PY_TEST.search(f) and (both := _union(ws, f)) is not None:
            _take(ws, f, both)
        else:
            rest.append(f)
    return rest


def unresolved(ws: Path, files: list[str]) -> list[str]:
    """Those of `files` that still hold a conflict marker."""
    out = []
    for f in files:
        p = ws / f
        try:
            if p.exists() and MARKER.search(p.read_text(errors="replace")):
                out.append(f)
        except OSError:
            out.append(f)
    return out


def _merge(ws: Path, source: str, message: str, incoming_wins: tuple[str, ...] = ()) -> None:
    """Merge `source` into the checked-out branch. Conflicts are settled as the module docstring says; when any is
    left the merge is aborted and RuntimeError (or the resolver's own error) raised."""
    r = _git(ws, "merge", "--no-ff", "-m", message, source)
    if r.returncode == 0:
        return
    conflicted = _git(ws, "diff", "--name-only", "--diff-filter=U").stdout.split()
    if not conflicted:  # not a content conflict (e.g. local changes in the way)
        _git(ws, "merge", "--abort")
        raise RuntimeError(f"merging {source} into {current_branch(ws)} failed: {(r.stdout + r.stderr)[-400:]}")
    rest = _settle(ws, conflicted, incoming_wins)
    resolver = _resolver.get()
    if rest and resolver:
        _resolving.add(ws.resolve())
        try:
            resolver(ws, source, rest)
        except Exception:
            _git(ws, "merge", "--abort")
            raise
        finally:
            _resolving.discard(ws.resolve())
        left = unresolved(ws, rest)
        if not left:
            _ok(ws, "add", "-A", "--", *rest)
            rest = _git(ws, "diff", "--name-only", "--diff-filter=U").stdout.split()
        else:
            rest = left
    if rest:
        target = current_branch(ws)
        _git(ws, "merge", "--abort")
        raise RuntimeError(f"merging {source} into {target} failed: conflicts left in {', '.join(rest)}; "
                           f"{(r.stdout + r.stderr)[-300:]}")
    _ok(ws, "commit", "-q", "--no-edit", "-m", message)


def merge(ws: Path, source: str, message: str, incoming_wins: tuple[str, ...] = ()) -> None:
    """Merge `source` (a branch or ref) into the checked-out branch; conflicts are settled as for every merge, and
    those in files under `incoming_wins` (path prefixes) take the incoming side."""
    _merge(ws, source, message, incoming_wins)


def keep_empty_dirs(ws: Path) -> list[str]:
    """A .gitkeep in every empty directory git would commit if it held a file: git keeps no empty directory, so one an
    agent made (the recipe manager's tests/test_structure.py checks that docs/ exists) is gone in every other clone.
    Returns the directories given one."""
    r = _git(ws, "ls-files", "--others", "--directory", "--exclude-standard")
    kept = []
    for entry in r.stdout.splitlines() if r.returncode == 0 else []:
        top = ws / entry
        if not entry.endswith("/") or not top.is_dir():
            continue
        for d in [top, *(x for x in top.rglob("*") if x.is_dir())]:
            if not any(d.iterdir()):
                (d / ".gitkeep").write_text("")
                kept.append(str(d.relative_to(ws)))
    return kept


def ready_to_commit(ws: Path) -> bool:
    """False while a resolver works on a merge's conflicts here (commit nothing meanwhile: the merge commit takes
    the changes along). A merge left half-done by a crash is aborted, so its conflict markers are never committed."""
    if ws.resolve() in _resolving:
        return False
    if (ws / ".git" / "MERGE_HEAD").exists():
        _git(ws, "merge", "--abort")
    return True


def ensure_dev(ws: Path) -> None:
    """Check out DEV_BRANCH. Created at HEAD if missing; what was committed on another branch since (the plan, by the
    user) is merged into it, except a story's branch, which is left alone until the story is done. Commit pending
    changes before calling this."""
    cur = current_branch(ws)
    if cur == DEV_BRANCH or not head(ws):
        return
    if not exists(ws, DEV_BRANCH):
        _ok(ws, "checkout", "-q", "-b", DEV_BRANCH)
        return
    _ok(ws, "checkout", "-q", DEV_BRANCH)
    if is_feature(cur):
        return
    source = cur or _ok(ws, "rev-parse", "HEAD@{1}")
    if not merged(ws, source, DEV_BRANCH):
        _merge(ws, source, f"Merge {cur or source[:10]} into {DEV_BRANCH}")


def finish(ws: Path, name: str) -> bool:
    """Merge `name` into DEV_BRANCH and leave that checked out. False when it had all of it already."""
    _ok(ws, "checkout", "-q", DEV_BRANCH)
    if merged(ws, name, DEV_BRANCH):
        return False
    _merge(ws, name, f"Merge {name} into {DEV_BRANCH}")
    return True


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
