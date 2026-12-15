"""The tools of @honeypot (app/agents/chat.py: HoneypotChat), the chat agent that sets up the honeypot: the sandbox the
exploiter attacks.

The honeypot is described by commands only (app/project/attack_plan.py, the Exploitation tab's target): setup installs
it while the sandbox still has a network, start runs it once the network is cut, ready says it answers, and the
contract says what it promises. The user says what should run there ("WordPress 4.7", "the admin API of this repo");
the agent works the commands out, tries them in the arena itself (app/workspace/arena.py: a fresh sandbox, setup, the
network cut, start, ready), and saves them. Only commands that came up in a trial can be saved, so what the exploiter
later attacks is known to run.
"""
import hashlib
import json
from collections.abc import Callable

from ..core import store
from ..project import attack_plan, honeypot_setup
from ..workspace import arena, sandbox, survey

TRIED = "honeypot_tried"  # project.json: the fingerprint of the last commands that came up in a trial


def fingerprint(setup: str, start: str, ready: str) -> str:
    return hashlib.sha256(json.dumps([setup.strip(), start.strip(), ready.strip()]).encode()).hexdigest()[:16]


def describe(p: dict) -> str:
    """What the honeypot is now."""
    plan = attack_plan.of(p)
    t = plan["target"]
    if t:
        what = (f"A service of its own: {t.get('name') or '(no name)'}\n  setup: {t.get('setup') or '(none)'}\n"
                f"  start: {t['start']}\n  ready: {t.get('ready') or '(none)'}\n"
                f"  contract: {t.get('contract') or '(none)'}")
    else:
        how = attack_plan.commands(p, {})
        what = ("The project's own app, as its plan starts it: "
                + (f"start `{how['start']}`" if how["start"] else "the plan has no start command yet"))
    ws = store.workspace(p["id"])
    code = survey.has_code(survey.survey(ws))
    kept = honeypot_setup.read(ws)
    if kept and kept != t:
        what += (f"\nIN THE REPOSITORY ({honeypot_setup.DIR}/), not in use: {kept.get('name') or '(no name)'}, start "
                 f"`{kept['start']}`. Try and save it to attack it.")
    return (f"HONEYPOT: {what}\nATTACK METHODS: {', '.join(plan['methods'])}\n"
            f"REPOSITORY: {'has code' if code else 'no code (only what setup installs runs in the honeypot)'}\n"
            f"SANDBOXES: {'on' if sandbox.enabled() else 'OFF: nothing can be tried or attacked'}")


def tool_hooks(pid: str) -> dict[str, Callable[..., str]]:
    def busy() -> str:
        from ..loop import runner  # agents never import the loop at module level
        return ("error: a job is running for this project and holds the arena. Tell the user to try again when it "
                "has finished, or to stop it.") if runner.is_running(pid) else ""

    def show_honeypot():
        return describe(store.load(pid))

    def try_honeypot(start, setup="", ready="", probe="", name=""):
        if not str(start or "").strip():
            return "error: give the start command that runs the honeypot in the foreground"
        if not sandbox.enabled():
            return ("error: sandboxes are off, and a honeypot only ever runs in one. Tell the user to turn them on "
                    "in Settings → Sandbox; nothing can be tried before.")
        if err := busy():
            return err
        target = {"name": str(name or ""), "setup": str(setup or ""), "start": str(start), "ready": str(ready or "")}
        try:
            with arena.opened(pid, target) as lab:
                seen = lab.probe(probe) if str(probe or "").strip() else ""
        except arena.Unavailable as e:
            return (f"error: the honeypot did not come up: {e}\nCorrect the command that failed and call "
                    "try_honeypot again.")
        tried = fingerprint(target["setup"], target["start"], target["ready"])
        store.mutate(pid, lambda p: p.update({TRIED: tried}))
        return ("The honeypot came up: setup ran with a network, then the network was cut and it started and became "
                "ready. These commands can be saved with save_honeypot."
                + (f"\n\nPROBE `{probe}`:\n{seen}" if seen else ""))

    def save_honeypot(start, setup="", ready="", name="", contract=""):
        if store.load(pid).get(TRIED) != fingerprint(str(setup or ""), str(start or ""), str(ready or "")):
            return ("error: these exact commands have not come up in a trial yet. Call try_honeypot with them "
                    "first; only commands that run are saved.")
        if err := busy():
            return err
        from ..loop import actions
        target = {"name": name, "setup": setup, "start": start, "ready": ready, "contract": contract}
        try:
            actions.set_attack_plan(pid, attack_plan.of(store.load(pid))["methods"], target)
        except (RuntimeError, ValueError) as e:
            return f"error: {e}"
        store.emit(pid, "info", f"Honeypot saved: {name or start}", role="honeypot")
        return ("Saved: the exploiter attacks this honeypot from now on (Exploitation tab → Setup shows it), and its "
                f"setup is committed to the repository in {honeypot_setup.DIR}/ (never shown to the exploiter). Tell "
                "the user what runs there, and that Attack starts the attack.")

    return {"show_honeypot": show_honeypot, "try_honeypot": try_honeypot, "save_honeypot": save_honeypot}

