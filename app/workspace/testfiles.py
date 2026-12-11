"""The project's own unit test files (no LLM): which files are tests, and whether two of them test the same code.

A worker may remove a test file that duplicates another one (app/agents/builder.py, remove_duplicate_test): two
files that test the same module but expect different interfaces can never both pass, and a worker may neither delete
files nor rewrite one as a whole. Only a test file goes, only when the file it duplicates stays, and only when both
import the same project module. The locked acceptance checks (.loopsmith/) are never test files here.
"""
import re
from pathlib import Path

from .shell import PROTECTED

TEST_NAME = re.compile(r"(^test_.+\.py$|.+_test\.py$|.+\.(test|spec)\.[cm]?[jt]sx?$|.+_test\.go$|.+Test\.java$)")
TEST_DIRS = {"tests", "test", "__tests__", "spec"}
# Imports of test frameworks and the standard library say nothing about what a test file tests.
COMMON = {"pytest", "unittest", "typing", "datetime", "json", "os", "sys", "re", "pathlib", "types", "uuid",
          "collections", "dataclasses", "decimal", "fastapi", "httpx", "httpx2", "pydantic", "sqlalchemy", "jest",
          "vitest", "assert", "node:test", "node:assert", "@testing-library/react", "react", "mocha", "chai"}
_PY = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", re.M)
_JS = re.compile(r"""(?:from\s+|require\(\s*)['"]([^'"]+)['"]""")


def is_test_file(rel: str) -> bool:
    """A unit test file of the project (by name, or a source file in a tests directory); never .loopsmith/."""
    parts = Path(rel).parts
    if not parts or parts[0] == PROTECTED:
        return False
    name = parts[-1]
    return bool(TEST_NAME.match(name)) or (bool(TEST_DIRS & set(parts[:-1])) and name.endswith((".py", ".js", ".ts"))
                                           and not name.startswith(("conftest", "__init__")))


def imports(text: str) -> set[str]:
    """The modules a test file imports (Python or JavaScript), without the test frameworks and the standard library."""
    found = {a or b for a, b in _PY.findall(text)} | set(_JS.findall(text))
    return {m for m in found if m and m.split(".")[0] not in COMMON and m not in COMMON}


def shared_subject(a: str, b: str) -> set[str]:
    """The project modules both test files import: what makes them test the same code."""
    return imports(a) & imports(b)
