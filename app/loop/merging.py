"""Merge conflicts during a job: the resolver the runner hands to app/workspace/branches.py for every job, so a
merge that conflicts in project code is resolved by the merge agent (app/agents/merger.py) instead of failing the
loop. Chats (.loopsmith/sessions/) and the bookkeeping mirror are settled by branches.py itself."""
from pathlib import Path

from ..agents.merger import Merger
from ..core import store
from ..workspace import branches, syntax
from . import runner

REPAIRS = 1  # more runs of the merge agent when the files it resolved no longer parse


def resolver(pid: str, stop_ev) -> branches.Resolver:
    """The resolver for one job of project `pid`."""

    def resolve(ws: Path, source: str, files: list[str]) -> None:
        runner.check(stop_ev)
        target = branches.current_branch(ws)
        orch = None if store.lane(pid) else store.load(pid).get("orch")  # a lane's next step replaces its own
        runner.step(pid, "merge", f"Resolving merge conflicts: {source} into {target}")
        store.emit(pid, "info", f"Merging {source} into {target} conflicts in {', '.join(files)}: "
                                f"the merge agent resolves them")
        res = Merger(pid, ws, source, target, files, should_stop=stop_ev.is_set,
                     meter=runner.meter(store.load(pid))).run()
        runner.check(stop_ev)
        left = branches.unresolved(ws, files)
        if left:
            raise RuntimeError(f"the merge agent left conflicts in {', '.join(left)}: {str(res.get('result'))[:300]}")
        broken = _repair(pid, stop_ev, ws, source, target, files)
        if broken:  # the gates fail on it and send it to the workers; the merge itself goes on
            store.emit(pid, "warn", f"Merging {source} into {target}: these files still do not parse:\n"
                                    f"{syntax.text(broken)}", role="merger")
        store.emit(pid, "info", f"Merge conflicts resolved ({source} into {target}): {str(res.get('result'))[:500]}",
                   role="merger")
        if orch:
            store.update(pid, orch=orch)  # back to the step the merge interrupted

    return resolve


def _repair(pid: str, stop_ev, ws: Path, source: str, target: str, files: list[str]) -> dict[str, str]:
    """The resolved files that do not parse go back to the merge agent with what is wrong (REPAIRS times). Returns
    what still does not parse."""
    broken = syntax.errors(ws, files)
    for _ in range(REPAIRS):
        if not broken:
            break
        store.emit(pid, "info", f"Merging {source} into {target} left files that do not parse:\n"
                                f"{syntax.text(broken)}\nThe merge agent repairs them", role="merger")
        Merger(pid, ws, source, target, list(broken), problems=syntax.text(broken), should_stop=stop_ev.is_set,
               meter=runner.meter(store.load(pid))).run()
        runner.check(stop_ev)
        broken = syntax.errors(ws, files)
    return broken
