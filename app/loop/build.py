"""Building: one Builder run (app/agents/builder.py) per task, ticket or fix, committed, with its report."""
from functools import partial

from ..agents.builder import Builder
from ..core import store
from ..project import tickets
from ..workspace import branches, commits
from ..workspace.shell import PROTECTED
from . import acceptance, finish_gate, runner, stubfill


def run_builder(pid: str, stop_ev, role: str, instruction: str, focus: list[str] | None = None,
                squash: bool | None = None, ref: tuple[str, str] | None = None) -> dict:
    """One builder agent run, committed. squash: fold everything the agent committed into that one commit
    (default: for fix agents). The result carries the worker's report, with the files the commit changed."""
    lines = instruction.splitlines() or [""]
    ticket = next((ln[ln.index("TICKET ") + 7:] for ln in lines if "TICKET " in ln), "")  # "TKT-3 (bug): title"
    fixer = role.startswith("fixer:")  # fix iterations of the build mode without features
    runner.step(pid, "fixer" if fixer else "worker",
                f"{'Fixer' if fixer else 'Worker'}: "
                f"{ticket[:140] if ticket else role.split(':', 1)[-1] + ': ' + lines[0][:120]}")
    if ref is None and focus and len(focus) == 1:
        ref = ("story", focus[0])
    ws = store.workspace(pid)
    base = branches.head(ws)
    tid = ref[1] if ref is not None and ref[0] == "ticket" else ""
    gate = _finish_gate(pid, tid) if tid else None
    p = store.load(pid)
    design = stubfill.worker_disputes(pid, stop_ev.is_set) if stubfill.designed(p) else None  # it keeps the design
    res, tb = Builder(pid, role, instruction, focus, ref, should_stop=stop_ev.is_set,
                      meter=runner.meter(p), finish_gate=gate, design=design,
                      dispute=partial(acceptance.settle_dispute, pid, stop_ev),
                      run_checks=_run_checks(pid, tid) if tid else None,
                      by_hand=partial(finish_gate.by_hand, pid, tid, told=finish_gate.HELD_TO) if tid else None,
                      checks=finish_gate.listing(pid, tid) if tid else "",
                      standing=partial(finish_gate.standing, pid, tid) if tid else None).build()
    runner.check(stop_ev)
    store.emit(pid, "summary", res["result"][:3000], role=role)
    if fixer if squash is None else squash:  # exactly one commit for this piece of work
        branches.squash_since(ws, base)
    report = tb.report or {"summary": res["result"][:2000]}
    store.git_commit(pid, commits.message(work_title(pid, role, instruction, ref), report.get("summary", ""),
                                          report.get("test_results", ""), role))
    if not res.get("ok") and tb.refused:  # what still failed when its finish was refused last
        res["refused"] = tb.refused
    res["report"] = {**report,
                     "files_changed": [x for x in branches.changed_files(ws, base)
                                       if not x.startswith(PROTECTED + "/")]}  # not Loopsmith's bookkeeping
    return res


def _finish_gate(pid: str, tid: str):
    """The worker's finish on ticket `tid` runs QA's deterministic checks first (app/loop/finish_gate.py)."""
    asked: set[str] = set()  # a leaf's own criteria refuse one finish of this run while others are open

    def gate() -> tuple[bool, str]:
        res = finish_gate.check(pid, tid, asked)
        return (True, res["text"]) if res["passed"] else (False, finish_gate.refusal(res["text"]))
    return gate


def _run_checks(pid: str, tid: str):
    """The worker's run_checks on ticket `tid`: the finish gate's checks, without finishing."""
    def run() -> tuple[bool, str]:
        res = finish_gate.check(pid, tid, set())  # held every time: it is asked for, not a finish
        return res["passed"], res["text"]
    return run


def work_title(pid: str, role: str, instruction: str, ref: tuple[str, str] | None) -> str:
    """The commit subject of a builder run: "TKT-3: Add the login form" for a ticket, "T2: <title>" for a plan task
    (its instruction starts with that), "Fix REQ-4" for a fix."""
    t = tickets.get(store.load(pid), ref[1]) if ref and ref[0] == "ticket" else None
    if t:
        return f"{t['id']}: {t['title']}"
    if role.startswith("fixer:"):
        return f"Fix {role.split(':', 1)[1]}"
    return next((ln for ln in instruction.splitlines() if ln.strip()), role)


def enter(pid: str, name: str, base: str = branches.DEV_BRANCH) -> str:
    """Commit what is pending, then work on branch `name` off `base` (app/workspace/branches.py)."""
    store.git_commit(pid, f"save before {name}")
    branches.start(store.workspace(pid), name, base)
    remirror(pid, f"bookkeeping on {name}")
    return name


def leave(pid: str, name: str, base: str = branches.DEV_BRANCH) -> bool:
    """Commit the bookkeeping on `name` and merge it back into `base`; True when that merged anything. Not called
    when a stop interrupts the work: the next run folds the branch in (branches.ensure_dev)."""
    store.git_commit(pid, f"{name}: bookkeeping")
    done = branches.finish(store.workspace(pid), name, base)
    remirror(pid, f"bookkeeping after merging {name}")
    return done


def switch(pid: str, name: str) -> None:
    """Commit what is pending and check out branch `name` without merging the current one into it (an open feature
    stays on its own branch)."""
    store.git_commit(pid, f"save before switching to {name}")
    branches.switch(store.workspace(pid), name)
    remirror(pid, f"bookkeeping on {name}")


def remirror(pid: str, message: str) -> None:
    """Write the project's bookkeeping into the checked-out branch again (a merge may have taken another branch's
    copy, branches.REGENERATED) and commit it."""
    store.mutate(pid, lambda p: None)  # loaded and saved in one step: nothing another lane changed is taken back
    store.git_commit(pid, message)


def initial_build(pid: str, stop_ev) -> None:
    """Build the plan's tasks in order (the non-feature build mode)."""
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
