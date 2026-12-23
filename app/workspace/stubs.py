"""Stubs in a project's Python code (no LLM): the functions a designer left empty, what each calls, the body a model
answered with, and putting that body into the file.

A stub is a function or method whose body, after its docstring, is `raise NotImplementedError`. Its name is its file
and symbol: `recipes/scale.py:Scaler.scale`. An empty body cannot show what it will call, so the designer says it in
a contract line above the function: `# @calls to_grams, Recipe.total` (contracts.py; a stub designed before those
lines says it in the last line of its docstring, `Calls: to_grams`). Once a body is there, what it calls is read
from it too. Code writes every empty body as `raise NotImplementedError("stub: <name>")` (mark), so the output of a
test that reaches an empty stub names it (blocked_on).

Python only; TypeScript stubs are not read yet.
"""
import ast
import re
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from . import contracts, testfiles
from .shell import IGNORE_DIRS, PROTECTED

MARK = "stub: "
COMMENT = "#"  # what a line comment begins with: the contract lines of a function are such comments
FENCE = re.compile(r"```[\w+-]*\n(.*?)```", re.S)
CALLS = re.compile(r"^\s*Calls:\s*(.+?)\s*$", re.M)
_MARKED = re.compile(re.escape(MARK) + r"([\w./-]+\.py:[\w.]+)")
Def = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class Found:
    name: str  # file:symbol
    file: str  # workspace-relative
    symbol: str  # Class.method, or the function's name
    signature: str  # from its contract lines and decorators to the end of its docstring, as in the file
    empty: bool
    calls: tuple[str, ...]  # the names of the project's functions it calls, or says it will call
    unknown: tuple[str, ...]  # what it says it calls that the project does not have
    first: int  # its lines in the file, from 1
    last: int
    says: str = ""  # what the NotImplementedError of an empty body says ("not implemented yet (F1)")
    contract: contracts.Contract = field(default_factory=contracts.Contract)  # what its contract lines state
    docstring_calls: bool = False  # it names what it calls in a `Calls:` line of its docstring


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


def _contract(node: Def, rows: list[str]) -> contracts.Contract:
    return contracts.above(rows, _first_line(node), COMMENT)


def _top(node: Def, rows: list[str]) -> int:
    """The line a function starts on with all that belongs to its signature: its contract lines, else its first
    decorator, else its `def`."""
    return _contract(node, rows).first or _first_line(node)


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
        contract = _contract(node, rows)
        named = list(contract.calls) or (
            [x.strip(" `()") for x in said.group(1).split(",") if x.strip(" `()")] if said else [])
        top = contract.first or _first_line(node)
        wanted = [*named, *sorted(_called(node) - set(named))]
        calls = [n for w in wanted for n in by_end.get(w, []) if n != name]
        out.append(Found(name, rel, symbol, "\n".join(rows[top - 1:_after_docstring(node)]),
                         _is_empty(node), tuple(dict.fromkeys(calls)),
                         tuple(w for w in named if w not in by_end), top, int(node.end_lineno or 0),
                         _says(node), contract, bool(said)))
    return out


def source(text: str, symbol: str) -> str:
    """The function as it stands in its file, from its contract lines and decorators to its last line."""
    node, rows = _need(text, symbol), text.split("\n")
    return "\n".join(rows[_top(node, rows) - 1:node.end_lineno])


SIGNATURES_MAX = 24_000  # characters of signatures a call gets; a small project's all fit


def signatures(found: list[Found], near: str = "") -> str:
    """The signatures of a system, file by file: what a body may call. The same text whatever stub is being filled, as
    long as they all fit (SIGNATURES_MAX). In a larger project those around the stub `near`: its own file, what it
    calls, and the files of what it calls."""
    text = _said(found)
    if len(text) <= SIGNATURES_MAX or not near:
        return text
    me = next((f for f in found if f.name == near), None)
    called = {n for n in (me.calls if me else ())}
    files_ = {near.split(":")[0], *(n.split(":")[0] for n in called)}
    first = [f for f in found if f.name in called or f.file == near.split(":")[0]]
    around = [f for f in found if f.file in files_]
    for part in (around, first):
        if len(text := _said(part)) <= SIGNATURES_MAX:
            break
    return (f"{text[:SIGNATURES_MAX]}\n# (of {len(found)} functions only those around this one are shown; name any "
            f"other in your answer when the body needs it)")


