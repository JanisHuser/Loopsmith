"""A system's layers (`## Layers` of its file, top to bottom) held against the code of its stubs: every file with a stub
lies in a layer, and imports only from its own layer and those below. A layer is a folder or a module of that name;
several packages on one line are one layer. Python only, read from the source: nothing is imported."""
import ast
from pathlib import Path


def parse(lines: list[str]) -> list[set[str]]:
    """["api", "domain, storage"] -> [{"api"}, {"domain", "storage"}]"""
    return [{_name(x) for x in line.split(",") if x.strip()} for line in lines]


def _name(text: str) -> str:
    return text.strip().strip("`").lower().replace("-", "_")


def _module(rel: str) -> tuple[str, ...]:
    """src/app/api/routes.py -> ("src", "app", "api", "routes"); a package is its folder."""
    parts = Path(rel).with_suffix("").parts
    return parts[:-1] if parts[-1] == "__init__" else parts


def _layer(module: tuple[str, ...], layers: list[set[str]]) -> int | None:
    """The layer a module is in: the innermost part of its path that names one."""
    return next((i for part in reversed(module) for i, names in enumerate(layers) if _name(part) in names), None)


def _imported(rel: str, source: str) -> list[tuple[str, ...]]:
    """Every module or name the file imports, as a path; a relative import from the file's own package."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    here, out = Path(rel).parent.parts, []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out += [tuple(a.name.split(".")) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            base = here[:len(here) - n.level + 1] if n.level else ()
            path = (*base, *(n.module.split(".") if n.module else ()))
            out += [(*path, a.name) for a in n.names]
    return out


def _ours(target: tuple[str, ...], modules: set[tuple[str, ...]]) -> tuple[str, ...] | None:
    """The project's module an import names: `app.api.routes`, or `app.api` with the name `routes` or `add`."""
    for path in (target, target[:-1]):
        if path and (hit := next((m for m in modules if m[-len(path):] == path), None)):
            return hit
    return None


def problems(files: list[str], ws: Path, lines: list[str]) -> list[str]:
    """What the files with stubs of a system do against its layers. files: workspace-relative."""
    layers = parse(lines)
    if not layers:
        return []
    names = "; ".join(lines)
    modules = {_module(str(f.relative_to(ws))) for f in ws.rglob("*.py")
               if not any(p.startswith(".") for p in f.relative_to(ws).parts)}
    out = []
    for rel in sorted(set(files)):
        at = _layer(_module(rel), layers)
        if at is None:
            out.append(f"{rel} is in no layer of its system: move its stubs into a folder or module of one of them "
                       f"({names})")
            continue
        for target in _imported(rel, (ws / rel).read_text(errors="replace")):
            ours = _ours(target, modules)
            other = _layer(ours, layers) if ours else None
            if ours and other is not None and other < at:
                out.append(f"{rel} (layer {lines[at]}) imports {'.'.join(target)} from the layer {lines[other]} above "
                           f"it: a layer imports only from its own and those below ({names})")
    return list(dict.fromkeys(out))
