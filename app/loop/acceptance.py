"""Acceptance checks: the Verifier writes a locked test per requirement before the code exists, and reviews the
checks the builder (or a reviewer) disputes. Inside a feature's lane the Verifier works in the feature's clone, on
the locked copy from main, and what it writes goes back to main at once (app/workspace/clones.py)."""
import threading

from ..agents.verifier import Verifier, dispute_note, flaw_note, hollow
from ..core import store
from ..project import checkrules, feature_plan, filed, tickets
from ..workspace import appstate, clones, deps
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
    checks are written or run. First the database files git ignores go (workspace/appstate.py): a check is run on
    what a fresh checkout has after its setup, whoever runs it. The recipe manager's vendor bug passed its finish
    gate five times in its own clone, on the tables its worker's unit tests had left in recipes.db, and failed each
    merge on the feature's branch, where the app (which never creates its tables) had none."""
    if gone := appstate.clear(store.workspace(pid)):
        store.emit(pid, "info", f"{', '.join(gone[:4])} removed before the checks run: git ignores it, so no "
                                f"checkout has it, and a check is run on what a fresh checkout has after its setup")
    if (done := deps.install(store.workspace(pid))) is not None:
        store.emit(pid, "setup", f"dependencies exit {done[1]}\n{done[2][-1500:]}")
    setup = (store.load(pid).get("plan") or {}).get("setup_command")
    if setup:
        runner.step(pid, "setup", f"Setup: `{setup[:80]}`")
        code, out = run_shell(setup, store.workspace(pid), 900)
        store.emit(pid, "setup", f"setup exit {code}\n{out[-1500:]}")


GREEN = ("error: not registered yet: `{cmd}` PASSES in full ({summary}), although {waiting} not "
         "started: {rid} is not built yet. A test that passes before its code exists tests nothing of it. Read "
         "each test: does it call "
         "what ITS criterion describes (the route, the function, the command) and assert the result the criterion "
         "names? Where it does not, change it so that it FAILS now and passes once those tickets are done, run it "
         "once and call register_check again. Only when you have seen that the code for every criterion is there "
         "already (another ticket built it): call register_check again with the same command and files; the check "
         "is then taken as one that passed before its tickets were built.")


def unstarted(p: dict, rid: str, later: set[str] | None = None, lane: str | None = None) -> list[str]:
    """The tickets that build what the requirement's check is held to now and that nobody has started: while there
    is one, that is not built. A ticket in work or sent back by QA is left out (its code may be all there), and so
    is a bug. later: the criteria a later feature delivers (not held now); a ticket for those alone does not count,
    and one that names no criteria counts only in the feature whose lane this is (`lane`)."""
    later = later or set()

    def held(t: dict) -> bool:
        named = set(t.get("criteria") or [])
        return bool(named - later) if named else not later or t.get("feature") == lane
    return [t["id"] for t in tickets.all_(p)
            if rid in (t.get("requirements") or []) and t["status"] in ("backlog", "ready") and t.get("type") != "bug"
            and not t.get("attempts") and not t.get("reopens") and tickets.is_leaf(p, t) and held(t)]


def passes_unbuilt(pid: str, req: dict, command: str) -> str:
    """Why `command` is not registered as the requirement's check at once ('' when it is): run as a QA round runs
    it, it passes in full while tickets of the requirement are not started. Five of the six recipe manager checks
    that passed on an app with nothing built were written by the Verifier with the code missing, and it reported
    "the tests are passing". An earlier ticket may have built the code already, so the Verifier may register the
    same files again (agents/verifier.py): the check is then marked `early`. What cannot be told (the run fails by
    itself) is no reason to refuse."""
    p = store.load(pid)
    plan = p.get("plan") or {}
    feature = next((f for f in plan.get("features") or [] if f["id"] == store.lane(pid)), None)
    later = feature_plan.later_criteria(plan, feature)
    waiting = unstarted(p, req["id"], later, store.lane(pid))
    if not waiting:
        return ""
    from . import verify  # verify imports this module
    try:
        result = verify.run_check(store.workspace(pid), {**req, "check": {"command": command}}, later, plan)
    except Exception as e:  # whatever the run dies of: the check is judged in the QA round then
        store.emit(pid, "warn", f"{req['id']}: the new check could not be tried before it was registered: {e}")
        return ""
    if not result.get("passed") or result.get("void"):
        return ""
    shown = ", ".join(waiting[:5]) + (f" and {len(waiting) - 5} more" if len(waiting) > 5 else "")
    more = "is" if len(waiting) == 1 else "are"
    store.emit(pid, "warn", f"{req['id']}: the verifier's check `{command}` passes in full although {shown} "
                            f"{more} not started: it is asked to look at its tests again")
    return GREEN.format(cmd=command, summary=result.get("summary") or "exit 0", rid=req["id"],
                        waiting=f"{shown} {more}")


