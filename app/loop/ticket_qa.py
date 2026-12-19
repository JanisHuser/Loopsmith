"""QA of one ticket, right after its worker finished it, on the feature's branch (before the next ticket starts):

  1. verification (app/loop/verify.py) of the requirements this ticket completes (no other open ticket of the
     feature serves them, and they belong to its feature or an earlier one) plus the ones that passed before
     (regressions), with the project's test and run gates. A gate blocks the ticket only when the ticket owes it
     (see owed_gates): a gate that already failed before the ticket started is the feature's to fix (one bug
     ticket per gate, filed by the feature's QA round), not every ticket's;
  2. a bug about an exploit: the exploit is fired again (app/loop/attack.py);
  3. when all of that passes, the ticket QA agent (app/agents/qa.py) judges the ticket itself ("Done when").

The verdict and the findings go back to app/loop/features.py, which merges the ticket (PASS) or sends it back to the
backlog with priority A, QA's findings posted as comments (FAIL).
"""
from ..agents.qa import TicketQA
from ..core import guidance, store
from ..project import exploits, feature_plan, tickets
from ..project.feature_plan import FUNCTIONAL_GATES
from ..workspace import phases
from . import acceptance, attack, fixing, runner, verify


class NoVerdict(Exception):
    """Every check the ticket owes passed, but the QA agent gave no verdict: no failure of the worker's. The message is
    the question for the user."""


def _feature(p: dict, t: dict) -> dict | None:
    return next((s for s in (p.get("plan") or {}).get("features") or [] if s["id"] == t["feature"]), None)


def completes(p: dict, t: dict) -> set[str]:
    """Requirements the ticket (or its ancestors) serves for which every other leaf of the feature that serves them
    is DONE: after this ticket, they should be met. Only requirements of its feature or an earlier one: a ticket of
    the groundwork (F0) that names a later feature's requirements prepares them, it does not complete them; nor does
    one whose requirement tickets of another unfinished feature serve too (feature_plan.held_elsewhere)."""
    feature = _feature(p, t)
    allowed = feature_plan.scope(p["plan"], feature) if feature else None
    elsewhere = feature_plan.held_elsewhere(p, feature)
    out = set()
    for key in {*t["requirements"], *(r for a in tickets.ancestors(p, t["id"]) for r in a["requirements"])}:
        if (allowed is not None and key not in allowed) or key in elsewhere:
            continue
        others = [x for x in tickets.owners(p, t["feature"], key) if x["id"] != t["id"]]
        if all(x["status"] == "done" for x in others):
            out.add(key)
    return out


def scope_for(p: dict, t: dict) -> set[str]:
    """What QA verifies for this ticket: the requirements it completes, plus those of its feature and the features
    before that passed before (they must not regress)."""
    feature = _feature(p, t)
    earlier = feature_plan.scope(p["plan"], feature) if feature else {r["id"] for r in p["requirements"]}
    passed = {r["id"] for r in p["requirements"] if r["id"] in earlier and (r.get("result") or {}).get("passed")}
    return completes(p, t) | passed


def later_for(p: dict, t: dict) -> set[str]:
    """Criteria QA does not hold the ticket to: a later feature delivers them (feature_plan.later_criteria)."""
    return feature_plan.later_criteria(p["plan"], _feature(p, t))


def gate_baseline(p: dict) -> dict[str, bool | None]:
    """How the functional gates stood at the last verification (None: not run yet, or skipped). Saved on a ticket
    when its worker first starts it (app/loop/features.py), so QA knows what the ticket found."""
    gates = p.get("gates") or {}
    return {k: None if not gates.get(k) or gates[k].get("skipped") else gates[k].get("passed")
            for k in FUNCTIONAL_GATES}


def owed_gates(t: dict) -> set[str]:
    """The functional gates the ticket must leave passing:
      - the gate a QA bug is about ("the run gate fails QA": key gate:run);
      - a gate that passed before the ticket started (the ticket must not break it);
      - the test gate when no verification ran yet (the ticket's own unit tests must pass).
    A gate that already failed before, and the run gate before the app ever ran, are not the ticket's: the
    feature's QA round files one bug ticket for them."""
    before = t.get("gate_baseline") or {}
    out = set()
    for k in FUNCTIONAL_GATES:
        was = before.get(k)
        if t.get("key") == f"gate:{k}" or was is True or (was is None and k == "tests"):
            out.add(k)
    return out


