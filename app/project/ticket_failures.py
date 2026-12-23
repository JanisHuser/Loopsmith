"""A ticket's failures: what each was about, whether it keeps failing for the same reason, and the supervisor's
diagnosis that ends that. Counted for the ticket's whole life (domain/budgets.py)."""
import re

from ..domain import budgets
from ..domain.tickets import need, now
from . import ticket_thread

# What a failure is about, so "the same reason again" can be told apart from progress: failing tests, failing
# acceptance checks, missing modules, the gates, a step limit.
_FAIL_KEYS = (
    (re.compile(r"^(?:FAILED|ERROR)\s+(\S+)", re.M), "{}"),  # pytest's summary lines
    (re.compile(r"\b(REQ-\d+)\b[^\n]*\bFAIL"), "{}"),  # an acceptance check / requirement
    (re.compile(r"No module named '([\w.]+)'"), "missing:{}"),
    (re.compile(r"Cannot find (?:module|package) '([^']+)'"), "missing:{}"),
    (re.compile(r"(?<![\w:])missing:([\w.]+)"), "missing:{}"),  # a summary that names its keys (no progress)
    (re.compile(r"the playbooks \([\w+]+\) failed|(?<![\w:])env:playbooks"), "env:playbooks"),  # the sandbox's setup
    (re.compile(r"own unit tests FAIL|\btests: FAIL\b"), "gate:tests"),
    (re.compile(r"\bdependencies: FAIL\b"), "gate:dependencies"),  # not installed, or installed by hand only
    (re.compile(r"FAILS verification in the run phase|\brun: FAIL\b"), "gate:run"),
    (re.compile(r"\bExploit (X-\d+) still works"), "attack:{}"),
    (re.compile(r"step limit \(\d+\) reached"), "step limit"),
)


def failure_keys(text: str) -> list[str]:
    """What a failure text is about (see _FAIL_KEYS), sorted."""
    keys = set()
    for rx, fmt in _FAIL_KEYS:
        for m in rx.finditer(text or ""):
            keys.add(fmt.format(*m.groups()) if m.groups() else fmt)
    return sorted(keys)


def record_failure(t: dict, kind: str, text: str) -> dict:
    """Note a failure of the ticket: QA's ("qa"), a worker run that did not finish ("run")."""
    budgets.spend(t, "failures")
    f = {"t": now(), "kind": kind, "keys": failure_keys(text), "summary": (text or "").strip()[:300]}
    t.setdefault("failures", []).append(f)
    return f


def failures_counted(t: dict) -> int:
    """Failures that count against the ticket's budget: all of them since the user last granted it one."""
    return len(t.get("failures") or []) - int(t.get("granted") or 0)


DIAGNOSED_RUNS = 3  # worker runs a diagnosis is good for, whatever limit the ticket reaches meanwhile


def following_diagnosis(t: dict) -> bool:
    """The ticket was diagnosed (since its budget was last granted) and failed fewer than DIAGNOSED_RUNS times since."""
    at = int(t.get("diagnosed") or 0)
    return at > int(t.get("granted") or 0) and len(t.get("failures") or []) - at < DIAGNOSED_RUNS


def out_of_budget(t: dict, max_failures: int) -> bool:
    """The ticket used up its failure budget (`max_failures` 0 = no limit) and no worker follows a diagnosis."""
    return max_failures > 0 and failures_counted(t) >= max_failures and not following_diagnosis(t)


LAST_CHANCE_FAILURES = 2  # the fewest failures that can show a pattern


def stuck(t: dict, after: int) -> list[str]:
    """What the ticket's last `after` failures since its last diagnosis have in common: it keeps failing for the
    same reason. [] when it does not (or `after` is 0). A ticket that would be FAILED before it gets that far is
    diagnosed on fewer (needs_diagnosis)."""
    recent = (t.get("failures") or [])[t.get("diagnosed", 0):]
    if after > 0 and t.get("last_chance"):
        after = min(after, LAST_CHANCE_FAILURES)
    if after <= 0 or len(recent) < after:
        return []
    common = set(recent[-after]["keys"])
    for f in recent[-after + 1:]:
        common &= set(f["keys"])
    return sorted(common)


def needs_diagnosis(t: dict) -> bool:
    """Whether a ticket that is out of retries (or QA failures) goes to the supervisor instead of FAILED: its last
    failures share a reason and nobody looked into it yet. The retry limits are lower than the supervisor's
    threshold, so it would never get one otherwise. After the diagnosis it has DIAGNOSED_RUNS runs."""
    if not stuck(t, LAST_CHANCE_FAILURES):
        return False
    t["last_chance"] = True
    return True


def diagnosed(p: dict, tid: str, by: str, text: str, keys: list[str] | None = None) -> dict:
    """The supervisor's diagnosis of a stuck ticket on `keys`: posted to its thread; the count of same-reason
    failures starts again (the failure budget does not)."""
    t = need(p, tid)
    t["diagnosed"] = len(t.get("failures") or [])
    t["diagnoses"] = sorted({*(t.get("diagnoses") or []), *(keys or [])})
    t.pop("last_chance", None)
    return ticket_thread.comment(p, tid, by, text, kind="diagnosis")


def diagnosed_before(t: dict, keys: list[str]) -> list[str]:
    """Which of `keys` the supervisor already diagnosed on this ticket: stuck on them again means its plan did not
    work, and another diagnosis would not either. A gate only counts when nothing more precise is known: other tests
    failing in the same gate are progress."""
    precise = {k for k in keys if not k.startswith("gate:")}
    return sorted((precise or set(keys)) & set(t.get("diagnoses") or []))
