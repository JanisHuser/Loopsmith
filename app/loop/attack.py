"""The attack: the last thing that happens to a feature (and to the whole project) before it is delivered, once its
requirements and gates pass. The exploiter (app/agents/exploiter.py) tries to break a throwaway copy of the app in the
arena (app/workspace/arena.py).

  1. replay: the open exploits (also those found in a feature built side by side: the same weak spot may be in this
     code) and every fixed one are fired again. While one works nothing new is looked for;
  2. hunt: the exploiter looks for new ones, once per attack method the user chose (app/project/attack_plan.py; each is
     a lane on the Exploitation tab), one after the other in the same arena, at most EXPLOITER_MAX_HUNTS times
     until the code holds. Code that held before is not attacked again;
  3. confirm: what it found is fired once more in a NEW arena, which the exploiter never touched;
  4. judge: an agent that did not find it decides whether it is a defect (ExploitJudge). It decides again when a fix did
     not hold REJUDGE_AFTER times, so a finding nobody can fix cannot hold up the project for ever.

check() returns the exploits that block. app/loop/features.py and pipeline.py file them as bugs; ticket_qa.py fires the
exploit again (retest) before such a bug is done. When the app cannot be attacked (no sandboxes, it does not start
without a network), that is said in the log and in REPORT.md: it never counts as a pass.
"""
from functools import partial

from ..agents.exploiter import Exploiter, ExploitJudge
from ..core import config, store
from ..project import attack_plan, exploits
from ..workspace import arena, treeguard
from . import runner

REJUDGE_AFTER = 2


def applies(p: dict, sid: str) -> bool:
    """Whether the code of feature `sid` ('' = the whole project) is attacked."""
    mode = exploits.mode(p, config.EXPLOITER)
    return mode == "features" or (mode in ("final", exploits.ONLY) and not sid)


def check(pid: str, stop_ev, audit: bool = False) -> list[dict]:
    """Attack the current workspace (main, or the lane's feature). Returns the exploits that block its delivery.
    audit: nobody fixes anything (app/loop/audit.py), so every run looks for new exploits, whatever is known."""
    sid = store.lane(pid)
    if not applies(store.load(pid), sid):
        return []
    store.git_commit(pid, "save before the attack")
    p, where = store.load(pid), sid or "main"
    code = attack_plan.stamp(p, treeguard.code_state(store.workspace(pid)))
    if not audit and not exploits.open_(p, sid) and exploits.clean(p, code):
        return []
    runner.step(pid, "attack", "Exploiter: attacking the app in an isolated sandbox")
    status, detail = "incomplete", ""
    try:
        status, detail = _attack(pid, stop_ev, sid, where, audit)
    except arena.Unavailable as e:
        runner.check(stop_ev)  # a stop ends the commands in the arena as well
        status, detail = "unavailable", str(e)
        store.emit(pid, "warn", f"{where} was NOT attacked: {detail[:400]}", role="exploiter")
    finally:
        store.mutate(pid, lambda p: attack_plan.settle(p, where, "unavailable" if status == "unavailable"
                                                       else "incomplete"))
    blocking = exploits.open_(store.load(pid), sid)
    if blocking:
        status = "exploited"
        store.emit(pid, "warn", f"The exploiter broke {where}: {', '.join(exploits.title(x) for x in blocking)}",
                   role="exploiter")
    store.mutate(pid, lambda p: exploits.record(p, where, status, code, detail))
    return blocking


def _attack(pid: str, stop_ev, sid: str, where: str, audit: bool) -> tuple[str, str]:
    """Replay, hunt, confirm, judge. Returns how it ended (exploits.record) and what there is to say about it."""
    plan = attack_plan.of(store.load(pid))
    others = [x for x in exploits.to_replay(store.load(pid), sid) if x.get("target", {}) != plan["target"]]
    for x in others:  # proved against what was attacked before the user chose something else
        _replay_elsewhere(pid, stop_ev, x, rejudge=not audit)
    with arena.opened(pid, plan["target"]) as a:
        for x in exploits.to_replay(store.load(pid), sid):
            runner.check(stop_ev)
            if x.get("target", {}) == plan["target"]:
                _replay(pid, stop_ev, a, x, rejudge=not audit)
        if not audit and exploits.open_(store.load(pid), sid):
            return "exploited", ""
        if not audit and exploits.hunts(store.load(pid), where) >= max(1, int(config.EXPLOITER_MAX_HUNTS)):
            return "clean", "the known exploits are fixed; no further search (Searches for new exploits)"
        store.mutate(pid, lambda p: exploits.hunted(p, where))
        store.mutate(pid, lambda p: attack_plan.begin(p, where))
        found, said, unfinished = _hunt(pid, stop_ev, a, where, plan["methods"])
    if found:
        _confirm(pid, stop_ev, sid, found, plan["target"])
    held = {f["method"] for f in found} - _broken(store.load(pid), sid)
    for m in plan["methods"]:
        end = "incomplete" if m in unfinished else "clean" if m in held or not any(
            f["method"] == m for f in found) else "exploited"
        store.mutate(pid, partial(attack_plan.move, where=where, method=m, stage=end))
    if unfinished:
        names = ", ".join(attack_plan.METHODS[m][0] for m in unfinished)
        store.emit(pid, "warn", f"The attack on {where} was not finished: {names}", role="exploiter")
        return "incomplete", f"not finished: {names}\n{said}"
    if not exploits.open_(store.load(pid), sid):
        store.emit(pid, "info", f"{where} held against the exploiter: {said[:400]}", role="exploiter")
    return "clean", said


