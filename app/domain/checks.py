"""Check results per criterion (docs/build-loop-redesign.md §6, "Checks per criterion").

A requirement has one check command; its acceptance tests are named with their criterion's id: `REQ-1.3 imports a
recipe from a PDF` (node --test, TAP or its spec reporter) or `test_REQ_1_3_imports_pdf` (pytest, run with -rA so
passes are named too). `criteria_results` reads which criteria passed from the output, and `verdict` decides on the
criteria in scope: a feature is held to its own criteria and those of the features before it, so a criterion that a
later feature delivers may fail until then without failing anyone.

- Every criterion in scope must be found and pass; one missing from the output fails (a crash, an import error).
- Failures out of scope are ignored.
- An output that names no criterion (a check written before the ids): the exit code decides, as before.
"""
import re

_ID = re.compile(r"(?<![A-Za-z0-9])REQ[-_](\d+)[._](\d+)(?!\d)", re.IGNORECASE)  # test_REQ_1_3_x too
_TAP = re.compile(r"^\s*(not ok|ok)\b\s*\d*\s*-?\s*(.*)$")
_SKIP = re.compile(r"#\s*(SKIP|TODO)\b", re.IGNORECASE)
_PYTEST = re.compile(r"\b(PASSED|FAILED|ERROR|XPASS|XFAIL)\b")
_MARK_OK, _MARK_FAIL = ("✔", "✓", "√"), ("✖", "✕", "✗", "×")
_PYTEST_CMD = re.compile(r"^\s*(?:python3?\s+-m\s+)?pytest\b[^|;&<>]*$")


def _status(line: str) -> bool | None:
    """Whether the test on this line passed; None when the line reports no test."""
    if m := _TAP.match(line):
        return None if _SKIP.search(m.group(2)) else m.group(1) == "ok"
    s = line.lstrip()
    if s.startswith(_MARK_OK):
        return True
    if s.startswith(_MARK_FAIL):
        return False
    if m := _PYTEST.search(line):
        return m.group(1) in ("PASSED", "XFAIL")
    return None


def named(text: str) -> set[str]:
    """The criterion ids a text names, as REQ-1.3 or REQ_1_3 (a test file's test names, a line of output)."""
    return {f"REQ-{a}.{b}" for a, b in _ID.findall(text or "")}


def criteria_results(output: str) -> dict[str, bool]:
    """{criterion id: passed} for every criterion a test line names. A criterion with several tests passes only when
    all of them do."""
    out: dict[str, bool] = {}
    for line in (output or "").splitlines():
        ids = named(line)
        if not ids or (ok := _status(line)) is None:
            continue
        for cid in ids:
            out[cid] = out.get(cid, True) and ok
    return out


def verdict(output: str, code: int, criteria: list[str], scope: set[str] | None = None) -> dict:
    """The check of one requirement whose criteria are `criteria` (ids), held to those in `scope` (None: all of them).
    {"passed", "by": "criteria" | "exit", "criteria": {id: True | False | None (not found)}, "later": [ids out of
    scope]}"""
    named = {c: ok for c, ok in criteria_results(output).items() if c in criteria}
    later = [c for c in criteria if scope is not None and c not in scope]
    if not named:
        return {"passed": code == 0, "by": "exit", "criteria": {}, "later": later}
    held = {c: named.get(c) for c in criteria if c not in later}
    passed = all(v is True for v in held.values()) and (code == 0 or scope is not None)
    return {"passed": passed, "by": "criteria", "criteria": held, "later": later}


def command(cmd: str) -> str:
    """The check command as it is run: pytest names its passes only with -rA (a pass that is not named would count as
    missing). Commands that are more than one pytest call are run as they are."""
    if _PYTEST_CMD.match(cmd or "") and not re.search(r"\s-(rA|ra|rP|v+)\b|--verbose", cmd):
        return f"{cmd} -rA"
    return cmd


def summary(v: dict) -> str:
    """One line for the people and agents reading a result: which criteria failed, which come later."""
    if v["by"] == "exit":
        return ""
    bad = [c for c, ok in v["criteria"].items() if ok is not True]
    parts = [f"criteria failing: {', '.join(f'{c} (not found)' if v['criteria'][c] is None else c for c in bad)}"
             if bad else f"criteria passing: {len(v['criteria'])}"]
    if v["later"]:
        parts.append(f"delivered by a later feature, not held now: {', '.join(v['later'])}")
    return "; ".join(parts)


_TALLY = re.compile(r"\s*\d+ (?:passed|failed|errors?|skipped)\b")  # pytest -q ends without a ruler


def about(output: str, cids: list[str]) -> str:
    """The lines of a check's output that are about the criteria `cids`: each line that names one of them, with the
    lines under it up to the next line that names another criterion or starts a section. '' when none is named."""
    want, keep, out = set(cids), False, []
    for line in (output or "").splitlines():
        ids = named(line)
        if ids:
            keep = bool(ids & want)
        elif line.startswith(("=", "_")) or _status(line) is not None or _TALLY.match(line):
            keep = False
        if keep:
            out.append(line)
    return "\n".join(out).strip()
