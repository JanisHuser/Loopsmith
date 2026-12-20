"""The leaf model's record in a project, and what follows from it.

A ticket's ladder (domain/ladder.py) starts on the leaf model: small tickets on the small, fast model, and the builder
model only when that fails. That pays while the leaf model finishes a fair share of its runs. When it does not, every
ticket costs two failed runs before the builder model builds it anyway, and with one model at a time on the GPU
(core/swap.py) those runs take the builder model's turn: on the recipe manager the 8B leaf model finished none of 14
runs in half an hour, in which no run on the builder model got the GPU at all.

So the record decides (LEAF_SKIP_FAILING): while the leaf model finished at most MAX_SHARE of its last RECENT runs
(at least MIN_RUNS), a ticket's leaf steps run on the builder model. WINDOW seconds after its last run it is tried
again: another model, other tickets or a fix may have changed things. Its record stays, so a single failed run puts it
back (after a night with the PC off the first version started from nothing: eight more failed runs); a run of that
try that finishes starts a record of its own.
"""
import time

from ..core import config, store
from ..domain import ladder, runs

WINDOW = 3 * 3600
MIN_RUNS = 8
RECENT = 16  # runs its record is read from
MAX_SHARE = 0.125  # 1 of 8
LEAF_STEPS = ("leaf", "leaf_again")
_COUNTED = ("finished", "no_progress", "step_limit", "failed")  # a run that was stopped or cut off says nothing
_said: dict[str, bool] = {}  # per project: what off() last found, so a change is said once


def record(pid: str, now: float | None = None) -> tuple[int, int]:
    """(finished, all) of the leaf model's last RECENT runs in the project; (0, 0) while the latest of them ended
    over WINDOW seconds ago: then it is tried again, and one more failed run puts it back. Once a run of that try
    finishes, the try is judged by its own runs: what failed before the pause failed under other conditions."""
    rows = [r for r in runs.read(pid) if r.get("group") == "leaf" and r.get("outcome") in _COUNTED][-RECENT:]
    since = (now if now is not None else time.time()) - WINDOW
    if not rows or max(float(r.get("ended") or 0) for r in rows) < since:
        return 0, 0
    try_ = _latest_try(rows)
    if any(r["outcome"] == "finished" for r in try_):
        rows = try_
    return sum(r["outcome"] == "finished" for r in rows), len(rows)


def _latest_try(rows: list[dict]) -> list[dict]:
    """The runs since the leaf model was last tried again (it had not run for WINDOW seconds); [] when there was no
    such pause among them. The recipe manager's 8B finished a ticket in two minutes on its first run after a pause
    of three hours and a day of fixes, and was skipped again at once for the 14 runs it had failed before them."""
    for i in range(len(rows) - 1, 0, -1):
        if float(rows[i].get("started") or 0) - float(rows[i - 1].get("ended") or 0) > WINDOW:
            return rows[i:]
    return []


def off(pid: str, now: float | None = None) -> bool:
    """The leaf model is skipped for now: it has a model of its own and its record is too poor."""
    if not config.LEAF_SKIP_FAILING or config.model_for("leaf") == config.model_for("builder"):
        return False
    done, n = record(pid, now)
    is_off = n >= MIN_RUNS and done <= n * MAX_SHARE
    if _said.get(pid) != is_off and (is_off or pid in _said):
        store.emit(pid, "warn" if is_off else "info",
                   f"the leaf model ({config.model_for('leaf')}) finished {done} of its last {n} runs: tickets start "
                   f"on the builder model for now, it is tried again later" if is_off else
                   f"the leaf model ({config.model_for('leaf')}) is tried again: its last run is over "
                   f"{WINDOW // 3600} hours ago")
    _said[pid] = is_off
    return is_off


def step(pid: str, t: dict) -> str:
    """The ticket's ladder step (ladder.step), on the builder model where the leaf model is skipped."""
    at = ladder.step(t)
    return "builder" if at in LEAF_STEPS and off(pid) else at
