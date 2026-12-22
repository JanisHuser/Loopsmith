"""QA of one ticket, right after its worker finished it, on the feature's branch (before the next ticket starts):

  1. verification (app/loop/verify.py) of the requirements this ticket completes (no other open ticket of the
     feature serves them, and they belong to its feature or an earlier one) plus the ones that passed before
     (regressions), with the project's test and run gates. A gate blocks the ticket only when the ticket owes it
     (see owed_gates): a gate that already failed before the ticket started is the feature's to fix (one bug
     ticket per gate, filed by the feature's QA round), not every ticket's;
  2. a bug about an exploit: the exploit is fired again (app/loop/attack.py);
  3. when all of that passes, the ticket QA agent (app/agents/qa.py) judges the ticket itself ("Done when"); in a
     project designed as stubs only a ticket that changed more than code is judged (judged).

The verdict and the findings go back to app/loop/features.py, which merges the ticket (PASS) or sends it back to the
backlog with priority A, QA's findings posted as comments (FAIL).
"""
from ..agents.qa import TicketQA
from ..core import config, guidance, store
from ..project import exploits, feature_plan, ticket_thread, tickets
from ..project.feature_plan import FUNCTIONAL_GATES
from ..workspace import phases
from . import acceptance, attack, fixing, runner, stubfill, verify


class NoVerdict(Exception):
    """Every check the ticket owes passed, but the QA agent gave no verdict: no failure of the worker's. The message is
    the question for the user."""


def _feature(p: dict, t: dict) -> dict | None:
    return next((s for s in (p.get("plan") or {}).get("features") or [] if s["id"] == t["feature"]), None)


def completes(p: dict, t: dict) -> set[str]:
    """Requirements the ticket serves for which every other ticket of the story that serves them is DONE: after this
    ticket, they should be met. Only requirements of its story or an earlier one.

    The bug QA filed because a requirement's check fails answers for that check whoever else is open: the check is
    all it is for. (The recipe manager's "REQ-2 fails QA" had the check at 10 of 11, undid its own files when the
    unit tests failed, and passed QA at 1 of 11: the user had gone on with the story, the failed tickets of REQ-2
    were open again, so it completed nothing and was held to no check of REQ-2.)"""
    feature = _feature(p, t)
    allowed = feature_plan.scope(p["plan"], feature) if feature else None
    filed_for = t.get("key", "").removeprefix("criteria:") if t["type"] == "bug" else ""
    out = set()
    for key in t["requirements"]:
        if allowed is not None and key not in allowed:
            continue
        others = [x for x in tickets.owners(p, t["feature"], key) if x["id"] != t["id"]]
        if key == filed_for or all(x["status"] == "done" for x in others):
            out.add(key)
    return out


def scope_for(p: dict, t: dict) -> set[str]:
    """What QA verifies for this ticket: the requirements it completes, plus those of its feature and the features
    before that passed before (they must not regress)."""
    feature = _feature(p, t)
    earlier = feature_plan.scope(p["plan"], feature) if feature else {r["id"] for r in p["requirements"]}
    passed = {r["id"] for r in p["requirements"] if r["id"] in earlier and (r.get("result") or {}).get("passed")}
    return completes(p, t) | passed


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


JUDGED_OUT = ("QA: this ticket's checks pass (the acceptance checks in its scope, the tests, the run). The QA agent "
              "sent it back {n} times since it was last given to a worker and is not asked again: from here its "
              "checks decide. The feature's QA round holds the feature's requirements.")


def judged_out(t: dict) -> bool:
    """The QA agent sent the ticket back as often as it may (TICKET_JUDGE_ROUNDS; 0: no limit)."""
    rounds = int(config.TICKET_JUDGE_ROUNDS)
    return rounds > 0 and int(t.get("judge_fails") or 0) >= rounds


def judged(p: dict, changed: list[str]) -> bool:
    """Whether the ticket QA agent judges the ticket. In a project designed as stubs a ticket that changed only code
    (Python, the language of the stubs) is held to its checks, its gates and the tests of its stubs; one that changed
    anything else (a page, a style, a document) keeps the judge, and so does one that changed nothing."""
    return not stubfill.designed(p) or not changed or any(not f.lower().endswith(".py") for f in changed)


def check(pid: str, stop_ev, tid: str, changed: list[str]) -> tuple[bool, list[str]]:
    """QA of ticket `tid` on the checked-out branch. Returns (passed, findings): one finding per failing
    requirement or gate, or the QA agent's evidence and fix instructions. Raises NoVerdict. The QA
    agent sends a ticket back TICKET_JUDGE_ROUNDS times at most (judged_out)."""
    p = store.load(pid)
    t = tickets.get(p, tid)
    if t is None:
        raise KeyError(tid)
    runner.step(pid, "review", f"QA: checking {tid}: {t['title'][:100]}")
    results, gates = verify.verify(pid, stop_ev, scope=scope_for(p, t), smoke_blocks=False, label=f"{tid} QA")
    p = store.load(pid)
    reqs = {r["id"]: r for r in p["requirements"]}
    disputed = [{"req_id": r["id"], "reason": "Reviewer: " + (r.get("verdict") or {}).get("evidence", "")}
                for r in results if not r["passed"] and (r.get("verdict") or {}).get("check_is_wrong")]
    if disputed:  # an invalid check is the Verifier's to fix, not the worker's
        acceptance.resolve_disputes(pid, stop_ev, disputed)
    skip = {d["req_id"] for d in disputed}
    findings = [fixing.fix_instruction(reqs[r["id"]], r) for r in results
                if not r["passed"] and r.get("outcome") != "NEEDS_REVIEW" and r["id"] not in skip]
    failing = [k for k in verify.failing_gates(gates, guidance.effective(p)) if k in FUNCTIONAL_GATES]
    owed = owed_gates(t)
    blocked = [k for k in failing if k in owed]
    findings += [fixing.gate_instruction(k, gates, p) for k in blocked]
    if findings:
        return False, findings
    if xid := exploits.from_key(t.get("key") or ""):
        still = attack.retest(pid, stop_ev, xid)
        runner.check(stop_ev)
        if still:
            return False, [still]
    if not judged(p, changed):
        store.emit(pid, "info", f"{tid}: a code ticket of a designed project: its checks and gates decide, no QA judge")
        return True, []
    if judged_out(t):
        n = int(t.get("judge_fails") or 0)
        store.mutate(pid, lambda p: ticket_thread.comment(p, tid, "qa", JUDGED_OUT.format(n=n)))
        store.emit(pid, "info", f"{tid}: its checks pass; the QA agent sent it back {n} times and is not asked "
                                f"again (the feature's QA round holds its requirements)")
        return True, []
    runner.step(pid, "review", f"QA: reviewing {tid} against its ticket")
    verdict = TicketQA(pid, tid, changed, round_info(results, gates, [k for k in failing if k not in owed]),
                       should_stop=stop_ev.is_set, meter=runner.meter(p)).verdict()
    runner.check(stop_ev)
    if verdict.get("passed"):
        return True, []
    if verdict.get("no_verdict"):
        raise NoVerdict(verdict["missing"])
    store.mutate(pid, lambda p: tickets.judge_sent_back(p, tid))
    text = "\n".join(x for x in (verdict.get("evidence", ""),
                                 f"Fix: {verdict['fix_instructions']}" if verdict.get("fix_instructions") else "",
                                 f"Missing: {verdict['missing']}" if verdict.get("missing") else "",
                                 *(f"- {s}" for s in verdict.get("repro_steps") or [])) if x)
    return False, [text or "QA found the ticket not done"]
