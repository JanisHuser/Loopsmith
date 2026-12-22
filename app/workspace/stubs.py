"""Stubs in a project's Python code (no LLM): the functions a designer left empty, what each calls, the body a model
answered with, and putting that body into the file.

A stub is a function or method whose body, after its docstring, is `raise NotImplementedError`. Its name is its file
and symbol: `recipes/scale.py:Scaler.scale`. An empty body cannot show what it will call, so the designer says it in
the last line of the docstring: `Calls: to_grams, Recipe.total`. Once a body is there, what it calls is read from it
too. Code writes every empty body as `raise NotImplementedError("stub: <name>")` (mark), so the output of a test that
reaches an empty stub names it (blocked_on).

Python only; TypeScript stubs are not read yet.
"""
import ast
import re
import textwrap
from dataclasses import dataclass
from pathlib import Path

from . import testfiles
from .shell import IGNORE_DIRS, PROTECTED

MARK = "stub: "
FENCE = re.compile(r"```[\w+-]*\n(.*?)```", re.S)
CALLS = re.compile(r"^\s*Calls:\s*(.+?)\s*$", re.M)
_MARKED = re.compile(re.escape(MARK) + r"([\w./-]+\.py:[\w.]+)")
Def = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class Found:
    name: str  # file:symbol
    file: str  # workspace-relative
    symbol: str  # Class.method, or the function's name
    signature: str  # from its decorators to the end of its docstring, as in the file
    empty: bool
    calls: tuple[str, ...]  # the names of the project's functions it calls, or says it will call
    unknown: tuple[str, ...]  # what its `Calls:` line names that the project does not have
    first: int  # its lines in the file, from 1
    last: int
    says: str = ""  # what the NotImplementedError of an empty body says ("not implemented yet (F1)")


def _defs(tree: ast.AST, prefix: str = "") -> list[tuple[str, Def]]:
    """Every function and method of a module, by symbol. Functions inside functions belong to their body."""
    out: list[tuple[str, Def]] = []
    for node in getattr(tree, "body", []):
        if isinstance(node, Def):
            out.append((prefix + node.name, node))
        elif isinstance(node, ast.ClassDef):
            out += _defs(node, f"{prefix}{node.name}.")
    return out


def find_def(text: str, symbol: str) -> Def | None:
    try:
        return dict(_defs(ast.parse(text))).get(symbol)
    except SyntaxError:
        return None


def _need(text: str, symbol: str) -> Def:
    node = find_def(text, symbol)
    if node is None:
        raise ValueError(f"no function {symbol}")
    return node


def _after_docstring(node: Def) -> int:
    """The line (from 1) after which the body proper starts: the end of its docstring, or of its signature."""
    first = node.body[0]
    return int(first.end_lineno or first.lineno) if ast.get_docstring(node, clean=False) is not None \
        else first.lineno - 1


def _first_line(node: Def) -> int:
    return min([node.lineno, *(d.lineno for d in node.decorator_list)])


def _is_empty(node: Def) -> bool:
    rest = node.body[1:] if ast.get_docstring(node, clean=False) is not None else node.body
    if len(rest) != 1 or not isinstance(rest[0], ast.Raise) or rest[0].exc is None:
        return len(rest) == 0
    exc = rest[0].exc
    return getattr(exc.func if isinstance(exc, ast.Call) else exc, "id", "") == "NotImplementedError"


def _says(node: Def) -> str:
    """What an empty body's NotImplementedError says, '' when it says nothing or the body is not empty."""
    if not _is_empty(node):
        return ""
    exc = node.body[-1].exc if isinstance(node.body[-1], ast.Raise) else None
    args = exc.args if isinstance(exc, ast.Call) else []
    return str(args[0].value) if args and isinstance(args[0], ast.Constant) else ""


def _called(node: Def) -> set[str]:
    """What the body calls, as written: `scale`, `Recipe.total`, `self.total` gives `total`."""
    out = set()
    for call in (n for n in ast.walk(node) if isinstance(n, ast.Call)):
        f = call.func
        if isinstance(f, ast.Name):
            out.add(f.id)
        elif isinstance(f, ast.Attribute):
            owner = f.value.id if isinstance(f.value, ast.Name) and f.value.id[:1].isupper() else ""
            out.add(f"{owner}.{f.attr}" if owner else f.attr)
    return out


def files(ws: Path) -> list[str]:
    """The project's own Python files: no tests, nothing of Loopsmith's, no installed packages."""
    out = []
    for f in sorted(ws.rglob("*.py")):
        rel = f.relative_to(ws)
        if not (set(rel.parts[:-1]) & IGNORE_DIRS or rel.parts[0] == PROTECTED or testfiles.is_test_file(str(rel))):
            out.append(rel.as_posix())
    return out


