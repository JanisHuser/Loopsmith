"""Leaf tickets small enough for a small model (docs/build-loop-redesign.md §6, "SPEC").

A leaf built the new way is spec'd: it names the criteria it delivers (`criteria`, ids like REQ-1.3), the non-test
files it creates or changes (`files`), the signatures it implements (`interface`, copied from the contract) and the
unit tests it writes first (`done_when`, "path::test_name"). A parent groups leaves and names no files. `problems`
says what makes a leaf too big or underspecified, each as an instruction how to fix it; `coverage` whether every
criterion of a feature is delivered by exactly one leaf.
"""
import re

MAX_CRITERIA = 3
MAX_FILES = 3
STEP_BUDGET = 40  # tool steps a worker has for one leaf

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
