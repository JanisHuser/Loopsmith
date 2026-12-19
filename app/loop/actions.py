"""What the user decides about the loop: draft/refine stories, answer clarifications, approve or reject at an
approval point, re-run the DevOps agent, skip or reopen a feature, hand a ticket to a worker, discard the plan."""
from ..agents.briefs import existing_code
from ..core import store
from ..project import attack_plan, board, clarify, exploits, lifecycle, feature_plan, tickets
from ..workspace import branches, clones
from . import analysis, audit, delivery, discovery, environment, pipeline, runner, features


def draft_requirements(pid: str) -> None:
    """Thinker (product concept, when missing) + Realist (user stories)."""
    runner.launch(pid, discovery.draft)


def analyse_codebase(pid: str) -> None:
    """Run the codebase analyst (again) on a project with existing code."""
    if not existing_code(store.load(pid)):
        raise RuntimeError("only projects created from an existing or forked repository are analysed")
    runner.launch(pid, analysis.job)


def refine_requirements(pid: str) -> None:
    """Realist again over the current concept and stories."""
    runner.launch(pid, discovery.refine)


def answer_clarification(pid: str, cid: str, text: str) -> dict:
    p = store.load(pid)
    clarify.answer(p, cid, text)
    store.save(p)
    store.git_commit(pid, f"clarification {cid} answered")
    store.emit(pid, "clarification", f"{cid} answered: {text[:300]}")
    return store.load(pid)


def set_exploiter(pid: str, mode: str) -> None:
    """When the project's app is attacked (exploits.MODES; '' = the global setting)."""
    if mode and mode not in exploits.MODES:
        raise ValueError(f"unknown mode {mode!r}; use {', '.join(exploits.MODES)}")
    if runner.is_running(pid):
        raise RuntimeError("stop the running loop before changing this")

    def change(p: dict) -> None:
        p["exploiter"] = mode
        if mode != exploits.ONLY:
            audit.forget_plan(p)
    store.mutate(pid, change)


def set_attack_plan(pid: str, methods: list[str], target: dict) -> None:
    """What the exploiter attacks and how (the Exploitation tab)."""
    if runner.is_running(pid):
        raise RuntimeError("stop the running loop before changing this")
    store.mutate(pid, lambda p: attack_plan.change(p, methods, target))


def dismiss_exploit(pid: str, xid: str, reason: str) -> dict:
    """The user accepts an exploit: it blocks nothing any more, and its ticket is cancelled unless somebody works on
    it (QA then passes it on the exploit)."""
    def change(p: dict) -> dict:
        x = exploits.dismiss(p, xid, reason)
        gone = {exploits.key(e) for e in exploits.all_(p) if e["status"] == "dismissed"}
        for t in tickets.all_(p):
            if t.get("key") in gone and t["status"] in ("backlog", "ready", "blocked", "failed"):
                tickets.set_status(p, t["id"], "cancelled", "user", f"{xid} dismissed: {reason}")
                tickets.refresh(p, t["feature"])
        return x
    x = store.mutate(pid, change)
    store.emit(pid, "info", f"Exploit {exploits.title(x)} dismissed by you: {x['reason'][:300]}")
    return x


def _reject(p: dict, gate: str, note: str) -> None:
    if gate == "acceptance":
        p["notes"] = [*(p.get("notes") or []), f"Acceptance feedback: {note}"] if note else p.get("notes", [])
        p.update(status="needs_attention", phase_detail="Not accepted: your feedback is now guidance for the agents")
    elif gate == "architecture":
        p.update(plan=None, built=False, plan_feedback=note, status="draft", phase_detail="Architecture rejected")
        for r in p["requirements"]:
            r.update(check=None, result=None, passed_review=False)
    else:  # concept / requirements / scope: back to discovery or requirements with the feedback
        if note:
            p["answers"] = (p.get("answers", "") + f"\n\nFeedback on the {gate}: {note}").strip()
        p.update(status="draft", phase_detail=f"{gate.capitalize()} rejected: revise it, then run the loop")


def resolve_approval(pid: str, approve: bool, feedback: str = "") -> dict:
    """The user's decision on the pending approval. Approve resumes the loop; reject sends the project back."""
    if runner.is_running(pid):
        raise RuntimeError("the loop is running")
    p = store.load(pid)
    req = lifecycle.decide(p, approve, feedback.strip())
    gate = req["gate"]
    note = req["feedback"]
    if not approve:
        _reject(p, gate, note)
    elif gate == "acceptance":
        lifecycle.set_stage(p, "completed", "accepted by the user", "user")
        p.update(status="done", phase_detail="Accepted by you")
    else:
        p["status"] = "draft"
    store.save(p)
    store.git_commit(pid, f"{gate} {'approved' if approve else 'rejected'}")
    store.emit(pid, "approval", f"{req['title']}: {'approved' if approve else 'rejected'}"
               + (f" ({note[:200]})" if note else ""), gate=gate)
    if approve and gate != "acceptance":
        pipeline.start_build(pid)
    return store.load(pid)


def reconfigure_environment(pid: str) -> None:
    """Run the DevOps agent again (user request)."""
    if not environment.mode_on():
        raise RuntimeError("the DevOps agent is off (Settings → Sandbox), or sandboxes are off")
    if not (store.load(pid).get("plan")):
        raise RuntimeError("there is no plan yet: the DevOps agent sets up the sandbox for the plan")
    runner.launch(pid, lambda pid, ev: environment.configure(pid, ev, runner.meter(store.load(pid)), force=True))


