"""Merge conflicts during a job: the resolver the runner hands to app/workspace/branches.py for every job, so a
merge that conflicts in project code is resolved by the merge agent (app/agents/merger.py) instead of failing the
loop. Chats (.loopsmith/sessions/) and the bookkeeping mirror are settled by branches.py itself."""
from pathlib import Path

from ..agents import merger
from ..core import store
from ..workspace import branches
from . import runner


def resolver(pid: str, stop_ev) -> branches.Resolver:
    """The resolver for one job of project `pid`."""

    def resolve(ws: Path, source: str, files: list[str]) -> None:
        runner.check(stop_ev)
        target = branches.current_branch(ws)
        orch = None if store.lane(pid) else store.load(pid).get("orch")  # a lane's next step replaces its own
        runner.step(pid, "merge", f"Resolving merge conflicts: {source} into {target}")
        store.emit(pid, "info", f"Merging {source} into {target} conflicts in {', '.join(files)}: "
                                f"the merge agent resolves them")
        res = merger.resolve(pid, ws, source, target, files, should_stop=stop_ev.is_set,
                             meter=runner.meter(store.load(pid)))
        runner.check(stop_ev)
        left = branches.unresolved(ws, files)
        if left:
            raise RuntimeError(f"the merge agent left conflicts in {', '.join(left)}: {str(res.get('result'))[:300]}")
        store.emit(pid, "info", f"Merge conflicts resolved ({source} into {target}): {str(res.get('result'))[:500]}",
                   role="merger")
        if orch:
            store.update(pid, orch=orch)  # back to the step the merge interrupted

    return resolve