def round_info(results: list[dict], gates: dict, not_owed: list[str] | None = None) -> str:
    lines = [phases.summary("tests", gates.get("tests")).split("\n")[0],
             phases.summary("run", gates.get("run")).split("\n")[0] if gates.get("run") else "run: off"]
    if not_owed:
        lines.append(f"Failing gate(s) {', '.join(not_owed)}: not this ticket's to fix (failing before it started, "
                     f"or the app never ran yet; the feature's QA covers them). Do not fail the ticket for them.")
    lines += [f"{r['id']}: {'PASS' if r['passed'] else r.get('outcome', 'FAIL')}" for r in results]
    return "\n".join(lines)


def check(pid: str, stop_ev, tid: str, changed: list[str]) -> tuple[bool, list[str]]:
    """QA of ticket `tid` on the checked-out branch. Returns (passed, findings): one finding per failing
    requirement or gate, or the QA agent's evidence and fix instructions. Raises NoVerdict. A specified leaf (it has
    `files`) is held to its checks and gates only: no reviewer, no QA agent; its parent is reviewed once all its
    sub-tasks are done (parent_review.py), the feature's requirements when the feature is accepted."""
    p = store.load(pid)
    t = tickets.get(p, tid)
    if t is None:
        raise KeyError(tid)
    runner.step(pid, "review", f"QA: checking {tid}: {t['title'][:100]}")
    leaf = bool(t.get("files"))  # a specified leaf: its checks decide; its parent is reviewed (parent_review)
    results, gates = verify.verify(pid, stop_ev, scope=scope_for(p, t), smoke_blocks=False, label=f"{tid} QA",
                                   later=later_for(p, t), review=not leaf)
    p = store.load(pid)
    reqs = {r["id"]: r for r in p["requirements"]}
    disputed = [{"req_id": r["id"], "reason": "Reviewer: " + (r.get("verdict") or {}).get("evidence", "")}
                for r in results if not r["passed"] and (r.get("verdict") or {}).get("check_is_wrong")]
    if disputed:  # an invalid check is the Verifier's to fix, not the worker's
        acceptance.resolve_disputes(pid, stop_ev, disputed)
    skip = {d["req_id"] for d in disputed}
    findings = [fixing.fix_instruction(reqs[r["id"]], r, False) for r in results
                if not r["passed"] and r.get("outcome") != "NEEDS_REVIEW" and r["id"] not in skip]
    failing = [k for k in verify.failing_gates(gates, guidance.effective(p)) if k in FUNCTIONAL_GATES]
    owed = owed_gates(t)
    blocked = [k for k in failing if k in owed]
    findings += [fixing.gate_instruction(k, gates, False, p) for k in blocked]
    if findings:
        return False, findings
    if xid := exploits.from_key(t.get("key") or ""):
        still = attack.retest(pid, stop_ev, xid)
        runner.check(stop_ev)
        if still:
            return False, [still]
    if leaf:
        return True, []
    runner.step(pid, "review", f"QA: reviewing {tid} against its ticket")
    verdict = TicketQA(pid, tid, changed, round_info(results, gates, [k for k in failing if k not in owed]),
                       should_stop=stop_ev.is_set, meter=runner.meter(p)).verdict()
    runner.check(stop_ev)
    if verdict.get("passed"):
        return True, []
    if verdict.get("no_verdict"):
        raise NoVerdict(verdict["missing"])
    text = "\n".join(x for x in (verdict.get("evidence", ""),
                                 f"Fix: {verdict['fix_instructions']}" if verdict.get("fix_instructions") else "",
                                 f"Missing: {verdict['missing']}" if verdict.get("missing") else "",
                                 *(f"- {s}" for s in verdict.get("repro_steps") or [])) if x)
    return False, [text or "QA found the ticket not done"]
