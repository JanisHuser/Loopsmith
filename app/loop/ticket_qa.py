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
from ..domain import checks as criteria_checks
from ..domain import criteria
from ..project import exploits, feature_plan, tickets
from ..project.feature_plan import FUNCTIONAL_GATES
from ..workspace import clones, phases
from . import acceptance, attack, fixing, runner, stubfill, verify


class NoVerdict(Exception):
    """Every check the ticket owes passed, but the QA agent gave no verdict: no failure of the worker's. The message is
    the question for the user."""


def _feature(p: dict, t: dict) -> dict | None:
    return next((s for s in (p.get("plan") or {}).get("features") or [] if s["id"] == t["feature"]), None)


def completes(p: dict, t: dict) -> set[str]:
    """Requirements the ticket (or its ancestors) serves for which every other leaf of the feature that serves them
    is DONE: after this ticket, they should be met. Only requirements of its feature or an earlier one: a ticket of
    the groundwork (F0) that names a later feature's requirements prepares them, it does not complete them; nor does
    one whose requirement tickets of another unfinished feature serve too (feature_plan.held_elsewhere).

    The bug QA filed because a requirement's check fails answers for that check whoever else is open: the check is
    all it is for. (The recipe manager's "REQ-2 fails QA" had the check at 10 of 11, undid its own files when the
    unit tests failed, and passed QA at 1 of 11: the user had gone on with the story, the failed tickets of REQ-2
    were open again, so it completed nothing and was held to no check of REQ-2.)"""
    feature = _feature(p, t)
    allowed = feature_plan.scope(p["plan"], feature) if feature else None
    elsewhere = feature_plan.held_elsewhere(p, feature)
    filed_for = t.get("key", "").removeprefix("criteria:") if t["type"] == "bug" else ""
    out = set()
    for key in {*t["requirements"], *(r for a in tickets.ancestors(p, t["id"]) for r in a["requirements"])}:
        if (allowed is not None and key not in allowed) or key in elsewhere:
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
    return completes(p, t) | (passed - not_here(p, feature))


def not_here(p: dict, feature: dict | None) -> set[str]:
    """Requirements of finished features whose work the workspace in use does not have, this feature's own left
    out. A feature that ends while another's lane runs is merged into development, and development comes into the
    other feature's branch before its own QA round (features: clones.refresh), not before: until then the finished
    feature's check cannot pass there. The recipe manager's F4 ended and REQ-4 passed; twenty minutes later TKT-64 of
    F6 was FAILED for the user on "REQ-4 check: FAIL", with no vendor code on its branch, and every finish in F2 and
    F6 would have been refused for it."""
    if feature is None:
        return set()
    out: set[str] = set()
    for s in (p.get("plan") or {}).get("features") or []:
        if (s["id"] != feature["id"] and s["status"] in feature_plan.FINISHED and s.get("branch")
                and clones.lacks(p["id"], s["branch"])):
            out.update([*s["requirements"], *(criteria.requirement(c) for c in s.get("criteria") or [])])
    return out - set(feature["requirements"])


NOT_ITS_OWN = ("{rid} check: FAIL for {theirs} (`{cmd}`). They are not criteria of this ticket ({mine}): not held "
               "against it, and not to be worked on here. A ticket of their own has them.")
OWN_CRITERIA = "(this ticket's own criteria: yours to make pass)"
OWN_FAIL = ("{rid}: this ticket's criteria {mine} FAIL the acceptance check `{cmd}`:\n{output}\n\nMake them pass. The "
            "check calls the app from outside, as a user does: the cause can be in a file the ticket does not list "
            "(a route, the wiring, a model), and is yours to correct there. Unit tests that pass on mocks say "
            "nothing about it.")
ASKED_ONCE = ("\nIf they cannot pass before another ticket of {rid} has built its part ({open} still open), call "
              "finish again: the criteria then wait for it, and the last ticket of {rid} answers for them.")
WAITING = ("{rid} check: {mine} of this ticket still FAIL (`{cmd}`). Not held against this finish: {open} of {rid} "
           "still open, and the last ticket of {rid} answers for what fails then.")
HANDED_ON = ("The acceptance check of {rid} fails for {failing}. {tid}, the last ticket of the feature that serves "
             "{rid}, does not own them (its own: {mine}), and the tickets that built them are done: this ticket makes "
             "the whole check pass.\n\n{finding}")
OUTPUT_SHOWN = 2500


def own_criteria(p: dict, t: dict) -> dict[str, list[str]]:
    """What a specified leaf answers for from its first finish on: its criteria, by requirement, where the
    requirement has a check and no later feature delivers the criterion. Leaves were held to their done_when tests
    alone until the last one of a requirement: of the 25 criteria of the recipe manager's REQ-2 and REQ-4, 19 failed
    their check, 17 of them the criteria of tickets that were done, on unit tests that mocked the database."""
    if not t.get("files"):
        return {}
    later = later_for(p, t)
    have = {r["id"] for r in p["requirements"] if (r.get("check") or {}).get("command")}
    out: dict[str, list[str]] = {}
    for c in t.get("criteria") or []:
        if criteria.requirement(c) in have and c not in later:
            out.setdefault(criteria.requirement(c), []).append(c)
    return out


