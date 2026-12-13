"""The prod check, before every QA round (app/loop/verify.py, so ticket QA and the feature's QA rounds): does the app
start in a FRESH prod sandbox, made from the base image and the project's base + prod playbooks only?

  1. probe: throw the workspace's prod sandbox away, create it again (cached image or the playbooks), start the app
     and wait until it is ready (no smoke: what it answers is QA's business), then stop it. Playbooks that failed
     while the sandbox was created count as a failure too.
  2. when that fails, the same start in the dev sandbox (setup command first) tells who owns the failure: the app
     does not start there either -> its code, QA's to report; it does -> the prod environment lacks something.
  3. an environment gap goes to the DevOps agent (devops.ProdRepair), which fixes the playbooks with check_prod as its
     tool, then the probe runs again; up to PROD_CHECK_FIXES times.

It never blocks QA: when DevOps cannot fix it, QA runs anyway and the run gate's result carries the reason. Only with
sandboxes on (the prod sandbox is a container of its own), the DevOps agent on, ansible/prod.yml and a start command.
The outcome is saved per workspace in the project's environment record, `prod` (main, or the feature's id).
"""
import time

from ..agents import devops
from ..core import config, guidance, store
from ..workspace import branches, phases, playbooks, sandbox
from ..workspace.shell import run_shell
from . import environment, runner

SMOKE_TIMEOUT = 10


def _sid(pid: str) -> str:
    key = sandbox.key_for(store.workspace(pid))
    return key[1] if key else ""


def applies(p: dict) -> bool:
    run = (p.get("plan") or {}).get("run") or {}
    return (sandbox.enabled() and environment.mode_on() and bool((run.get("start") or "").strip())
            and playbooks.has_profile(store.workspace(p["id"]), "prod"))


def _start_only(p: dict) -> dict:
    run = p["plan"].get("run") or {}
    return {"start": run.get("start", ""), "ready": run.get("ready", "")}


def probe(pid: str) -> dict:
    """The app in a fresh prod sandbox: phases.run_app's result, failed when the playbooks failed."""
    p = store.load(pid)
    ws = store.workspace(pid)
    with sandbox.fresh_prod(ws, "prod check"):
        res = phases.run_app(ws, _start_only(p), guidance.effective(p)["RUN_READY_TIMEOUT"], SMOKE_TIMEOUT)
        code, note = run_shell(f"cat {playbooks.PROVISION_NOTE} 2>/dev/null", ws, 30)
    if code == 0 and note.strip() and res.get("passed"):
        res.update(passed=False, stage="provision", detail="the app started, but the prod sandbox's playbooks failed",
                   log=f"{res.get('log', '')}\n[sandbox: {note.strip()[-1500:]}]")
    return res


def probe_dev(pid: str) -> dict:
    """The same start in the workspace's dev sandbox, the plan's setup command first."""
    p = store.load(pid)
    return phases.run_app(store.workspace(pid), _start_only(p), guidance.effective(p)["RUN_READY_TIMEOUT"],
                          SMOKE_TIMEOUT, setup=p["plan"].get("setup_command") or "")


def describe(res: dict) -> str:
    if res.get("passed"):
        return "PASS: the app started and became ready in a fresh prod sandbox"
    return (f"FAIL at {res.get('stage')}: {res.get('detail')}\napp log (tail):\n{(res.get('log') or '')[-2500:]}")


def _key(pid: str) -> str:
    """What the outcome depends on: the plan, the playbooks and the code."""
    ws = store.workspace(pid)
    return f"{environment.fingerprint(store.load(pid).get('plan'), ws)}:{branches.head(ws)}"


def _record(pid: str, sid: str, rec: dict) -> dict:
    rec = {**rec, "at": round(time.time(), 1)}

    def change(p: dict) -> None:
        p.setdefault("environment", {}).setdefault("prod", {})[sid or "main"] = rec
    store.mutate(pid, change)
    return rec


def last(p: dict, sid: str = "") -> dict:
    return ((p.get("environment") or {}).get("prod") or {}).get(sid or "main") or {}


def check(pid: str, stop_ev) -> dict:
    """The prod check (see the module doc). Returns the saved record ({} when it does not apply):
    status ok | fixed | code (the app does not start in dev either) | failed (DevOps could not fix it)."""
    p = store.load(pid)
    if not applies(p):
        return {}
    sid, key = _sid(pid), _key(pid)
    if last(p, sid).get("key") == key:
        return last(p, sid)  # plan, playbooks and code as at the last check: same outcome
    runner.step(pid, "prod_check", "DevOps: does the app start in a fresh prod sandbox?")
    res = probe(pid)
    runner.check(stop_ev)
    if res.get("passed"):
        return _record(pid, sid, {"status": "ok", "key": key, "detail": describe(res)})
    if not probe_dev(pid).get("passed"):
        runner.check(stop_ev)
        return _record(pid, sid, {"status": "code", "key": key, "detail": "the app does not start in the dev sandbox "
                                  "either: its code, not the prod environment (QA reports it)\n" + describe(res)})
    store.emit(pid, "environment", f"prod check: the app starts in dev but not in a fresh prod sandbox: "
                                   f"{res.get('detail')}", role="devops")
    for attempt in range(1, max(0, config.PROD_CHECK_FIXES) + 1):
        runner.step(pid, "prod_check", f"DevOps: fixing the prod playbooks ({attempt}/{config.PROD_CHECK_FIXES})")
        agent, written = devops.ProdRepair(pid, describe(res), lambda: describe(probe(pid)),
                                           should_stop=stop_ev.is_set,
                                           meter=runner.meter(store.load(pid))).work()
        runner.check(stop_ev)
        if written:
            store.git_commit(pid, f"environment: prod playbooks fixed ({', '.join(written)})")
            _keep_environment_current(pid)
        res = probe(pid)
        runner.check(stop_ev)
        if res.get("passed"):
            rec = _record(pid, sid, {"status": "fixed", "key": _key(pid), "detail": describe(res),
                                     "summary": str(agent.get("result") or "")[:1500], "written": written})
            store.emit(pid, "environment", f"prod check: fixed by DevOps ({', '.join(written) or 'no playbook'}): "
                                           f"{rec['summary'][:300]}", role="devops")
            return rec
    rec = _record(pid, sid, {"status": "failed", "key": _key(pid), "detail": describe(res)})
    store.emit(pid, "warn", f"prod check: the app still does not start in a fresh prod sandbox: {res.get('detail')}; "
                            f"QA runs anyway", role="devops")
    return rec


def _keep_environment_current(pid: str) -> None:
    """DevOps changed the playbooks itself: the environment record stays ready (no full DevOps run for that)."""
    fp = environment.fingerprint(store.load(pid).get("plan"), store.workspace(pid))

    def change(p: dict) -> None:
        if (p.get("environment") or {}).get("status") == "ready":
            p["environment"]["fingerprint"] = fp
    store.mutate(pid, change)


def gate_note(rec: dict) -> str:
    """For the run gate's detail when the check failed."""
    if rec.get("status") != "failed":
        return ""
    return "the app does not start in a fresh prod sandbox and DevOps could not fix the playbooks (see the prod check)"
