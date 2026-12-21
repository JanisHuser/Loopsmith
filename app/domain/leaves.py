"""Leaf tickets small enough for a small model (docs/build-loop-redesign.md §6, "SPEC").

A leaf built the new way is spec'd: it names the criteria it delivers (`criteria`, ids like REQ-1.3), the non-test
files it creates or changes (`files`), the signatures it implements (`interface`, copied from the contract) and the
unit tests it writes first (`done_when`, "path::test_name"). A parent groups leaves and names no files. `problems`
says what makes a leaf too big or underspecified, each as an instruction how to fix it; `coverage` whether every
criterion of a feature is delivered by exactly one leaf.

Leaves side by side (docs/parallel-leaves.md §1): a leaf's `footprint` is its files and the files of its done_when
tests. A leaf that names a shared file (`shared`: manifests, lock files, migrations, `__init__.py`; LEAF_SHARED_FILES)
runs alone, and so does an old-style ticket (no files); the others may run beside each other when their footprints
are disjoint (`may_run_beside`).
"""
import fnmatch
import re

from ..core import config

MAX_CRITERIA = 3
MAX_FILES = 3
STEP_BUDGET = 40  # tool steps a worker has for one leaf

# Files a leaf that names them must not share with a running leaf: it runs alone. LEAF_SHARED_FILES replaces them.
SHARED_FILES = (
    "requirements*.txt", "pyproject.toml", "setup.py", "setup.cfg", "package.json", "package-lock.json",
    "yarn.lock", "pnpm-lock.yaml", "Cargo.toml", "Cargo.lock", "go.mod", "go.sum", "__init__.py",
    "migrations/**", "alembic/**",
)

_TEST_NAME = re.compile(r"^[^:\s][^:]*::[A-Za-z_][\w\[\]\-. ]*$")
_JOINED = re.compile(r"\s(?:and|&)\s|,", re.IGNORECASE)


def is_spec(t: dict) -> bool:
    """A leaf built the new way: it names its files."""
    return bool(t.get("files"))


def is_test_file(path: str) -> bool:
    """Tests do not count against MAX_FILES: under tests/ (or test/, __tests__/), test_*.py, *_test.py, *.test.*,
    *.spec.*."""
    parts = path.replace("\\", "/").strip("/").split("/")
    name = parts[-1]
    return (any(d in ("tests", "test", "__tests__") for d in parts[:-1]) or name.startswith("test_")
            or name.rsplit(".", 1)[0].endswith("_test") or ".test." in name or ".spec." in name)


def problems(t: dict) -> list[str]:
    """What makes `t` an invalid leaf, each as what to do about it. [] when it is a valid leaf."""
    out: list[str] = []
    crit = list(t.get("criteria") or [])
    if len(crit) > MAX_CRITERIA:
        out.append(f"split it: {len(crit)} criteria ({', '.join(crit)}) are more than one leaf delivers (at most "
                   f"{MAX_CRITERIA}); create a parent without files and one sub-task per group of criteria")
    code = [f for f in t.get("files") or [] if not is_test_file(f)]
    if len(code) > MAX_FILES:
        out.append(f"split it: {len(code)} files ({', '.join(code)}) are more than one leaf changes (at most "
                   f"{MAX_FILES}, tests not counted); create a parent without files and sub-tasks per file group")
    tests = [str(d) for d in t.get("done_when") or []]
    if not tests:
        out.append("name done_when: 1-3 unit tests this leaf writes first, as path::test_name "
                   "(e.g. tests/test_calc.py::test_add)")
    bad = [d for d in tests if not _TEST_NAME.match(d.strip())]
    if bad:
        out.append(f"fix done_when: {', '.join(bad)} is not path::test_name (e.g. tests/test_calc.py::test_add)")
    code_tests = [d for d in tests if _TEST_NAME.match(d.strip()) and not is_test_file(d.split("::", 1)[0].strip())]
    if code_tests:  # TKT-46 owed src/app/db/vendor_repository.py::test_import_log_storage: no worker could pass it
        out.append(f"fix done_when: {', '.join(code_tests)} names a test in a file that is no test file; name the "
                   f"test file it is written in (e.g. tests/test_calc.py::test_add)")
    if _JOINED.search(str(t.get("title") or "")):
        out.append(f"split it: the title \"{t.get('title')}\" joins two deliverables; one leaf delivers one thing "
                   f"(give each its own sub-task, or name the one thing it delivers)")
    return out