def split(t: dict, check: dict | None) -> tuple[list[str], list[str]] | None:
    """(the criteria of the specified leaf `t` a requirement's check fails for, the other criteria it fails for).
    None when the check did not say which criteria fail, or for a ticket that is no specified leaf: it is then held
    to the check as a whole, when it completes the requirement. Each criterion of a feature is in exactly one leaf
    (domain/leaves.py): the recipe manager's TKT-42 (REQ-4.8, .10, .11, all passing, two files) was refused for
    eight criteria of tickets long done, and TKT-23 (REQ-2.2, .6) through six runs for all eleven of REQ-2."""
    v = (check or {}).get("criteria") or {}
    if not t.get("files") or v.get("by") != "criteria":
        return None
    said = v.get("criteria") or {}
    failing = sorted((c for c, ok in said.items() if ok is not True), key=criterion_order)
    own = {c for c in t.get("criteria") or [] if said.get(c) is False}  # one without a test is not its to make pass
    return [c for c in failing if c in own], [c for c in failing if c not in own]


def criterion_order(cid: str) -> tuple[int, ...]:
    return tuple(int(n) for n in cid.removeprefix("REQ-").split(".") if n.isdigit())


def own_failure(req: dict, check: dict, mine: list[str]) -> str:
    """The finding (and the gate's refusal) for a leaf's own criteria that fail: what the check says about them."""
    said = criteria_checks.about(check.get("output", ""), mine)[:OUTPUT_SHOWN]  # the output ends with the app's log
    said = f"{said}\n{check.get('app') or ''}".strip() if said else phases.digest(check.get("output", ""), OUTPUT_SHOWN)
    return OWN_FAIL.format(rid=req["id"], mine=", ".join(mine), cmd=req["check"]["command"], output=said)


def still_open(p: dict, t: dict, rid: str) -> str:
    """The other tickets of the feature that serve `rid` and are not done, as the worker reads them."""
    ids = [x["id"] for x in tickets.owners(p, t["feature"], rid) if x["id"] != t["id"] and x["status"] != "done"]
    return f"{', '.join(ids[:6])}{' and others' if len(ids) > 6 else ''} {'is' if len(ids) == 1 else 'are'}"


def hand_on(pid: str, t: dict, req: dict, theirs: list[str], check: dict, label: str) -> None:
    """The criteria of the requirement that fail and are not `t`'s become a bug of the feature (one per requirement,
    sent back while it keeps failing): an open ticket that serves the requirement, so `t` no longer completes it,
    and the bug, which has no files of its own to stay in, is held to the whole check."""
    rid = req["id"]
    text = HANDED_ON.format(rid=rid, failing=", ".join(theirs), tid=t["id"],
                            mine=", ".join(t.get("criteria") or []) or "none",
                            finding=fixing.fix_instruction(req, {"check": check}, False).strip())
    store.mutate(pid, lambda p: tickets.file_bug(
        p, t["feature"], f"criteria:{rid}", f"{rid}: {', '.join(theirs)} are not met"[:120], text, [rid], label,
        config.TICKET_QA_MAX_FAILS, config.TICKET_MAX_FAILURES))
    store.emit(pid, "info", f"{t['id']} is not held to {', '.join(theirs)} of {rid} (not its criteria): a bug of "
                            f"the feature has them")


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


# The recipe manager's TKT-115 ("handle cases with no matching recipes", no files named): its checks passed four
# times and the QA agent sent it back four times, for the route's parameters, then the tables, then the ids, then the
# route again. Each round cost 30 to 50 minutes on the builder model, and six leaves and two features waited behind
# it. Of the tickets judged by that agent 9 of 17 failed; of the specified leaves, held to their checks, 0 of 25.
JUDGED_OUT = ("QA: this ticket's checks pass (the acceptance checks in its scope, the tests, the run). The QA agent "
              "sent it back {n} times since it was last given to a worker and is not asked again: from here its "
              "checks decide, as for a specified leaf. The feature's QA round holds the feature's requirements.")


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
    requirement or gate, or the QA agent's evidence and fix instructions. Raises NoVerdict. A specified leaf (it has
    `files`) is held to its checks and gates only: no reviewer, no QA agent; its parent is reviewed once all its
    sub-tasks are done (parent_review.py), the feature's requirements when the feature is accepted. Another ticket is
    read by the QA agent, which sends it back TICKET_JUDGE_ROUNDS times at most (judged_out)."""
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
    mine: list[str] = []  # a leaf answers for its own criteria; the others of its requirement get a ticket
    for r in results:
        parts = split(t, r.get("check")) if r["id"] in completes(p, t) - skip and not r["passed"] else None
        if parts is None:
            continue  # passed, a regression, or no word per criterion: judged as a whole, below
        skip.add(r["id"])
        if parts[1]:
            hand_on(pid, t, reqs[r["id"]], parts[1], r["check"], f"{tid} QA")
        if parts[0]:
            mine.append(own_failure(reqs[r["id"]], r["check"], parts[0]))
    findings = [fixing.fix_instruction(reqs[r["id"]], r, False) for r in results
                if not r["passed"] and r.get("outcome") != "NEEDS_REVIEW" and r["id"] not in skip]
    findings += mine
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
    if not judged(p, changed):
        store.emit(pid, "info", f"{tid}: a code ticket of a designed project: its checks and gates decide, no QA judge")
        return True, []
    if judged_out(t):
        n = int(t.get("judge_fails") or 0)
        store.mutate(pid, lambda p: tickets.comment(p, tid, "qa", JUDGED_OUT.format(n=n)))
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