def write_check(pid: str, stop_ev, req: dict, extra: str = "") -> dict | None:
    chk = Verifier(pid, req, extra, unbuilt=lambda cmd: passes_unbuilt(pid, req, cmd), should_stop=stop_ev.is_set,
                   meter=runner.meter(store.load(pid))).write_check()
    runner.check(stop_ev)
    return chk


def _missing(req: dict) -> bool:
    """No check yet, or one that runs no acceptance test (hollow: an echo was REQ-1's locked check); a check left
    empty on purpose ("no automated check") is not written again."""
    chk = req.get("check")
    if chk and not chk.get("command") and req.get(filed.FILE):
        return chk.get("tries", 0) < CHECK_TRIES
    return not chk or bool(chk.get("command") and hollow(chk["command"]))


CHECK_TRIES = 3  # so often the Verifier is asked for the check of a requirement file before it is left to the review


def _none(req: dict) -> dict:
    """What is recorded when the Verifier wrote no check that counts. A requirement file's examples are binding, so
    its check is asked for again where checks are next ensured (the story's start, the next round), CHECK_TRIES
    times in all: by then the stubs, or the code, are there to write it against."""
    out: dict = {"command": "", "description": "no automated check"}
    if req.get(filed.FILE):
        out["tries"] = (req.get("check") or {}).get("tries", 0) + 1
    return out


FLAW_TRIES = 2  # so often in a row the Verifier is asked to write a check again that cannot pass
ASIDE = "no automated check: `{cmd}` said nothing about the code and the Verifier wrote no other ({why})"


def flaws(pid: str, p: dict, req: dict, chk: dict | None = None) -> list[str]:
    """Why the requirement's check (or `chk` in its place) says nothing about the code: it cannot pass whatever the
    code does, tests of it cannot fail, or the test file it names is not there (project/checkrules.py); [] when it
    counts or there is none.
    In a feature's lane the check is not held to the criteria another unfinished feature delivers: a test they lack
    is missing only once that feature runs."""
    cmd = (chk or req.get("check") or {}).get("command") or ""
    if not cmd:
        return []
    ws = store.workspace(pid)
    if why := checkrules.hollow(cmd, ws):  # its test file is not there (any more): pytest would end on "not found"
        return [why]
    plan = p.get("plan") or {}
    feature = next((f for f in plan.get("features") or [] if f["id"] == store.lane(pid)), None)
    return checkrules.flaws(req, cmd, checkrules.sources(ws, cmd), plan, checkrules.stacks(ws),
                            later=feature_plan.later_criteria(plan, feature))


_rewriting: dict[tuple[str, str], threading.Lock] = {}
_guard = threading.Lock()


def _one_at_a_time(pid: str, rid: str) -> threading.Lock:
    """Features run side by side and each looks at the checks of the features before it: the check of one
    requirement is written again by one lane at a time; the next one finds it done."""
    with _guard:
        return _rewriting.setdefault((pid, rid), threading.Lock())


