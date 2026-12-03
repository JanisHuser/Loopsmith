"""Building: one Builder run (app/agents/builder.py) per task, ticket or fix, committed, with its report; disputed
checks go to the Verifier afterwards."""
from ..agents import builder
from ..core import store
from ..workspace import branches
from ..workspace.shell import PROTECTED
from . import acceptance, runner


def run_builder(pid: str, stop_ev, role: str, instruction: str, focus: list[str] | None = None,
                squash: bool | None = None, ref: tuple[str, str] | None = None) -> dict:
    """One builder agent run, committed. squash: fold everything the agent committed into that one commit
    (default: for fix agents). The result carries the worker's report, with the files the commit changed."""
    lines = instruction.splitlines() or [""]
    ticket = next((ln[ln.index("TICKET ") + 7:] for ln in lines if "TICKET " in ln), "")  # "TKT-3 (bug): title"
    fixer = role.startswith("fixer:")
    runner.step(pid, "fixer" if fixer else "worker",
                f"{'Fixer' if fixer else 'Worker'}: "
                f"{ticket[:140] if ticket else role.split(':', 1)[-1] + ': ' + lines[0][:120]}")
    if ref is None and focus and len(focus) == 1:
        ref = ("story", focus[0])
    ws = store.workspace(pid)
    base = branches.head(ws)
    res, tb, disputes = builder.build(pid, role, instruction, focus, ref, should_stop=stop_ev.is_set,
                                      meter=runner.meter(store.load(pid)))
    runner.check(stop_ev)
    store.emit(pid, "summary", res["result"][:3000], role=role)
    if fixer if squash is None else squash:  # exactly one commit for this piece of work
        branches.squash_since(ws, base)
    store.git_commit(pid, f"{role}: {res['result'][:60]}")
    res["report"] = {**(tb.report or {"summary": res["result"][:2000]}),
                     "files_changed": [x for x in branches.changed_files(ws, base)
                                       if not x.startswith(PROTECTED + "/")]}  # not Loopsmith's bookkeeping
    if disputes:
        acceptance.resolve_disputes(pid, stop_ev, disputes)
    return res


def initial_build(pid: str, stop_ev) -> None:
    """Build the plan's tasks in order (the non-sprint build mode)."""
    p = store.load(pid)
    for t in p["plan"]["tasks"]:
        if t.get("done"):
            continue
        runner.phase(pid, "building", f"Building {t['id']}: {t['title']}")
        run_builder(pid, stop_ev, f"builder:{t['id']}",
                    f"{t['id']}: {t['title']}\n{t['details']}\nServes: {', '.join(t['requirements'])}",
                    focus=t["requirements"])
        p = store.load(pid)
        for tt in p["plan"]["tasks"]:
            if tt["id"] == t["id"]:
                tt["done"] = True
        store.save(p)
    store.update(pid, built=True)
