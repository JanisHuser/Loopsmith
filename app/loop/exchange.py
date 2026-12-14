"""Exchange with other systems through the project's plugins (app/core/plugins.py): `take` imports what a source holds,
`give` writes a sink's files into the project whenever work is delivered (app/loop/delivery.py) or the user asks."""
from functools import partial
from pathlib import Path

from ..core import plugins, store
from ..project import borrow
from ..workspace import branches
from . import runner


def take(pid: str, name: str, save: bool) -> dict:
    """Import from plugin `name`. save=False only says what an import would do."""
    x = _on(pid, name, "source")
    assert x.plugin is not None
    try:
        given = x.plugin.read(plugins.run_of(pid, x))
    except Exception as e:  # whatever someone else's code raises
        raise ValueError(f"{x.plugin.title or name}: {e}") from e
    if not save:
        return borrow.apply(store.load(pid), name, given)
    if (given.requirements or given.stories) and runner.is_running(pid):
        raise ValueError("stop the loop before importing requirements")
    report = store.mutate(pid, lambda p: borrow.apply(p, name, given))
    store.git_commit(pid, f"import from {name}")
    store.emit(pid, "requirements", f"Imported from {x.plugin.title or name}: {len(report['created'])} new, "
                                    f"{len(report['updated'])} changed, {report['unchanged']} unchanged")
    return report


def give(pid: str, published: bool) -> list[str]:
    """Let every sink of the project write its files, and commit them. A sink that fails is reported and never stops
    the delivery. Returns the files written."""
    out: list[str] = []
    for x in plugins.active(pid):
        if "sink" in x.lends():
            out += plugins.attempt(pid, x.name, "export", partial(_write, pid, x, published), [])
    return out


def give_one(pid: str, name: str) -> list[str]:
    """The user asks for an export now. Nothing is pushed, so only a commit the remote has can be linked to."""
    if runner.is_running(pid):
        raise ValueError("the loop is running: it exports whenever it delivers")
    x = _on(pid, name, "sink")
    ws = store.workspace(pid)
    store.git_commit(pid, f"save before export to {name}")  # what it links to is the code as it is now
    try:
        return _write(pid, x, branches.on_remote(ws, branches.head(ws)))
    except Exception as e:  # whatever someone else's code raises
        raise ValueError(f"{name}: {e}") from e


def _on(pid: str, name: str, part: str) -> plugins.Loaded:
    x = next((x for x in plugins.active(pid) if x.name == name), None)
    if x is None:
        raise ValueError(f"plugin {name} is not switched on for this project")
    if part not in x.lends():
        raise ValueError(f"plugin {name} has no {part}")
    return x


def _target(ws: Path, folder: str, rel: str) -> Path:
    """Where a sink's file goes; never outside its own folder, also not through a link."""
    base = (ws / folder).resolve()
    target = (base / rel).resolve()
    if ws.resolve() not in base.parents or base not in target.parents:
        raise ValueError(f"{rel}: outside {folder}")
    return target


def _write(pid: str, x: plugins.Loaded, published: bool) -> list[str]:
    assert x.plugin is not None
    ws, folder = store.workspace(pid), x.plugin.folder
    files = x.plugin.write(plugins.run_of(pid, x, branches.head(ws), published))
    targets = {rel: _target(ws, folder, rel) for rel in files}  # all of them, before the first is written
    before = plugins.states(pid).get(x.name, {}).get("written") or []
    for rel in before:
        if rel not in files:
            _target(ws, folder, rel).unlink(missing_ok=True)
    for rel, target in targets.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(files[rel])
    store.mutate(pid, lambda p: p["plugins"][x.name].update(written=sorted(files)))
    store.git_commit(pid, f"export to {x.name}")
    store.emit(pid, "info", f"{x.plugin.title or x.name}: {len(files)} file(s) written to {folder}/")
    return [f"{folder}/{rel}" for rel in files]