def skip_feature(pid: str, sid: str) -> dict:
    """The user gives up on a stuck feature: carry it over and let the loop go on with the next one."""
    if runner.is_running(pid):
        raise RuntimeError("stop the running job first")
    p = store.load(pid)
    feature = next((s for s in (p.get("plan") or {}).get("features") or [] if s["id"] == sid), None)
    if feature is None or feature["status"] in ("done", "carried"):
        raise RuntimeError(f"{sid} is not an open feature")
    feature_plan.carry_over(p, sid, "skipped by the user")
    store.save(p)
    store.git_commit(pid, f"feature {sid} skipped")
    branch = features.feature_branch(feature)
    if clones.exists(pid, sid):  # what it built goes on, like a carry-over
        with store.in_feature(pid, sid):
            delivery.end_feature(pid, branch, f"Feature {sid} skipped")
    elif branches.exists(store.workspace(pid), branch):
        delivery.end_feature(pid, branch, f"Feature {sid} skipped")
    store.emit(pid, "feature", f"Feature {sid} skipped by you: the loop continues with the next feature", feature=sid)
    return store.load(pid)


def reopen_feature(pid: str, sid: str) -> dict:
    """Undo a carry-over: the feature becomes the active one again and its failed tickets go back to the backlog
    with priority A and a new failure budget, so the next run builds and QA-checks them before any later feature."""
    if runner.is_running(pid):
        raise RuntimeError("stop the running job first")
    p = store.load(pid)
    plan_features = (p.get("plan") or {}).get("features") or []
    feature = next((s for s in plan_features if s["id"] == sid), None)
    if feature is None or feature["status"] not in ("done", "carried"):
        raise RuntimeError(f"{sid} is not a finished feature")
    for s in plan_features:
        if s["status"] == "active" and s["id"] != sid:
            s["status"] = "todo"  # a later feature that had started waits again
    feature.update(status="active", carried=[])
    tickets.reopen_failed(p, sid, "feature reopened")
    lifecycle.log(p, "decision", f"Feature {sid} reopened: its open tickets are built and QA-checked again before "
                  f"the next feature", "user")
    store.save(p)
    store.git_commit(pid, f"feature {sid} reopened")
    store.emit(pid, "feature", f"Feature {sid} reopened by you", feature=sid)
    return store.load(pid)


def replan(pid: str) -> None:
    if runner.is_running(pid):
        raise RuntimeError("stop the running job first")
    p = store.load(pid)
    p["plan"] = None
    p["built"] = False
    for r in p["requirements"]:
        r["check"] = None
        r["result"] = None
        r["passed_review"] = False
    store.save(p)


JOINS = ("failed", "backlog", "ready", "blocked")  # a ticket in one of these joins its feature's running lane


def _into_lane(pid: str, tid: str, feature: str, note: str) -> dict:
    """The feature's lane is running: the ticket joins it with priority A (a FAILED one with a new failure budget), and
    the lane's next free worker takes it, instead of a job of its own beside the lane's (refused before: the user had
    to stop the whole feature to retry one ticket)."""
    def go(p: dict) -> None:
        t = tickets.get(p, tid)
        if t is None:
            raise KeyError(tid)
        if not tickets.is_leaf(p, t):
            raise ValueError(f"{tid} has sub-tasks: give those to the worker")
        if t["status"] not in JOINS:
            raise RuntimeError(f"{feature} is being built right now and {tid} is {t['status']}: stop it first")
        if note.strip():
            tickets.comment(p, tid, "user", note)
        t["priority"] = "A"
        tickets.revive_one(p, tid, "user", "given to the worker again by you")
        tickets.refresh(p, feature)
    out = board.commit_edit(pid, f"{tid} back into {feature}'s lane", go)
    store.emit(pid, "info", f"{tid} given to the worker by you: it joins {feature}'s running lane with priority A"
                            + (f": {note.strip()[:300]}" if note.strip() else ""))
    return out


def give_to_worker(pid: str, tid: str, note: str = "") -> dict:
    """Start a worker on one ticket now, outside the feature loop (features.work_on); QA checks it afterwards. While
    its feature's lane runs, the ticket joins that lane instead (_into_lane).
    `note`: the user's instructions, posted as a comment the worker reads and answers."""
    feature = (tickets.get(store.load(pid), tid) or {}).get("feature", "")
    if runner.is_running(pid, feature):
        return _into_lane(pid, tid, feature, note)

    def go(p: dict) -> None:
        t = tickets.get(p, tid)
        if t is None:
            raise KeyError(tid)
        if not any(s["id"] == t["feature"] for s in (p.get("plan") or {}).get("features") or []):
            raise ValueError(f"{tid} has no feature in the plan: run the loop once to plan the project")
        if note.strip():
            tickets.comment(p, tid, "user", note)
        tickets.hand_over(p, tid, features.worker(t["feature"]))
    out = board.commit_edit(pid, f"{tid} given to the worker", go)
    store.emit(pid, "info", f"{tid} given to the worker by you" + (f": {note.strip()[:300]}" if note.strip() else ""))
    feature = (tickets.get(store.load(pid), tid) or {}).get("feature", "")
    runner.launch(pid, features.work_on, tid, lane=feature, on_done=lambda: features.after_given(pid))
    return out
