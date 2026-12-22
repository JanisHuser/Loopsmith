"""Leaves of one feature side by side (docs/parallel-leaves.md): the feature's job takes up to LEAF_PARALLEL ready
leaves whose files do not meet (tickets.take_many) and launches a queue job for each, in a lane of its own
("F1/TKT-7"). Each leaf is built and checked in a clone of its own (workspace/leafclones.py) with its own sandbox,
then merged onto the feature branch, where its finish gate runs once more beside the leaves merged meanwhile: green,
it is DONE; a conflict or red, it is built again on the new head (tickets.merge_back), at no cost to its ladder.
Its runs are placed on a model server each (core/workers.placed): the GPU first, then the Mac, which only gets leaves
no other open ticket waits for (awaited), and a run there moves up to the GPU as soon as a slot frees (workers.promote);
only a run on the GPU takes the model's turn (core/swap.py).

The feature's job waits while its leaves run (it does no LLM work itself) and takes more as they end. When several of
its leaves fail for the same reason, the lane halts: the running leaves stop and the shared cause is fixed first
(loop/lanehalt.py). When none runs and none can start, it returns: the parents' reviews and the feature's round
follow (loop/features.py)."""
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from ..core import config, store, workers
from ..domain import budgets, ladder
from ..project import tickets
from ..workspace import branches, leafclones
from . import features, finish_gate, lanehalt, leafmodel, runner, workqueue

POLL = 2.0  # seconds between looks at the stop event while leaves run


def lane(sid: str, tid: str) -> str:
    """The queue lane of a leaf's job."""
    return f"{sid}/{tid}"


def run(pid: str, stop_ev: threading.Event, sid: str, label: str, branch: str) -> int:
    """Build the feature's ready leaves, up to LEAF_PARALLEL at once, until none runs and none can start. Returns how
    many leaf jobs ran."""
    cv = threading.Condition()
    running: dict[str, dict] = {}  # by id: the leaves whose job has not left the queue yet, whatever their status

    def ended(tid: str) -> None:
        with cv:
            running.pop(tid, None)
            cv.notify_all()

    try:
        return _run(pid, stop_ev, sid, label, branch, cv, running, ended)
    finally:
        workqueue.park(False)


def _run(pid: str, stop_ev: threading.Event, sid: str, label: str, branch: str, cv: threading.Condition,
         running: dict[str, dict], ended) -> int:
    n = 0
    while True:
        if stop_ev.is_set():
            _stop(pid, sid, running, cv)
            raise runner.Stopped()
        if (halt := lanehalt.found(pid, sid))[0]:  # several leaves fail for the same reason: fix that first
            _halt(pid, sid, running, cv)
            workqueue.park(False)  # the diagnosis and the repair are this job's own work
            lanehalt.settle(pid, stop_ev, sid, label, *halt)
            continue
        with cv:
            free, busy = config.LEAF_PARALLEL - len(running), list(running.values())
        taken = _take(pid, sid, busy, free) if free > 0 else []
        for t in taken:
            with cv:
                running[t["id"]] = t
            others = sorted(x for x in running if x != t["id"])
            store.emit(pid, "info", f"{t['id']}: built in its own clone" + (f", beside {', '.join(others)}" if others
                                                                             else ""))
            runner.launch(pid, job, sid, t["id"], label, branch, lane=lane(sid, t["id"]),
                          on_done=lambda tid=t["id"]: ended(tid))
            n += 1
        with cv:
            if not running:
                return n
        workqueue.park(True)  # from here on the feature's job only waits for its leaves' jobs: it takes no worker
        with cv:
            if running and not taken:
                cv.wait(POLL)


def _take(pid: str, sid: str, busy: list[dict], n: int) -> list[dict]:
    first = features.on_loaded(pid)

    def take(p: dict) -> list[dict]:
        return tickets.take_many(p, sid, busy, n, features.worker(sid), first=first)
    return store.mutate(pid, take)


def _stop(pid: str, sid: str, running: dict[str, dict], cv: threading.Condition) -> None:
    """The feature's job stops: so do its leaves' jobs; it waits a little for them to leave the queue."""
    for tid in list(running):
        runner.stop_lane(pid, lane(sid, tid))
    with cv:
        cv.wait_for(lambda: not running, timeout=30)


def _halt(pid: str, sid: str, running: dict[str, dict], cv: threading.Condition) -> None:
    """The lane halts on a shared failure (loop/lanehalt.py): the running leaves stop and go back to the backlog (their
    work stays in their clones); the feature's job goes on to the diagnosis."""
    if running:
        store.emit(pid, "info", f"{sid}: lane halted, stopping {', '.join(sorted(running))}")
    _stop(pid, sid, running, cv)
    store.mutate(pid, lambda p: tickets.requeue_orphans(p, sid))