def read(ws: Path) -> list[Found]:
    """Every function of the project, in the order of its files. A file that does not parse has none."""
    raw: list[tuple[str, str, Def, list[str]]] = []
    for rel in files(ws):
        text = (ws / rel).read_text(errors="replace")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        raw += [(rel, symbol, node, text.split("\n")) for symbol, node in _defs(tree)]
    by_end: dict[str, list[str]] = {}  # `total`, `Recipe.total` -> the names it can stand for
    for rel, symbol, _, _ in raw:
        parts = symbol.split(".")
        for i in range(len(parts)):
            by_end.setdefault(".".join(parts[i:]), []).append(f"{rel}:{symbol}")
    out = []
    for rel, symbol, node, rows in raw:
        name, said = f"{rel}:{symbol}", CALLS.search(ast.get_docstring(node) or "")
        named = [x.strip(" `()") for x in said.group(1).split(",") if x.strip(" `()")] if said else []
        wanted = [*named, *sorted(_called(node) - set(named))]
        calls = [n for w in wanted for n in by_end.get(w, []) if n != name]
        out.append(Found(name, rel, symbol, "\n".join(rows[_first_line(node) - 1:_after_docstring(node)]),
                         _is_empty(node), tuple(dict.fromkeys(calls)),
                         tuple(w for w in named if w not in by_end), _first_line(node), int(node.end_lineno or 0),
                         _says(node)))
    return out


def source(text: str, symbol: str) -> str:
    """The function as it stands in its file, from its decorators to its last line."""
    node = _need(text, symbol)
    return "\n".join(text.split("\n")[_first_line(node) - 1:node.end_lineno])


def signatures(found: list[Found]) -> str:
    """The signatures of a system, file by file: what a body may call. The same text whatever stub is being filled."""
    out, file = [], ""
    for f in found:
        if f.file != file:
            file = f.file
            out.append(f"# {file}")
        out.append(f.signature)
    return "\n".join(out)


# ---- a body: what an answer gives, and where it goes

def body_of(text: str, symbol: str) -> str:
    """The body of a function as it stands in a file, without its docstring, not indented."""
    node = _need(text, symbol)
    return textwrap.dedent("\n".join(text.split("\n")[_after_docstring(node):node.end_lineno]))


def body_from(answer: str, symbol: str) -> str:
    """The body an answer gives for a stub. ValueError says why an answer is refused."""
    blocks = FENCE.findall(answer)  # the last one: an answer may reason first, or show the old body
    code = textwrap.dedent((blocks[-1] if blocks else answer).strip("\n"))
    short = symbol.split(".")[-1]
    own = find_def(code, short)
    if own is not None:  # it sent the signature too: only its body is taken, and nothing may stand beside it
        if any(isinstance(n, Def | ast.ClassDef) and n.name != short for n in ast.parse(code).body):
            raise ValueError(f"the answer holds another function or class beside {short}: send the body of {short} "
                             f"only")
        code = body_of(code, short)
    if not code.strip():
        raise ValueError("the answer holds no body")
    try:
        ast.parse("def _():\n" + textwrap.indent(code, "    "))
    except SyntaxError as e:
        raise ValueError(f"the body does not parse (its line {(e.lineno or 1) - 1}: {e.msg})") from e
    return code


def splice(text: str, symbol: str, body: str) -> str:
    """The file with this body in place of the function's: its signature and docstring stay as they are."""
    node = _need(text, symbol)
    rows = text.split("\n")
    rows[_after_docstring(node):node.end_lineno] = textwrap.indent(body, " " * (node.col_offset + 4)).split("\n")
    return "\n".join(rows)


def imports(text: str) -> list[str]:
    """The import statements at the top level of a module, each as it stands in the file. [] when it does not
    parse."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    return [seg for n in tree.body if isinstance(n, ast.Import | ast.ImportFrom)
            and (seg := ast.get_source_segment(text, n))]


def add_imports(text: str, lines: list[str]) -> str:
    """The module with these import statements, below the imports it has (below its docstring when it has none). One
    it has already is not added again."""
    have = set(imports(text))
    new = [ln for ln in dict.fromkeys(lines) if ln not in have]
    if not new:
        return text
    try:
        body = ast.parse(text).body
    except SyntaxError:
        return text
    last = [n for n in body if isinstance(n, ast.Import | ast.ImportFrom)]
    doc = body[:1] if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) else []
    at = (last[-1].end_lineno if last else doc[0].end_lineno if doc else 0) or 0
    rows = text.split("\n")
    rows[at:at] = new + ([""] if not last and at < len(rows) and rows[at].strip() else [])
    return "\n".join(rows)


def empty_body(name: str) -> str:
    return f'raise NotImplementedError("{MARK}{name}")'


def emptied(text: str, file: str, symbol: str) -> str:
    """The file with this function a stub again."""
    return splice(text, symbol, empty_body(f"{file}:{symbol}"))


def mark(ws: Path, only: set[str] | None = None) -> list[str]:
    """Write the empty bodies of the project so that each names its stub; with `only`, those of these stubs (an empty
    function that is no stub of the plan keeps what it says). Returns the files changed."""
    changed = []
    for rel in files(ws):
        text = old = (ws / rel).read_text(errors="replace")
        for symbol in [f.symbol for f in read_file(text, rel) if f.empty and (only is None or f.name in only)]:
            text = emptied(text, rel, symbol)
        if text != old:
            (ws / rel).write_text(text)
            changed.append(rel)
    return changed


def read_file(text: str, rel: str) -> list[Found]:
    """The functions of one file, without what they call."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    rows = text.split("\n")
    return [Found(f"{rel}:{s}", rel, s, "\n".join(rows[_first_line(n) - 1:_after_docstring(n)]), _is_empty(n), (), (),
                  _first_line(n), int(n.end_lineno or 0), _says(n)) for s, n in _defs(tree)]


def blocked_on(output: str, own: str = "") -> list[str]:
    """The empty stubs that the output of a command says it reached, without `own`."""
    return [n for n in dict.fromkeys(_MARKED.findall(output)) if n != own]
