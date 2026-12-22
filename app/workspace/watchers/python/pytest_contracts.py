"""A pytest plugin that watches the project's own functions while the tests run: which of them each one called, and
which exception left each one. It judges nothing: Loopsmith compares the report with the contract lines
(app/workspace/contractwatch.py). The shape of the report is the same for every language (watchers/__init__.py).

It runs inside the sandbox, loaded with `-p`, from a temporary folder the gate's command writes it to. Standard
library only, no import of Loopsmith. The report goes to the file $LOOPSMITH_CONTRACT_WATCH as JSON:

    {"calls": [[caller, callee], ...],
     "left": [{"by": name, "what": "KeyError", "bases": [...], "status": 404 | null, "line": 12, "says": "..."}]}

A function is named as Loopsmith names a stub: `recipes/scale.py:Scaler.scale`, from the folder pytest runs in.
"""
import ast
import json
import os
import sys
import threading
from types import CodeType, FrameType
from typing import Any

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".pytest_cache", ".mypy_cache",
             "target", ".loopsmith", "tests", "test"}
QUIET = ("GeneratorExit", "StopIteration", "StopAsyncIteration", "SystemExit", "KeyboardInterrupt")
STUB = "stub: "  # what the NotImplementedError of an empty stub says: Loopsmith reads that from the output itself
NESTED = 6  # how many frames of the same file (a lambda, a comprehension, a function inside) are passed over


def _defs(tree: ast.AST, prefix: str = "") -> list[tuple[str, int]]:
    """Every function and method of a module: (its symbol, the line its code object starts on)."""
    out: list[tuple[str, int]] = []
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            out.append((prefix + node.name, min([node.lineno, *(d.lineno for d in node.decorator_list)])))
        elif isinstance(node, ast.ClassDef):
            out += _defs(node, f"{prefix}{node.name}.")
    return out


def functions(root: str) -> dict[tuple[str, int], str]:
    """The project's own functions: (the file's real path, its first line) -> its name."""
    known = {}
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for file in files:
            if not file.endswith(".py") or file.startswith("test_") or file.endswith("_test.py"):
                continue
            path = os.path.join(folder, file)
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    tree = ast.parse(fh.read())
            except (OSError, SyntaxError):
                continue
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            for symbol, line in _defs(tree):
                known[(os.path.realpath(path), line)] = f"{rel}:{symbol}"
    return known


def _off(frame: FrameType, event: str, arg: Any) -> None:
    """The trace of a thread started after the watch ended: none."""
    return None


class Watch:
    def __init__(self, root: str):
        self.known = functions(root)
        self.files = {path for path, _ in self.known}
        self.names: dict[CodeType, str | None] = {}
        self.calls: set[tuple[str, str]] = set()
        self.left: dict[tuple[str, str, int], dict[str, Any]] = {}

    def name_of(self, code: CodeType) -> str | None:
        if code not in self.names:
            self.names[code] = self.known.get((os.path.realpath(code.co_filename), code.co_firstlineno))
        return self.names[code]

    def caller(self, frame: FrameType) -> str | None:
        """The project function that made this call: the frame above, past the lambdas, comprehensions and inner
        functions of its own file."""
        back = frame.f_back
        for _ in range(NESTED):
            if back is None:
                return None
            if name := self.name_of(back.f_code):
                return name
            if os.path.realpath(back.f_code.co_filename) not in self.files:
                return None
            back = back.f_back
        return None

    def start(self) -> None:
        threading.settrace(self.trace)
        sys.settrace(self.trace)

    def stop(self) -> None:
        sys.settrace(None)
        threading.settrace(_off)

    def trace(self, frame: FrameType, event: str, arg: Any) -> Any:
        if event != "call":
            return None
        name = self.name_of(frame.f_code)
        if name is None:
            return None
        by = self.caller(frame)
        if by and by != name:
            self.calls.add((by, name))
        return self.inside(name)

    def inside(self, name: str) -> Any:
        """The trace of one call of a project function. An exception that is still on its way when the function
        returns nothing has left it: one it caught is followed by another line of the function first."""
        pending: list[Any] = [None]

        def local(frame: FrameType, event: str, arg: Any) -> Any:
            if event == "exception":
                pending[0] = arg
            elif event == "line":
                pending[0] = None
            elif event == "return":
                if pending[0] is not None and arg is None:
                    self.leaves(name, pending[0])
                pending[0] = None
            return local
        return local

    def leaves(self, name: str, raised: tuple[type, BaseException, Any]) -> None:
        kind, value, tb = raised
        if kind.__name__ in QUIET or (kind.__module__ or "").split(".")[0] in ("_pytest", "pytest"):
            return
        if kind is NotImplementedError and STUB in str(value):
            return
        deeper = tb.tb_next if tb is not None else None
        while deeper is not None:  # it came from a project function further in: that one answers for it
            if self.name_of(deeper.tb_frame.f_code):
                return
            deeper = deeper.tb_next
        status = getattr(value, "status_code", None)
        line = tb.tb_lineno if tb is not None else 0
        self.left.setdefault((name, kind.__name__, line), {
            "by": name, "what": kind.__name__, "bases": [c.__name__ for c in kind.__mro__ if c is not object],
            "status": status if isinstance(status, int) else None, "line": line, "says": str(value)[:200]})

    def report(self) -> dict[str, Any]:
        return {"calls": sorted(map(list, self.calls)), "left": list(self.left.values())}


_watch: Watch | None = None


def pytest_configure(config: Any) -> None:
    global _watch
    if not os.environ.get("LOOPSMITH_CONTRACT_WATCH"):
        return
    _watch = Watch(os.getcwd())
    _watch.start()


def pytest_unconfigure(config: Any) -> None:
    global _watch
    if _watch is None:
        return
    _watch.stop()
    with open(os.environ["LOOPSMITH_CONTRACT_WATCH"], "w", encoding="utf-8") as fh:
        json.dump(_watch.report(), fh)
    _watch = None
