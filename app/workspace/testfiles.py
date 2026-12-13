"""Which files are the project's own unit tests (no LLM). When a worker says it will rewrite or delete one
(allow_rewrite, app/agents/builder.py), QA is told that it is a test. The locked acceptance checks (.loopsmith/) are
never test files here.
"""
import re
from pathlib import Path

from .shell import PROTECTED

TEST_NAME = re.compile(r"(^test_.+\.py$|.+_test\.py$|.+\.(test|spec)\.[cm]?[jt]sx?$|.+_test\.go$|.+Test\.java$)")
TEST_DIRS = {"tests", "test", "__tests__", "spec"}


def is_test_file(rel: str) -> bool:
    """A unit test file of the project (by name, or a source file in a tests directory); never .loopsmith/."""
    parts = Path(rel).parts
    if not parts or parts[0] == PROTECTED:
        return False
    name = parts[-1]
    return bool(TEST_NAME.match(name)) or (bool(TEST_DIRS & set(parts[:-1])) and name.endswith((".py", ".js", ".ts"))
                                           and not name.startswith(("conftest", "__init__")))
