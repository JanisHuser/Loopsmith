"""QA of one ticket, right after its worker finished it, on the feature's branch (before the next ticket starts):

  1. verification (app/loop/verify.py) of the requirements this ticket completes (no other open ticket of the
     feature serves them) plus the ones that passed before (regressions), with the project's test and run gates;
  2. when all of that passes, the ticket QA agent (app/agents/qa.py) judges the ticket itself ("Done when").

The verdict and the findings go back to app/loop/features.py, which merges the ticket (PASS) or sends it back to the
backlog with priority A, QA's findings posted as comments (FAIL).
"""
from ..agents import qa
from ..core import guidance, store
from ..project import feature_plan, tickets
from ..project.feature_plan import FUNCTIONAL_GATES
from ..workspace import phases
from . import acceptance, fixing, runner, verify


def completes(p: dict, t: dict) -> set[str]:
    """Requirements the ticket (or its ancestors) serves for which every other leaf of the feature that serves them
    is DONE: after this ticket, they should be met."""
    out = set()
    for key in {*t["requirements"], *(r for a in tickets.ancestors(p, t["id"]) for r in a["requirements"])}:
        others = [x for x in tickets.owners(p, t["feature"], key) if x["id"] != t["id"]]
        if all(x["status"] == "done" for x in others):
            out.add(key)
    return out


def scope_for(p: dict, t: dict) -> set[str]:
    """What QA verifies for this ticket: the requirements it completes, plus those of its feature and the features
    before that passed before (they must not regress)."""
    feature = next((s for s in (p.get("plan") or {}).get("features") or [] if s["id"] == t["feature"]), None)
    earlier = feature_plan.scope(p["plan"], feature) if feature else {r["id"] for r in p["requirements"]}
    passed = {r["id"] for r in p["requirements"] if r["id"] in earlier and (r.get("result") or {}).get("passed")}
    return completes(p, t) | passed


def round_info(results: list[dict], gates: dict) -> str:
    lines = [phases.summary("tests", gates.get("tests")).split("\n")[0],
             phases.summary("run", gates.get("run")).split("\n")[0] if gates.get("run") else "run: off"]
    lines += [f"{r['id']}: {'PASS' if r['passed'] else r.get('outcome', 'FAIL')}" for r in results]
    return "\n".join(lines)


def check(pid: str, stop_ev, tid: str, changed: list[str]) -> tuple[bool, list[str]]:
    """QA of ticket `tid` on the checked-out branch. Returns (passed, findings): one finding per failing
    requirement or gate, or the QA agent's evidence and fix instructions."""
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
    findings = [fixing.fix_instruction(reqs[r["id"]], r, False) for r in results
                if not r["passed"] and r.get("outcome") != "NEEDS_REVIEW" and r["id"] not in skip]
    blocked = [k for k in verify.failing_gates(gates, guidance.effective(p)) if k in FUNCTIONAL_GATES]
    findings += [fixing.gate_instruction(k, gates, False, p) for k in blocked]
    if findings:
        return False, findings
    runner.step(pid, "review", f"QA: reviewing {tid} against its ticket")
    verdict = qa.review_ticket(pid, tid, changed, round_info(results, gates), should_stop=stop_ev.is_set,
                               meter=runner.meter(p))
    runner.check(stop_ev)
    if verdict.get("passed"):
        return True, []
    text = "\n".join(x for x in (verdict.get("evidence", ""),
                                 f"Fix: {verdict['fix_instructions']}" if verdict.get("fix_instructions") else "",
                                 f"Missing: {verdict['missing']}" if verdict.get("missing") else "",
                                 *(f"- {s}" for s in verdict.get("repro_steps") or [])) if x)
    return False, [text or "QA found the ticket not done"]
