"""Acceptance checks: the Verifier writes a locked test per requirement before the code exists, and reviews the
checks the builder (or a reviewer) disputes. Inside a feature's lane the Verifier works in the feature's clone, on
the locked copy from main, and what it writes goes back to main at once (app/workspace/clones.py)."""
from ..agents.verifier import Verifier, dispute_note, hollow
from ..core import store
from ..workspace import clones, deps
from ..workspace.shell import run_shell
from . import runner


def set_req(pid: str, rid: str, **fields) -> None:
    def change(p: dict) -> None:
        for r in p["requirements"]:
            if r["id"] == rid:
                r.update(fields)
    store.mutate(pid, change)


def run_setup(pid: str) -> None:
    """The project's declared dependencies (workspace/deps.py) and the plan's setup command (idempotent), before
    checks are written or run."""
    if (done := deps.install(store.workspace(pid))) is not None:
        store.emit(pid, "setup", f"dependencies exit {done[1]}\n{done[2][-1500:]}")
    setup = (store.load(pid).get("plan") or {}).get("setup_command")
    if setup:
        runner.step(pid, "setup", f"Setup: `{setup[:80]}`")
        code, out = run_shell(setup, store.workspace(pid), 900)
        store.emit(pid, "setup", f"setup exit {code}\n{out[-1500:]}")


def write_check(pid: str, stop_ev, req: dict, extra: str = "") -> dict | None:
    chk = Verifier(pid, req, extra, should_stop=stop_ev.is_set, meter=runner.meter(store.load(pid))).write_check()
    runner.check(stop_ev)
    return chk


def _missing(req: dict) -> bool:
    """No check yet, or one that runs no acceptance test (hollow: an echo was REQ-1's locked check); a check left
    empty on purpose ("no automated check") is not written again."""
    chk = req.get("check")
    return not chk or bool(chk.get("command") and hollow(chk["command"]))


def ensure_checks(pid: str, stop_ev, only: set[str] | None = None) -> None:
    """Write the missing acceptance checks (only for the requirements in `only`, when given)."""
    p = store.load(pid)
    todo = [r for r in p["requirements"] if r["verification"] == "automated" and _missing(r)
            and (only is None or r["id"] in only)]
    if not todo:
        return
    runner.phase(pid, "testing", f"Writing locked acceptance checks for {len(todo)} requirement(s)")
    clones.sync_checks(pid)
    run_setup(pid)
    for req in todo:
        runner.step(pid, "write_tests", f"QA: writing the acceptance test for {req['id']}")
        chk = write_check(pid, stop_ev, req)
        set_req(pid, req["id"], check=chk or {"command": "", "description": "no automated check"})
    store.git_commit(pid, "acceptance checks")
    clones.publish_checks(pid, "acceptance checks")


def resolve_disputes(pid: str, stop_ev, disputes: list[dict]) -> None:
    p = store.load(pid)
    reqs = {r["id"]: r for r in p["requirements"]}
    clones.sync_checks(pid)
    for d in disputes:
        req = reqs.get(d["req_id"])
        if not req:
            continue
        store.emit(pid, "dispute", f"{req['id']}: check disputed: {d['reason']}")
        runner.step(pid, "dispute", f"QA: reviewing the disputed acceptance test of {req['id']}")
        chk = write_check(pid, stop_ev, req, dispute_note(req, d["reason"]))
        if chk and chk != req.get("check"):
            set_req(pid, req["id"], check=chk, fail_streak=0, passed_review=False)
            store.emit(pid, "dispute", f"{req['id']}: check revised by verifier")
    store.git_commit(pid, "dispute review")
    clones.publish_checks(pid, "dispute review")


def settle_dispute(pid: str, stop_ev, req_id: str, reason: str) -> str:
    """A worker disputes a locked check in the middle of its run: the Verifier looks at it now, and the worker goes
    on with the answer instead of ending its run over it."""
    req = next((r for r in store.load(pid)["requirements"] if r["id"] == req_id), None)
    if req is None or not (req.get("check") or {}).get("command"):
        return f"error: {req_id} has no locked check to dispute"
    clones.sync_checks(pid)
    store.emit(pid, "dispute", f"{req_id}: check disputed: {reason}")
    chk, said = Verifier(pid, req, should_stop=stop_ev.is_set,
                         meter=runner.meter(store.load(pid))).review_dispute(reason)
    runner.check(stop_ev)
    if chk is None:
        store.emit(pid, "dispute", f"{req_id}: check upheld: {said[:300]}")
        return f"UPHELD: the check of {req_id} stays, and your code has to pass it. The verifier says:\n{said[:2000]}"
    set_req(pid, req_id, check=chk, fail_streak=0, passed_review=False)
    clones.publish_checks(pid, "dispute review")
    store.emit(pid, "dispute", f"{req_id}: check revised by verifier")
    return f"REVISED: run the new check of {req_id}: `{chk['command']}`\n{said[:1000]}"
