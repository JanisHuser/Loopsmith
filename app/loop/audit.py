"""Exploiter only: an app is attacked and reported on; nothing is built, fixed or pushed.

Its code comes from an existing repository (clone, fork), or the project starts empty (local, or a new GitHub
repository): its code is copied into the project's folder later, or the Exploitation tab names a service whose commands
install and start what is attacked. Until one of them is there, nothing is started (missing()).

A project created that way (p["exploiter"] = "only") has no requirements and no plan. What the attack needs is made
here, with the parts the build loop uses: the codebase analysis, a small plan (how the app is installed and started, and
what it promises: exploiter.Surveyor), the sandbox environment (DevOps) and the check of the plan's commands. Then the
exploiter attacks the app (app/loop/attack.py). Every run looks for new exploits and fires the known ones again.

The findings are on the Quality page and in REPORT.md. When the project is switched to building later, the open ones
become bugs like any other; the small plan is dropped then, so the Architect makes a real one.
"""
from ..agents.exploiter import Surveyor
from ..core import store
from ..project import attack_plan, exploits
from ..workspace import sandbox, survey
from . import analysis, attack, environment, plan_repair, report, runner

KEY = "audit"  # marks the small plan
EMPTY = ("none", "new")  # repositories that start without code: it is copied into the project's folder
NO_CODE = "no_code"  # marks the small plan of a repository without code: it is made again once the code is there


def has_code(pid: str) -> bool:
    """Code copied into a local project's folder counts once it is committed: that is done here."""
    if store.load(pid)["repo"].get("mode", "none") in EMPTY:
        store.git_commit(pid, "the app's code")
    return survey.has_code(survey.survey(store.workspace(pid)))


def missing(pid: str) -> str:
    """Why there is nothing to attack yet, and what brings it; '' when there is."""
    if attack_plan.of(store.load(pid))["target"] or has_code(pid):
        return ""
    return (f"There is no app to attack yet: the repository has no code. Copy the app's code into "
            f"{store.workspace(pid)}, or let @honeypot set up what is attacked: ask it in a chat, or set the commands "
            f"that install and start it yourself under Exploitation → Setup. Then press Attack.")


def start(pid: str) -> None:
    """Queue the attack."""
    if not sandbox.enabled():
        raise RuntimeError("the exploiter needs sandboxes: it only attacks an app in an isolated one "
                           "(Settings → Sandbox)")
    if why := missing(pid):
        raise RuntimeError(why)
    runner.launch(pid, run)


def created(pid: str) -> None:
    """A new project: attacked at once when there is something to attack, else it says what brings it."""
    if why := missing(pid):
        runner.phase(pid, "draft", why)
        return
    start(pid)


def make_plan(pid: str, stop_ev) -> None:
    """How to install and start the app, from the analysis. A repository Loopsmith worked on before brings its plan."""
    p = store.load(pid)
    code = has_code(pid)
    if p.get("plan") and not (p["plan"].get(NO_CODE) and code):
        return
    if not code:  # only the service of the Exploitation tab is attacked: there is no app of the project to survey
        store.update(pid, plan={"contract": "", "setup_command": "", "run": {"start": "", "ready": "", "smoke": ""},
                                KEY: True, NO_CODE: True, "test": {"command": ""}, "tasks": []})
        return
    runner.phase(pid, "planning", "Exploiter: how is the app started, and what does it promise?")
    runner.step(pid, "attack", "Exploiter: how is the app started, and what does it promise?")
    found = Surveyor(pid, should_stop=stop_ev.is_set, meter=runner.meter(p)).survey()
    runner.check(stop_ev)
    store.update(pid, plan={**found, KEY: True, "test": {"command": ""}, "tasks": []})
    store.git_commit(pid, "how the app is started")


def forget_plan(p: dict) -> None:
    """The project is built from now on: the Architect plans it."""
    if (p.get("plan") or {}).get(KEY):
        p.update(plan=None, built=False)


def run(pid: str, stop_ev) -> None:
    if has_code(pid):
        analysis.ensure(pid, stop_ev)
    make_plan(pid, stop_ev)
    environment.configure(pid, stop_ev, runner.meter(store.load(pid)))
    plan_repair.heal(pid, stop_ev)  # a setup command that fails, or a start that starts nothing, is corrected first
    plan_repair.repair(pid, stop_ev, "")
    runner.phase(pid, "verifying", "Exploiter: attacking the app")
    attack.check(pid, stop_ev, audit=True)
    runner.phase(pid, *outcome(store.load(pid)))
    report.write_report(pid)
    store.git_commit(pid, "attack report")


def outcome(p: dict) -> tuple[str, str]:
    """The project's status and its line. Only an attack that was finished and found nothing is "done"."""
    working = [x for x in exploits.all_(p) if x["status"] in ("open", "noted")]
    if working:
        return "needs_attention", (f"{len(working)} exploit(s) work against the app: "
                                   + "; ".join(exploits.title(x) for x in working[:5]))
    rec = (p.get("attacks") or {}).get("main") or {}
    if rec.get("status") == "clean":
        return "done", "The app held: the exploiter found nothing that works"
    what = "was not attacked" if rec.get("status") == "unavailable" else "was not attacked to the end"
    return "needs_attention", f"The app {what}: {rec.get('detail', '')[:300]}"