def _said(found: list[Found]) -> str:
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


def passes_on(text: str, symbol: str) -> bool:
    """Whether the body of this function calls something the file defines or imports by name (`from x import y`):
    what wiring does, seen in one file alone."""
    tree = ast.parse(text)
    known = {s.split(".")[-1] for s, _ in _defs(tree)} - {symbol.split(".")[-1]}
    known |= {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    return bool({c.split(".")[-1] for c in _called(_need(text, symbol))} & known)


def untyped(text: str, symbol: str) -> list[str]:
    """What the signature of this function leaves without a type: its parameters (not self or cls) and what it
    returns."""
    node = _need(text, symbol)
    a = node.args
    params = [*a.posonlyargs, *a.args, *a.kwonlyargs, *([a.vararg] if a.vararg else []),
              *([a.kwarg] if a.kwarg else [])]
    out = [f"the parameter {x.arg}" for x in params if x.annotation is None and x.arg not in ("self", "cls")]
    return out + (["what it returns"] if node.returns is None else [])


def bodies(text: str, rel: str) -> dict[str, int]:
    """What one file holds as code that does something, each with its lines: the functions with a body, by symbol,
    and under `__main__` the block that runs the file as a program. A file that does not parse holds none."""
    def count(body: str) -> int:
        return len([ln for ln in body.splitlines() if ln.strip()])

    out = {f.symbol: count(body_of(text, f.symbol)) for f in read_file(text, rel) if not f.empty}
    rows = text.split("\n")
    for i, row in enumerate(rows):
        if _MAIN.match(row):
            rest = rows[i + 1:]
            end = next((k for k, r in enumerate(rest) if r.strip() and not r.startswith((" ", "\t"))), len(rest))
            out["__main__"] = count("\n".join(rest[:end]))
    return out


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
    return [Found(f"{rel}:{s}", rel, s, "\n".join(rows[_top(n, rows) - 1:_after_docstring(n)]), _is_empty(n), (), (),
                  _top(n, rows), int(n.end_lineno or 0), _says(n), _contract(n, rows),
                  bool(CALLS.search(ast.get_docstring(n) or ""))) for s, n in _defs(tree)]


def contract_problems(ws: Path) -> list[str]:
    """What stands in the project's files as a contract line and is none: a line with a tag there is not, a refusal
    that does not say when, a line that belongs to no function. Each with what to write instead."""
    out = []
    for rel in files(ws):
        text = (ws / rel).read_text(errors="replace")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        rows, nodes = text.split("\n"), _defs(tree)
        for symbol, node in nodes:
            out += [f"{rel}:{symbol}: {problem}" for problem in _contract(node, rows).problems]
        starts = {_first_line(node) for _, node in nodes}
        out += [f"{rel} line {n}: `{row}` belongs to no function: what follows it is `{_next(rows, n)[:60]}`. "
                + (IN_A_BLOCK if _MAIN.match(_next(rows, n)) else ABOVE)
                for n, row in contracts.detached(rows, COMMENT, starts)]
    return out


def head(found: Found) -> str:
    """The first line of a function as it stands in its file, under its contract lines: a decorator, or its `def`.
    A contract line is written directly before it."""
    rows = (r.strip() for r in found.signature.split("\n"))
    return next((r for r in rows if r and not r.startswith(COMMENT)), "")


ABOVE = ("A contract line is the line directly before the first line of its function (above its decorators), with "
         "no empty line in between, and never the first line of a file: delete it here, and write it there")
# An 8B put `# @serves` above `if __name__ == "__main__":` three times: that block is where its program starts.
IN_A_BLOCK = ("It stands above the block that runs the program, and a block is no function: nobody can fill or test "
              "it. Put what the block does into a function of its own (typed, with a docstring and an empty body), "
              "write the contract line directly above that function, and leave the block one line that calls it")
_MAIN = re.compile(r"""^if\s+__name__\s*==\s*['"]__main__['"]\s*:""")


def _next(rows: list[str], n: int) -> str:
    """What the comment block of line `n` (from 1) ends at: the next line that is no comment and not empty."""
    return next((r.strip() for r in rows[n:] if r.strip() and not r.strip().startswith(COMMENT)), "")


def blocked_on(output: str, own: str = "") -> list[str]:
    """The empty stubs that the output of a command says it reached, without `own`."""
    return [n for n in dict.fromkeys(_MARKED.findall(output)) if n != own]