def job(pid: str, stop_ev: threading.Event, sid: str, tid: str, label: str, branch: str) -> None:
    """One leaf in its own clone: the worker, its QA, its merge. The clone stays while the leaf is not DONE."""
    again = leafclones.exists(pid, sid, tid)
    leafclones.ensure(pid, sid, tid)
    due = bool((tickets.get(store.load(pid), tid) or {}).get("qa_due"))  # its work waits for QA in its clone
    if due and not again:
        store.mutate(pid, lambda p: tickets.qa_not_due(p, tid))
    if again and not due and _leaf_model_gave_up(pid, tid):
        _start_clean(pid, sid, tid)
    elif again:
        try:
            with _resolving(pid, tid):
                leafclones.refresh(pid, sid, tid)  # a retry: what the other leaves merged meanwhile comes in
        except RuntimeError as e:  # cannot be merged: never the whole project's error (TKT-13's refresh was)
            _start_over(pid, sid, tid, str(e))
        leafclones.fresh_sandbox(pid, sid, tid)  # and nothing an earlier run installed by hand
    with store.in_leaf(pid, sid, tid):
        t = tickets.get(store.load(pid), tid)
        if t is None:
            return
        with workers.only_default(awaited(store.load(pid), sid, tid)):  # the slow worker gets no bottleneck
            features._work(pid, stop_ev, sid, t, label, branch, merge=lambda: leafclones.merge(
                pid, sid, tid, lambda _hub: _verify_merged(pid, sid, tid)))
    if (tickets.get(store.load(pid), tid) or {}).get("status") == "done":
        leafclones.close(pid, sid, tid)


def _start_over(pid: str, sid: str, tid: str, why: str) -> None:
    """The leaf's earlier work cannot be merged with what the other leaves merged meanwhile: it starts again from the
    feature branch's head (that work never passed, or it would be merged), and its ticket says why."""
    leafclones.close(pid, sid, tid)
    leafclones.ensure(pid, sid, tid)
    store.mutate(pid, lambda p: tickets.qa_not_due(p, tid))  # the work QA was due for is gone with the clone
    note = (f"Your earlier work on this ticket could not be merged with what other tickets added to the feature "
            f"branch meanwhile ({why.splitlines()[0][:300]}), so this try starts again from the feature branch's "
            f"current state: build on what is there now.")
    store.mutate(pid, lambda p: tickets.comment(p, tid, "loopsmith", note))
    store.emit(pid, "warn", f"{tid}: {note}")


@contextmanager
def _resolving(pid: str, tid: str) -> Iterator[None]:
    """A refresh's conflicts go to the merge agent only when the builder model worked on the leaf: what the leaf
    model alone left never passed and is not worth the builder model's time to merge (TKT-57's 8B draft cost the
    merge agent five minutes twice, and still did not parse). Without it the conflict starts the leaf over."""
    t = tickets.get(store.load(pid), tid) or {}
    if any(str(h.get("by") or "").startswith("builder:") for h in t.get("history") or []):
        yield
        return
    with branches.resolving(None):
        yield


def _leaf_model_gave_up(pid: str, tid: str) -> bool:
    """The ticket's next run is its first on the builder model, after a run on the leaf model failed (its two
    ladder steps, or one when the leaf model is skipped meanwhile: loop/leafmodel.py)."""
    t = tickets.get(store.load(pid), tid) or {}
    if not ladder.on_ladder(t) or any(str(h.get("by") or "").startswith("builder:") for h in t.get("history") or []):
        return False
    return leafmodel.step(pid, t) == "builder" and budgets.since_grant(t, "failures") > 0


def _start_clean(pid: str, sid: str, tid: str) -> None:
    """The leaf model's runs failed: the builder model starts from the feature branch's head, not from what they left
    (TKT-44's builder spent its 83 steps on the duplicate methods and broken mocks of two 8B runs, and ran out). The
    note is the ticket's newest checkpoint, so the leaf model's next steps are not handed on."""
    leafclones.close(pid, sid, tid)
    leafclones.ensure(pid, sid, tid)
    note = f"Checkpoint:\n{tickets.STARTS_CLEAN}"
    store.mutate(pid, lambda p: tickets.comment(p, tid, "loopsmith", note, kind="checkpoint"))
    store.emit(pid, "info", f"{tid}: the leaf model's runs failed; the builder model starts from the feature branch")


def awaited(p: dict, sid: str, tid: str) -> bool:
    """Another open ticket of the feature waits for this one: its runs stay on the default (fast) server."""
    return any(tid in tickets.inherited_deps(p, x) for x in tickets.for_feature(p, sid)
               if x["id"] != tid and x["status"] not in ("done", "cancelled", "failed"))


def _verify_merged(pid: str, sid: str, tid: str) -> tuple[bool, str]:
    """The leaf's finish gate once more, on the feature branch with it merged."""
    with store.in_feature(pid, sid):
        r = finish_gate.check(pid, tid)
    return bool(r["passed"]), str(r["text"])