def _hunt(pid: str, stop_ev, a: arena.Arena, where: str, methods: list[str]) -> tuple[list[dict], str, list[str]]:
    """One hunt per method: what was found, what the exploiter said, the methods it did not finish."""
    found: list[dict] = []
    said, unfinished = [], []
    for m in methods:
        runner.check(stop_ev)
        name = attack_plan.METHODS[m][0]
        runner.step(pid, "attack", f"Exploiter: {name.lower()} attacks on {where}")
        store.mutate(pid, partial(attack_plan.move, where=where, method=m, stage=attack_plan.HUNT))
        agent = Exploiter(pid, a, m, list(found), should_stop=stop_ev.is_set, meter=runner.meter(store.load(pid)))
        res = agent.run()
        runner.check(stop_ev)
        text = str(res.get("result") or "")
        found += agent.found
        said.append(f"{name}: {text}")
        done = res.get("tool") == agent.terminal
        if not done:
            unfinished.append(m)
        stage = attack_plan.CONFIRM if agent.found else "clean" if done else "incomplete"
        store.mutate(pid, partial(attack_plan.move, where=where, method=m, stage=stage, detail=text))
    return found, "\n".join(said), unfinished


def _broken(p: dict, sid: str) -> set[str]:
    """The methods with an exploit that works in `sid`."""
    return {x["method"] for x in exploits.all_(p) if x["status"] in attack_plan.WORKS and x["feature"] == sid}


def _replay_elsewhere(pid: str, stop_ev, x: dict, rejudge: bool) -> None:
    runner.check(stop_ev)
    try:
        with arena.opened(pid, x.get("target", {})) as a:
            _replay(pid, stop_ev, a, x, rejudge)
    except arena.Unavailable as e:  # it stays as it is: open ones go on blocking
        runner.check(stop_ev)
        store.emit(pid, "warn", f"{x['id']} could not be fired again: {str(e)[:400]}", role="exploiter")


def _confirm(pid: str, stop_ev, sid: str, found: list[dict], target: dict) -> None:
    """Fire the findings again where the exploiter could not prepare anything, and have the ones that work judged."""
    proven = []
    with arena.opened(pid, target) as a:
        for f in found:
            runner.check(stop_ev)
            shot = a.fire(f["script"])
            if shot.worked:
                proven.append({**f, "output": shot.output, "honeytoken": shot.canary})
            else:
                store.emit(pid, "info", f"Exploit not confirmed in a fresh sandbox, dropped: {f['title']}",
                           role="exploiter")
    for f in proven:
        why = "" if f.get("honeytoken") else _judge(pid, stop_ev, f)
        x = store.mutate(pid, partial(exploits.add, finding=f, feature=sid, blocks_from=config.EXPLOITER_BLOCKS_FROM,
                                      dismissed=why))
        store.emit(pid, "warn" if x["status"] == "open" else "info", f"Exploit {exploits.title(x)} [{x['status']}]"
                   + (f": {why[:300]}" if why else ""), role="exploiter")


def _judge(pid: str, stop_ev, finding: dict, tries: int = 0) -> str:
    """Why the finding is no defect, '' when it is one."""
    runner.step(pid, "attack", f"Judging an exploit: {finding['title'][:100]}")
    why = ExploitJudge(pid, finding, tries, should_stop=stop_ev.is_set, meter=runner.meter(store.load(pid))).dismissal()
    runner.check(stop_ev)
    return why


def _replay(pid: str, stop_ev, a: arena.Arena, x: dict, rejudge: bool = True) -> dict:
    """Fire a known exploit again and record the result. A script that hangs shows no fix: the app does not answer."""
    shot = a.fire(x["script"])
    works = shot.worked or (shot.hung and x["status"] == "open")
    was, sid = x["status"], store.lane(pid)
    if exploits.elsewhere(x, sid):
        if shot.worked:
            x = store.mutate(pid, lambda p: exploits.adopt(p, x["id"], sid, shot.output))
            store.emit(pid, "warn", f"Exploit {exploits.title(x)}: works in {sid} too", role="exploiter")
        return x
    x = store.mutate(pid, lambda p: exploits.replayed(p, x["id"], works, shot.output, sid))
    if rejudge and works and x["streak"] > REJUDGE_AFTER and (why := _judge(pid, stop_ev, x, x["streak"] - 1)):
        x = store.mutate(pid, lambda p: exploits.dismiss(p, x["id"], why))
    if x["status"] != was:
        store.emit(pid, "warn" if x["status"] == "open" else "info",
                   f"Exploit {exploits.title(x)}: {was} → {x['status']}", role="exploiter")
    return x


def retest(pid: str, stop_ev, xid: str) -> str:
    """QA of the ticket that fixes exploit `xid`: '' when it no longer works (or is no defect after all), else the
    finding for the worker."""
    x = exploits.get(store.load(pid), xid)
    if x["status"] in ("dismissed", "noted"):
        return ""
    store.git_commit(pid, f"save before firing {xid} again")
    runner.step(pid, "attack", f"Exploiter: does {xid} still work?")
    try:
        with arena.opened(pid, x.get("target", {})) as a:
            x = _replay(pid, stop_ev, a, x)
    except arena.Unavailable as e:  # the attack before the delivery fires it again
        runner.check(stop_ev)
        store.emit(pid, "warn", f"{xid} could not be fired again: {str(e)[:400]}", role="exploiter")
        return ""
    return exploits.instruction(x) if x["status"] == "open" else ""
