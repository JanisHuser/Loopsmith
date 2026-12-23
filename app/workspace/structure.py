"""Structure rules: where things live, how they are named, which code may import which.

Deterministic (no LLM). Used twice:
  - validate_layout(paths, rules)  on the planner's file layout, before the plan is accepted
  - check(workspace, rules)        on the real files, in every verification round

Rule syntax: one rule per line, `#` starts a comment.
  require: README.md, src/            must exist (trailing / = directory)
  forbid:  *.bak, src/**/test_*.py    must not exist
  tests:   tests/**, src/**/*.test.*  test files may only live here
  naming:  files=snake_case dirs=kebab-case
  layers:  api -> services -> db      a layer may import layers to its right, never to its left
  max:     depth=4 files_per_dir=20
  ignore:  vendor/**, migrations/**
"""
import posixpath
import re
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..project import requirement_files, system_files

# Loopsmith's own files in a project keep Loopsmith's format, whatever the project's rules say about names and places.
OWN = (requirement_files.ROOT + "/", system_files.ROOT + "/")
SKIP_DIRS = {".git", ".loopsmith", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".pytest_cache",
             ".mypy_cache", ".ruff_cache", "target", ".next", ".idea", ".vscode", "coverage", "htmlcov"}
SOURCE_EXT = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".go", ".rs", ".java", ".kt", ".rb", ".php", ".cs",
              ".vue", ".svelte"}
# File stems that follow their ecosystem's convention, not the project's naming rule.
NAMING_EXEMPT = {"__init__", "__main__", "conftest", "setup", "manage", "index", "main", "README", "LICENSE",
                 "Dockerfile", "Makefile", "App", "vite", "eslint", "jest", "vitest", "webpack", "tsconfig",
                 "package", "next-env", "postcss", "tailwind", "babel", "rollup", "prettier"}
TEST_FILE = re.compile(r"(^test_.*\.py$|_test\.(py|go)$|\.(test|spec)\.[cm]?[jt]sx?$)")
STYLES = {
    "snake_case": re.compile(r"^_{0,2}[a-z0-9]+(_[a-z0-9]+)*_{0,2}$"),
    "kebab-case": re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$"),
    "camelCase": re.compile(r"^[a-z][a-zA-Z0-9]*$"),
    "PascalCase": re.compile(r"^[A-Z][a-zA-Z0-9]*$"),
}
KNOWN = ("require", "forbid", "tests", "naming", "layers", "max", "ignore")


@dataclass
class Rules:
    require: list[str] = field(default_factory=list)
    forbid: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)
    naming: dict[str, str] = field(default_factory=dict)
    layers: list[list[str]] = field(default_factory=list)
    max: dict[str, int] = field(default_factory=dict)
    ignore: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def empty(self) -> bool:
        return not any((self.require, self.forbid, self.tests, self.naming, self.layers, self.max))


def _items(s: str) -> list[str]:
    return [x.strip() for x in s.split(",") if x.strip()]


def _pairs(s: str) -> dict[str, str]:
    return dict(kv.split("=", 1) for kv in s.split() if "=" in kv)