def _rewrite(pid: str, stop_ev, req: dict, found: list[str]) -> None:
    """The Verifier writes a check again that cannot pass or cannot fail. One it does not get right in FLAW_TRIES
    runs is put aside: the requirement is judged by review from then on, like one that never had a check. A check
    that cannot pass is never left in place: every round on it fails, and the tickets it sends back cannot fix that;
    one that cannot fail would pass a requirement nobody built."""
    cmd = req["check"]["command"]
    store.emit(pid, "dispute", f"{req['id']}: its check says nothing about the code as it is, the verifier writes it "
                               f"again:\n{checkrules.note(found)}")
    for attempt in range(1, FLAW_TRIES + 1):
        runner.step(pid, "write_tests", f"QA: writing the acceptance test for {req['id']} again")
        chk = write_check(pid, stop_ev, req, flaw_note(req, found)) or req["check"]  # the same command, new file
        left = flaws(pid, store.load(pid), req, chk)
        if not left:
            set_req(pid, req["id"], check=chk, fail_streak=0, passed_review=False)
            store.emit(pid, "dispute", f"{req['id']}: check written again: `{chk['command']}`")
            return
        found = left
        store.emit(pid, "warn", f"{req['id']}: the check still says nothing about the code after the verifier's "
                                f"run (attempt "
                                f"{attempt}/{FLAW_TRIES}):\n{checkrules.note(left)}")
    set_req(pid, req["id"], check={"command": "", "description": ASIDE.format(cmd=cmd, why="; ".join(found)[:400])},
            fail_streak=0, passed_review=False)
    store.emit(pid, "warn", f"{req['id']}: its check is put aside, the requirement is judged by review from now on "
                            f"(the verifier wrote no check that counts in {FLAW_TRIES} runs)")


def _publish(pid: str) -> None:
    """What the Verifier wrote is the locked check from now on, in every lane. Right after it was written: the next
    sync of this workspace replaces whatever is not published (five of six checks written again in a row were lost
    that way, their commands kept and their files gone)."""
    store.git_commit(pid, "acceptance checks")
    clones.publish_checks(pid, "acceptance checks")


def ensure_checks(pid: str, stop_ev, only: set[str] | None = None) -> None:
    """Write the missing acceptance checks, and again those that cannot pass or cannot fail whatever the code does
    (only for the
    requirements in `only`, when given)."""
    p = store.load(pid)
    mine = [r for r in p["requirements"] if r["verification"] == "automated" and (only is None or r["id"] in only)]
    todo = [r for r in mine if _missing(r)]
    if any((r.get("check") or {}).get("command") for r in mine if r not in todo):
        clones.sync_checks(pid)  # their files as they are locked, before they are read
    flawed = [(r, found) for r in mine if r not in todo and (found := flaws(pid, p, r))]
    if not todo and not flawed:
        return
    runner.phase(pid, "testing", f"Writing locked acceptance checks for {len(todo) + len(flawed)} requirement(s)")
    clones.sync_checks(pid)
    run_setup(pid)
    for req in todo:
        runner.step(pid, "write_tests", f"QA: writing the acceptance test for {req['id']}")
        chk = write_check(pid, stop_ev, req)
        if chk and (found := flaws(pid, store.load(pid), req, chk)):  # what register_check refuses, once more
            store.emit(pid, "warn", f"{req['id']}: the new check says nothing about the code and is not "
                                    f"taken:\n{checkrules.note(found)}")
            chk = None
        set_req(pid, req["id"], check=chk or _none(req))
    if todo:
        _publish(pid)
    for req, _ in flawed:
        with _one_at_a_time(pid, req["id"]):
            clones.sync_checks(pid)  # another lane may have written it meanwhile
            now = store.load(pid)
            req = next(r for r in now["requirements"] if r["id"] == req["id"])
            if found := flaws(pid, now, req):
                _rewrite(pid, stop_ev, req, found)
                _publish(pid)  # before the lane that waits for it looks: it finds the check and its file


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
    chk, said = Verifier(pid, req, unbuilt=lambda cmd: passes_unbuilt(pid, req, cmd), should_stop=stop_ev.is_set,
                         meter=runner.meter(store.load(pid))).review_dispute(reason)
    runner.check(stop_ev)
    if chk is None:
        clones.sync_checks(pid)  # what the Verifier wrote without getting it registered is not the check
        store.emit(pid, "dispute", f"{req_id}: check upheld: {said[:300]}")
        return f"UPHELD: the check of {req_id} stays, and your code has to pass it. The verifier says:\n{said[:2000]}"
    set_req(pid, req_id, check=chk, fail_streak=0, passed_review=False)
    clones.publish_checks(pid, "dispute review")
    store.emit(pid, "dispute", f"{req_id}: check revised by verifier")
    return f"REVISED: run the new check of {req_id}: `{chk['command']}`\n{said[:1000]}"
