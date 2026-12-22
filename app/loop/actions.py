"""What the user decides about the loop: answer an agent's question, re-run the DevOps agent, skip or reopen a story,
hand a ticket to a worker, dismiss an exploit, discard the plan."""
from ..agents.briefs import existing_code
from ..core import store
from ..project import (attack_plan, board, clarify, decisions, exploits, feature_plan, filed, stub_plan, ticket_thread,
                       tickets)
from ..workspace import clones, stubs
from . import analysis, audit, environment, features, runner, stubfill


def analyse_codebase(pid: str) -> None:
    """Run the codebase analyst (again) on a project with existing code."""
    if not existing_code(store.load(pid)):
        raise RuntimeError("only projects created from an existing or forked repository are analysed")
    runner.launch(pid, analysis.job)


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
            if t.get("key") in gone and t["status"] in ("ready", "blocked", "failed"):
                tickets.set_status(p, t["id"], "cancelled", "user", f"{xid} dismissed: {reason}")
        return x
    x = store.mutate(pid, change)
    store.emit(pid, "info", f"Exploit {exploits.title(x)} dismissed by you: {x['reason'][:300]}")
    return x


def reconfigure_environment(pid: str) -> None:
    """Run the DevOps agent again (user request)."""
    if not environment.mode_on():
        raise RuntimeError("the DevOps agent is off (Settings → Sandbox), or sandboxes are off")
    if not (store.load(pid).get("plan")):
        raise RuntimeError("there is no plan yet: the DevOps agent sets up the sandbox for the plan")
    runner.launch(pid, lambda pid, ev: environment.configure(pid, ev, runner.meter(store.load(pid)), force=True))


def _story(p: dict, sid: str) -> dict:
    return next((s for s in (p.get("plan") or {}).get("features") or [] if s["id"] == sid), {})


def skip_feature(pid: str, sid: str) -> dict:
    """The user gives up on a story for now: the build goes on with the next one. Its clone and its branch stay as they
    are, so nothing half built reaches the stories after it, and a reopened story continues there."""
    if runner.is_running(pid):
        raise RuntimeError("stop the running job first")

    def skip(p: dict) -> None:
        if _story(p, sid).get("status") not in ("todo", "active"):
            raise RuntimeError(f"{sid} is not an open story")
        if sid == feature_plan.ARCH_ID:
            raise RuntimeError(f"{sid} is what every story is built on: it cannot be skipped")
        feature_plan.skip(p, sid)
        if p.get("halted") == sid:
            p.pop("halted")
    store.mutate(pid, skip)
    store.git_commit(pid, f"story {sid} skipped")
    store.emit(pid, "feature", f"Story {sid} skipped by you: the loop goes on with the next story", feature=sid)
    return store.load(pid)


def reopen_feature(pid: str, sid: str, remark: str = "") -> dict:
    """A skipped or done story is the next one to be built again: its failed tickets and its unfilled stubs get a new
    budget. `remark`: what the user wants changed, a ticket of the story; a done story has nothing else to build, so
    it needs one."""
    if runner.is_running(pid):
        raise RuntimeError("stop the running job first")
    remark = remark.strip()

    def reopen(p: dict) -> None:
        story = _story(p, sid)
        if story.get("status") not in feature_plan.FINISHED:
            raise RuntimeError(f"{sid} is not a finished story")
        if story["status"] == "done" and not remark:
            raise ValueError(f"{sid} is done: say what is to change in it")
        for s in p["plan"]["features"]:
            if s["status"] == "active":
                s["status"] = "todo"  # a later story that had started waits again
        story["status"] = "active"
        features.go_on(p, sid, "story reopened")
        if remark:
            tickets.add(p, sid, remark.splitlines()[0], "bug", remark, by="user", priority="A")
        decisions.log(p, "decision", f"Story {sid} reopened: it is built and checked again before the next one"
                      + (f". You said: {remark}" if remark else ""), "user")
    store.mutate(pid, reopen)
    store.git_commit(pid, f"story {sid} reopened")
    store.emit(pid, "feature", f"Story {sid} reopened by you" + (f": {remark[:300]}" if remark else ""), feature=sid)
    return store.load(pid)


def restart_feature(pid: str, sid: str) -> dict:
    """The user throws the design of a story away: its clone, its branch, its stubs with their tests and its tickets go.
    Its agreed requirements stay, and the next build designs it anew. What other stories built is in development."""
    if runner.is_running(pid):
        raise RuntimeError("stop the running job first")
    p = store.load(pid)
    story = _story(p, sid)
    if not story or sid == feature_plan.ARCH_ID:
        raise RuntimeError(f"{sid} is not a story")
    if story["status"] == "done":
        raise RuntimeError(f"{sid} is done and in the development branch: reopen it and say what is to change")
    clones.discard(pid, sid, features.feature_branch(story))
    found = stubs.read(store.main_workspace(pid))
    names = {n for r in p["requirements"] if r["id"] in story["requirements"] for n in (r["id"], r.get(filed.FILE))}

    def restart(p: dict) -> list[str]:
        tickets.discard(p, sid)
        for r in p["requirements"]:
            if r["id"] in story["requirements"]:
                r.update(check=None, result=None, passed_review=False, fail_streak=0)
        _story(p, sid).update(status="todo", designed=False, rounds=0)
        if p.get("halted") == sid:
            p.pop("halted")
        decisions.log(p, "decision", f"Story {sid} is designed anew: its first design was thrown away", "user")
        return stub_plan.drop_story(p["stub_plan"], sid, names, found) if p.get("stub_plan") else []
    checks = store.mutate(pid, restart)
    clones.forget_checks(pid, {f for c in checks for f in stubfill.tests(c)})
    store.git_commit(pid, f"story {sid} is designed anew")
    store.emit(pid, "feature", f"Story {sid} is designed anew: you threw its design away", feature=sid)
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


JOINS = ("failed", "ready", "blocked")  # a ticket in one of these joins its feature's running lane


def _into_lane(pid: str, tid: str, feature: str, note: str) -> dict:
    """The feature's lane is running: the ticket joins it with priority A (a FAILED one with a new failure budget), and
    the lane's next free worker takes it, instead of a job of its own beside the lane's (refused before: the user had
    to stop the whole feature to retry one ticket)."""
    def go(p: dict) -> None:
        t = tickets.get(p, tid)
        if t is None:
            raise KeyError(tid)
        if t["status"] not in JOINS:
            raise RuntimeError(f"{feature} is being built right now and {tid} is {t['status']}: stop it first")
        if note.strip():
            ticket_thread.comment(p, tid, "user", note)
        t["priority"] = "A"
        tickets.revive_one(p, tid, "user", "given to the worker again by you")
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
            ticket_thread.comment(p, tid, "user", note)
        tickets.hand_over(p, tid, features.worker(t["feature"]))
    out = board.commit_edit(pid, f"{tid} given to the worker", go)
    store.emit(pid, "info", f"{tid} given to the worker by you" + (f": {note.strip()[:300]}" if note.strip() else ""))
    feature = (tickets.get(store.load(pid), tid) or {}).get("feature", "")
    runner.launch(pid, features.work_on, tid, lane=feature, on_done=lambda: features.after_given(pid))
    return out