def parse_rules(text: str) -> Rules:
    """Later lines add to earlier ones, so preset + extra rules can simply be concatenated."""
    r = Rules()
    for n, raw in enumerate((text or "").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        key, _, val = line.partition(":")
        key = key.strip().lower()
        if key not in KNOWN or not _:
            r.errors.append(f"line {n}: unknown rule {line!r} (use {', '.join(KNOWN)})")
            continue
        if key in ("require", "forbid", "tests", "ignore"):
            getattr(r, key).extend(_items(val))
        elif key == "naming":
            for k, v in _pairs(val).items():
                if k not in ("files", "dirs") or (v not in STYLES and v != "any"):
                    r.errors.append(f"line {n}: naming {k}={v}: use files=/dirs= with {', '.join(STYLES)} or any")
                else:
                    r.naming[k] = v
        elif key == "layers":
            chain = [x.strip().strip("/") for x in val.split("->") if x.strip()]
            if len(chain) < 2:
                r.errors.append(f"line {n}: layers needs at least two layers: a -> b")
            else:
                r.layers.append(chain)
        elif key == "max":
            for k, v in _pairs(val).items():
                if k not in ("depth", "files_per_dir") or not v.isdigit():
                    r.errors.append(f"line {n}: max {k}={v}: use depth=N files_per_dir=N")
                else:
                    r.max[k] = int(v)
    return r


@lru_cache(maxsize=512)
def _glob_rx(pattern: str) -> re.Pattern:
    """gitignore-like globs: `**` spans directories, `*` stays in one, a pattern without `/` matches any basename."""
    p = pattern.strip().lstrip("./")
    anchored = "/" in p.rstrip("/")
    out, i = "", 0
    while i < len(p):
        if p.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif p.startswith("**", i):
            out, i = out + ".*", i + 2
        elif p[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif p[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(p[i]), i + 1
    if p.endswith("/"):
        out += ".*"
    return re.compile(("^" if anchored else r"^(?:.*/)?") + out + "$")


def match(path: str, pattern: str) -> bool:
    return bool(_glob_rx(pattern).match(path))


def _f(rule: str, file: str, message: str, line: int | None = None) -> dict:
    return {"category": "structure", "rule": rule, "file": file, "line": line, "message": message}


def is_test_file(path: str) -> bool:
    return bool(TEST_FILE.search(posixpath.basename(path)))


# --------------------------------------------------------------------------- checks on a list of paths
def _check_paths(files: list[str], rules: Rules, exists_dir) -> list[dict]:
    out = []
    files = [f for f in files if not f.startswith(OWN) and not any(match(f, g) for g in rules.ignore)]
    for req in rules.require:
        if req.endswith("/"):
            if not exists_dir(req.rstrip("/")):
                out.append(_f("require", req, f"required directory {req} is missing"))
        elif not any(f == req.lstrip("./") or match(f, req) for f in files):
            out.append(_f("require", req, f"required file {req} is missing"))
    for f in files:
        hit = next((g for g in rules.forbid if match(f, g)), None)
        if hit:
            out.append(_f("forbid", f, f"{f} matches forbidden pattern {hit}"))
        if rules.tests and is_test_file(f) and not any(match(f, g) for g in rules.tests):
            out.append(_f("tests", f, f"test file outside the test locations ({', '.join(rules.tests)})"))
    out += _naming(files, rules)
    depth = rules.max.get("depth")
    if depth:
        seen = set()
        for f in files:
            d = posixpath.dirname(f)
            if d and d.count("/") + 1 > depth and d not in seen:
                seen.add(d)
                out.append(_f("depth", d, f"directory nesting {d.count('/') + 1} exceeds max depth {depth}"))
    return out


def _naming(files: list[str], rules: Rules) -> list[dict]:
    out, seen_dirs = [], set()
    fstyle, dstyle = rules.naming.get("files", "any"), rules.naming.get("dirs", "any")
    for f in files:
        name = posixpath.basename(f)
        stem, ext = name.split(".", 1)[0], posixpath.splitext(name)[1]
        checked = fstyle != "any" and ext in SOURCE_EXT and stem and stem not in NAMING_EXEMPT
        if checked and not STYLES[fstyle].match(stem):
            out.append(_f("naming", f, f"file name '{stem}' is not {fstyle}"))
        if dstyle != "any":
            parts = posixpath.dirname(f).split("/") if "/" in f else []
            for i, part in enumerate(parts):
                d = "/".join(parts[: i + 1])
                if d in seen_dirs or part.startswith((".", "__")) or part in SKIP_DIRS:
                    continue
                seen_dirs.add(d)
                if not STYLES[dstyle].match(part):
                    out.append(_f("naming", d, f"directory name '{part}' is not {dstyle}"))
    return out


def validate_layout(paths: list[str], rules: Rules) -> list[dict]:
    """Check a planned layout (file paths, directories end with /) before any code exists."""
    norm = [p.strip().lstrip("./") for p in paths if p and p.strip()]
    files = [p for p in norm if not p.endswith("/")]
    dirs = {p.rstrip("/") for p in norm if p.endswith("/")}
    for f in files:
        parts = f.split("/")[:-1]
        dirs.update("/".join(parts[: i + 1]) for i in range(len(parts)))
    return _check_paths(files, rules, lambda d: d in dirs)


GENERIC = {x.lower() for x in NAMING_EXEMPT} | {
    "models", "schemas", "routes", "views", "urls", "admin", "apps", "utils", "helpers", "config", "settings", "types",
    "constants", "exceptions", "errors", "dependencies", "deps", "base", "common", "core", "api", "app", "database",
    "db", "service", "services", "router", "routers", "handlers", "middleware", "mod", "lib"}
TWIN = ("{path} would be a second module named like {twins}. Two modules for one thing is how an app ends up with two "
        "models that disagree about a field. Change the existing one (read it first) and import it where it is "
        "needed.")


def twins(files: list[str], path: str) -> list[str]:
    """The source files among `files` that carry the name of the new file `path` in another directory: the recipe
    manager grew src/models/vendor.py beside src/app/db/models.py and src/repositories/ beside src/app/db/, and its
    vendor route passed a field to a model that did not have it (seven criteria failed on that one answer). Names
    every package has (__init__, models, utils, ...) and test files are no twins."""
    p = path.replace("\\", "/").lstrip("./")
    name, ext = Path(p).stem, Path(p).suffix
    if ext not in SOURCE_EXT or name.lower() in GENERIC or is_test_file(p) or set(p.split("/")[:-1]) & SKIP_DIRS:
        return []
    return [f for f in files if f != p and Path(f).stem == name and Path(f).suffix == ext and not is_test_file(f)]


STRAY = ("{path} would start `{top}/`, a directory the project has no code in. Its code lives under {roots}: put the "
         "file there, in the package that fits, and extend a module that exists before you create one.")


def _code(files: list[str]) -> list[str]:
    return [f for f in files if "/" in f and Path(f).suffix in SOURCE_EXT and not is_test_file(f)
            and not set(f.split("/")[:-1]) & SKIP_DIRS]


def stray(files: list[str], path: str) -> list[str]:
    """Where the project's code lives, when the new source file `path` would start a top-level directory that has
    none (less than a tenth of it counts as none: one stray file does not make a home); [] otherwise, also for a
    project with hardly any code, a test, a file at the top, or a language the project has no file of yet. The recipe
    manager's app is in src/app/; 25 open tickets named recipes/, sync/, db/, auth/ and user/ at the
    top, and 20 of two others app/."""
    p = path.replace("\\", "/").lstrip("./")
    code = _code(files)
    if len(code) < 3 or p not in _code([p]) or Path(p).suffix not in {Path(f).suffix for f in code}:
        return []
    if sum(1 for f in code if f.split("/")[0] == p.split("/")[0]) * 10 >= len(code):
        return []
    roots: dict[str, int] = {}
    for f in code:
        parts = f.split("/")
        root = "/".join(parts[:2]) if parts[0] in ("src", "lib", "pkg") and len(parts) > 2 else parts[0]
        roots[root] = roots.get(root, 0) + 1
    return [f"{r}/" for r, _ in sorted(roots.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]


def misplaced(files: list[str], path: str) -> str:
    """Why the new source file `path` does not belong where it is named ('' when it does): it would be a second
    module of an existing name (twins), or start a directory outside the project's code (stray)."""
    p = path.replace("\\", "/").lstrip("./")
    if found := twins(files, p):
        return TWIN.format(path=p, twins=", ".join(dict.fromkeys(found[:4])))
    if roots := stray(files, p):
        return STRAY.format(path=p, top=p.split("/")[0], roots=", ".join(roots))
    return ""


def check_path(path: str, rules: Rules) -> list[dict]:
    """Rules one new file can break on its own (forbid, test location, naming, depth). For write-time warnings."""
    single = Rules(forbid=rules.forbid, tests=rules.tests, naming=rules.naming,
                   max={"depth": rules.max.get("depth", 0)}, ignore=rules.ignore)
    p = path.replace("\\", "/").lstrip("./")
    if set(p.split("/")[:-1]) & SKIP_DIRS:
        return []
    return _check_paths([p], single, lambda d: True)


# --------------------------------------------------------------------------- checks on the workspace
def list_files(ws: Path) -> list[str]:
    """Tracked + untracked files, honouring .gitignore; falls back to a plain walk."""
    try:
        r = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ws, capture_output=True, text=True,
                           timeout=30)
        if r.returncode == 0:
            files = r.stdout.splitlines()
            return sorted(f for f in files if not set(f.split("/")[:-1]) & SKIP_DIRS and (ws / f).is_file())
    except (OSError, subprocess.SubprocessError):
        pass
    out = []
    for f in ws.rglob("*"):
        rel = f.relative_to(ws).as_posix()
        if f.is_file() and not set(rel.split("/")[:-1]) & SKIP_DIRS:
            out.append(rel)
    return sorted(out)


def check(ws: Path, rules: Rules, files: list[str] | None = None) -> list[dict]:
    files = [f for f in (files if files is not None else list_files(ws)) if not f.startswith(OWN)]
    out = _check_paths(files, rules, lambda d: (ws / d).is_dir())
    per_dir = rules.max.get("files_per_dir")
    if per_dir:
        counts: dict[str, int] = {}
        for f in files:
            counts[posixpath.dirname(f) or "."] = counts.get(posixpath.dirname(f) or ".", 0) + 1
        out += [_f("files_per_dir", d, f"{n} files in one directory (max {per_dir})")
                for d, n in sorted(counts.items()) if n > per_dir and d != "."]
    for chain in rules.layers:
        out += _layers(ws, files, chain)
    return out


PY_IMPORT = re.compile(r"^\s*(?:from\s+(\.*[\w.]*)\s+import|import\s+([\w.]+))", re.M)
JS_IMPORT = re.compile(r"""(?:\bfrom\s*|\brequire\(\s*|\bimport\(\s*|^\s*import\s+)['"]([^'"]+)['"]""", re.M)


def _layer_of(path: str, chain: list[str]) -> int | None:
    for i, layer in enumerate(chain):
        if "/" in layer:
            if path == layer or path.startswith(layer + "/"):
                return i
        elif layer in path.split("/")[:-1] or posixpath.splitext(posixpath.basename(path))[0] == layer:
            return i
    return None


def _imports(f: str, text: str) -> list[tuple[int, str]]:
    """(line, imported path-ish) for each import, resolved relative to the file where possible."""
    out = []
    if f.endswith(".py"):
        pkg = posixpath.dirname(f)
        for m in PY_IMPORT.finditer(text):
            mod = m.group(1) if m.group(1) is not None else m.group(2)
            line = text.count("\n", 0, m.start()) + 1
            dots = len(mod) - len(mod.lstrip("."))
            rest = mod.lstrip(".").replace(".", "/")
            if dots:
                base = pkg
                for _ in range(dots - 1):
                    base = posixpath.dirname(base)
                out.append((line, posixpath.join(base, rest) if rest else base))
            else:
                out.append((line, rest))
    elif posixpath.splitext(f)[1] in SOURCE_EXT:
        for m in JS_IMPORT.finditer(text):
            spec = m.group(1)
            line = text.count("\n", 0, m.start()) + 1
            if spec.startswith("."):
                spec = posixpath.normpath(posixpath.join(posixpath.dirname(f), spec))
            out.append((line, spec.lstrip("@/").lstrip("~/")))
    return out


def _layers(ws: Path, files: list[str], chain: list[str]) -> list[dict]:
    out = []
    for f in files:
        me = _layer_of(f, chain)
        if me is None or posixpath.splitext(f)[1] not in SOURCE_EXT or is_test_file(f):
            continue
        try:
            text = (ws / f).read_text(errors="replace")
        except OSError:
            continue
        for line, target in _imports(f, text):
            other = _layer_of(target + "/x", chain)
            if other is not None and other < me:
                out.append(_f("layers", f, f"layer '{chain[me]}' must not import from '{chain[other]}' "
                                           f"(allowed direction: {' -> '.join(chain)})", line))
    return out


def format_findings(findings: list[dict], limit: int = 40) -> str:
    lines = [f"- {x['file']}{':' + str(x['line']) if x.get('line') else ''} "
             f"[{x['category']}/{x['rule']}] {x['message']}" for x in findings[:limit]]
    if len(findings) > limit:
        lines.append(f"- … and {len(findings) - limit} more")
    return "\n".join(lines)