def coverage(feature_criteria: list[str], leaves: list[dict]) -> dict:
    """{"missing": criteria of the feature no leaf delivers, "twice": {criterion: [ids of the leaves delivering
    it]} for every criterion more than one leaf delivers}. Criteria outside the feature are not counted."""
    by: dict[str, list[str]] = {c: [] for c in feature_criteria}
    for t in leaves:
        for c in t.get("criteria") or []:
            if c in by and t["id"] not in by[c]:
                by[c].append(t["id"])
    return {"missing": [c for c, ts in by.items() if not ts], "twice": {c: ts for c, ts in by.items() if len(ts) > 1}}


def _norm(path: str) -> str:
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.strip("/")


def tests_by_file(t: dict) -> dict[str, list[str]]:
    """The leaf's done_when tests by the file they are in: {"tests/test_calc.py": ["tests/test_calc.py::test_add"]}.
    QA runs each one at that path."""
    out: dict[str, list[str]] = {}
    for d in t.get("done_when") or []:
        if path := _norm(str(d).split("::", 1)[0]):
            out.setdefault(path, []).append(str(d).strip())
    return out


def footprint(t: dict) -> set[str]:
    """The files a leaf touches: its `files` and the files of its done_when tests ("path::name" -> path)."""
    out = {_norm(f) for f in t.get("files") or [] if _norm(str(f))}
    out |= {_norm(str(d).split("::", 1)[0]) for d in t.get("done_when") or [] if _norm(str(d).split("::", 1)[0])}
    return out


def shared_patterns() -> list[str]:
    """LEAF_SHARED_FILES, one glob per line; SHARED_FILES when it is empty."""
    lines = [x.strip() for x in str(config.LEAF_SHARED_FILES or "").splitlines()]
    return [x for x in lines if x and not x.startswith("#")] or list(SHARED_FILES)


def _matches(path: str, pattern: str) -> bool:
    """A pattern without "/" matches the file's name in any folder; "dir/**" anything under a folder of that name
    (at any depth); any other pattern the whole path."""
    pattern = _norm(pattern)
    if pattern.endswith("/**"):
        folder = pattern[:-3]
        parts = path.split("/")[:-1]
        return any(fnmatch.fnmatchcase("/".join(parts[i:i + folder.count("/") + 1]), folder)
                   for i in range(len(parts)))
    if "/" not in pattern:
        return fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pattern)
    return fnmatch.fnmatchcase(path, pattern)


def shared(t: dict) -> bool:
    """The leaf names a shared file (shared_patterns): it runs alone."""
    pats = shared_patterns()
    return any(_matches(f, pat) for f in footprint(t) for pat in pats)


def alone(t: dict) -> bool:
    """Runs only when nothing else of its feature runs: an old-style ticket (no files) or a leaf with a shared file."""
    return not is_spec(t) or shared(t)


def may_run_beside(t: dict, running: list[dict]) -> bool:
    """`t` may start while `running` run: nothing runs, or neither it nor any of them runs alone and its footprint
    shares no file with theirs. Dependencies are the ticket pool's to check (project/tickets.py)."""
    others = [r for r in running if not (t.get("id") and r.get("id") == t.get("id"))]
    if not others:
        return True
    if alone(t) or any(alone(r) for r in others):
        return False
    mine = footprint(t)
    return all(not (mine & footprint(r)) for r in others)
