"""Building: one Builder run (app/agents/builder.py) per ticket, committed, with its report."""
from functools import partial

from ..agents.builder import Builder
from ..core import store
from ..project import tickets
from ..workspace import branches, commits
from ..workspace.shell import PROTECTED
from . import acceptance, finish_gate, runner, stubfill, stubstory


def run_builder(pid: str, stop_ev, role: str, instruction: str, focus: list[str] | None = None,
                ref: tuple[str, str] | None = None) -> dict:
    """One builder agent run, as one commit whatever the agent committed itself. The result carries the worker's
    report, with the files the commit changed."""
    lines = instruction.splitlines() or [""]
    ticket = next((ln[ln.index("TICKET ") + 7:] for ln in lines if "TICKET " in ln), "")  # "TKT-3 (bug): title"
    runner.step(pid, "worker", "Worker: "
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
                      write_gate=stubstory.write_gate(p, tid),
                      dispute=partial(acceptance.settle_dispute, pid, stop_ev),
                      run_checks=_run_checks(pid, tid) if tid else None,
                      by_hand=partial(finish_gate.by_hand, pid, tid, told=finish_gate.HELD_TO) if tid else None,
                      checks=finish_gate.listing(pid, tid) if tid else "").build()
    runner.check(stop_ev)
    store.emit(pid, "summary", res["result"][:3000], role=role)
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
    def gate() -> tuple[bool, str]:
        res = finish_gate.check(pid, tid)
        return (True, res["text"]) if res["passed"] else (False, finish_gate.refusal(res["text"]))
    return gate


def _run_checks(pid: str, tid: str):
    """The worker's run_checks on ticket `tid`: the finish gate's checks, without finishing."""
    def run() -> tuple[bool, str]:
        res = finish_gate.check(pid, tid)
        return res["passed"], res["text"]
    return run


def work_title(pid: str, role: str, instruction: str, ref: tuple[str, str] | None) -> str:
    """The commit subject of a builder run: "TKT-3: Add the login form" for a ticket, else the first line of its
    instruction."""
    t = tickets.get(store.load(pid), ref[1]) if ref and ref[0] == "ticket" else None
    if t:
        return f"{t['id']}: {t['title']}"
    return next((ln for ln in instruction.splitlines() if ln.strip()), role)


def remirror(pid: str, message: str) -> None:
    """Write the project's bookkeeping into the checked-out branch again (a merge may have taken another branch's
    copy, branches.REGENERATED) and commit it."""
    store.mutate(pid, lambda p: None)  # loaded and saved in one step: nothing another lane changed is taken back
    store.git_commit(pid, message)
