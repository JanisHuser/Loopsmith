"""The arena: where the exploiter attacks the project's app (no LLM).

  projects/<pid>/attack/<box>/workspace    a throwaway copy of the code as committed (main's, or a feature's clone),
                                           without the honeypot's setup (.loopsmith/honeypot/) and without its history

opened() makes it: the copy, a fresh sandbox that mounts only it (the prod profile when the project has one), the
setup command. Then the sandbox's network is CUT (sandbox.cut_off): an attack can reach the app and nothing
else: no host, no local network, no internet. Last, the installed state is saved, and every attack starts from it, so
none profits from what another one left behind. When the block ends, sandbox and copy are thrown away.

It needs sandboxes: without one an attack would run on the user's own machine, so there is no fallback.

Arena.fire(script) is the only judge of an exploit: the app is started, the script runs against it, the app is stopped.
Exit 0 = it worked. And the same script must FAIL without the app, so `exit 0` or a grep over the source proves nothing.
"""
import shlex
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ..core import guidance, store
from ..project import attack_plan, honeypot_setup
from . import honeypot, leases, phases, sandbox
from .shell import run_shell

SCRIPT_TIMEOUT = 90
CONTROL_TIMEOUT = 30
COPY_TIMEOUT = 300
PRISTINE = "/arena"  # inside the sandbox: the workspace as it was right after setup
SAVE = f"rm -rf {PRISTINE} && mkdir -p {PRISTINE} && cp -a /workspace/. {PRISTINE}/"
EMPTY = "find /workspace -mindepth 1 -delete"
RESTORE = f"{EMPTY}; cp -a {PRISTINE}/. /workspace/"
TIMED_OUT = "(exit 124)"  # how phases.run_app reports a smoke command that was killed


class Unavailable(Exception):
    """The app cannot be attacked here (no sandboxes, or it does not start): nothing is known about its exploits."""


@dataclass
class Shot:
    """What one exploit script did. worked: it proved the defect; hung: it was killed while the app did not answer."""
    worked: bool
    output: str
    hung: bool = False
    canary: bool = False  # the output holds the system honeytoken: the app revealed the planted secret
    why: str = ""  # why it does not count, when it did not work


@dataclass
class Arena:
    ws: Path
    run: dict
    ready_timeout: int
    secret: str = ""  # the system honeytoken planted in the app's environment (app/workspace/honeypot.py)

    def _app(self, script: str) -> dict:
        self._shell(RESTORE, COPY_TIMEOUT)
        return phases.run_app(self.ws, {**self.run, "smoke": script}, self.ready_timeout, SCRIPT_TIMEOUT)

    def _shell(self, command: str, timeout: int) -> None:
        code, out = run_shell(command, self.ws, timeout)
        if code != 0:
            raise Unavailable(f"`{command[:80]}` failed in the arena: {out[-300:]}")

    def fire(self, script: str) -> Shot:
        """The exploit against the freshly started app, then without it."""
        res = self._app(script)
        output = f"{res['output'][-3000:]}\n[app log]\n{res['log'][-1500:]}".strip()
        if res["stage"] not in ("ok", "smoke"):
            raise Unavailable(f"the app does not run in the arena: {res['detail']}\n{res['log'][-600:]}")
        if not res["passed"]:
            return Shot(False, output, hung=TIMED_OUT in res["detail"], why=f"the script failed: {res['detail']}")
        if self._works_without_the_app(script):
            return Shot(False, output, why="the script also exits 0 without the app, so it proves nothing about it")
        return Shot(True, output, canary=honeypot.found(self.secret, output))

    def probe(self, command: str) -> str:
        """What `command` prints while the app runs: how the honeypot's setup agent looks at what it set up. It
        judges nothing."""
        res = self._app(command)
        return (f"{res['detail']}\n{res['output'][-2500:]}\n[app log]\n{res['log'][-1200:]}").strip()

    def _works_without_the_app(self, script: str) -> bool:
        """A server is simply not running; a command line tool is gone from the folder the script runs in."""
        self._shell(RESTORE, COPY_TIMEOUT)
        where = "" if self.run.get("start") else 'cd "$(mktemp -d)" && '
        code, _ = run_shell(f"{where}timeout {CONTROL_TIMEOUT} bash -c {shlex.quote(script)}", self.ws,
                            CONTROL_TIMEOUT + 15)
        return code == 0


def _copy(pid: str, box: str) -> Path:
    """The committed code in a folder of its own. No hard links: a command in the sandbox could write through them
    into the original repository."""
    ws = sandbox.workspace_dir(pid, box)
    shutil.rmtree(ws, ignore_errors=True)
    if ws.exists():
        raise Unavailable(f"the last arena could not be removed: {ws}")
    ws.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["git", "clone", "-q", "--no-hardlinks", str(store.workspace(pid)), str(ws)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise Unavailable(f"copying the code failed: {(r.stdout + r.stderr)[-400:]}")
    _hide_honeypot(ws)
    return ws


def _hide_honeypot(ws: Path) -> None:
    """The exploiter attacks the honeypot; how it is set up (app/project/honeypot_setup.py) is not for it to read. The
    folder goes, and so does the history that holds it: the copy gets one commit of what is left."""
    honeypot_setup.strip(ws)
    shutil.rmtree(ws / ".git")
    git = ["git", "-c", "user.name=loopsmith", "-c", "user.email=loopsmith@localhost", "-c", "commit.gpgsign=false"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "--allow-empty", "-m", "the code to attack"]):
        r = subprocess.run([*git, *args], cwd=ws, capture_output=True, text=True)
        if r.returncode != 0:
            raise Unavailable(f"copying the code failed: {(r.stdout + r.stderr)[-400:]}")


def _prepare(p: dict, ws: Path, box: str, prof: str, target: dict) -> Arena:
    """Set the app up while there is a network, cut it, and see that the app still runs."""
    how = attack_plan.commands(p, target)
    code, out = run_shell(how["setup"] or "true", ws, phases.SETUP_TIMEOUT)
    if code != 0:
        raise Unavailable(f"the setup command failed (exit {code}): {out[-400:]}")
    sandbox.cut_off(p["id"], box, prof)
    code, out = run_shell(SAVE, ws, COPY_TIMEOUT)
    if code != 0:
        raise Unavailable(f"saving the installed app failed: {out[-300:]}")
    secret = honeypot.current()
    run = {"start": honeypot.plant(secret, how["start"]), "ready": how["ready"]}
    arena = Arena(ws, run, int(guidance.effective(p)["RUN_READY_TIMEOUT"]), secret=secret)
    if run["start"]:
        res = arena._app("true")
        if not res["passed"]:
            raise Unavailable(f"the app does not run without a network: {res['detail']}\n{res['log'][-600:]}")
    return arena


@contextmanager
def opened(pid: str, target: dict | None = None) -> Iterator[Arena]:
    """The code of the current workspace (main, or the lane's feature), as committed, ready to be attacked. target:
    what is started of it (app/project/attack_plan.py), {} = the project's app, None = what the user chose."""
    if not sandbox.enabled():
        raise Unavailable("sandboxes are off: the app is only attacked in an isolated one")
    box = sandbox.arena_box(store.lane(pid))
    ws = _copy(pid, box)
    prof = sandbox.effective_profile(pid, box, "prod")
    name = sandbox.name(pid, box, prof)
    with leases.hold(name, pid, box, prof, "exploiter"):
        try:
            sandbox.allow_network(pid, box)
            sandbox.reset(pid, box)
            with sandbox.profile("prod"):
                try:
                    p = store.load(pid)
                    arena = _prepare(p, ws, box, prof, attack_plan.of(p)["target"] if target is None else target)
                except sandbox.SandboxError as e:
                    raise Unavailable(str(e)) from e
                yield arena
        finally:
            _close(pid, box, ws)


def _close(pid: str, box: str, ws: Path) -> None:
    with sandbox.profile("prod"):
        run_shell(EMPTY, ws, COPY_TIMEOUT)  # what the sandbox's root made may not be ours to delete
    try:
        sandbox.reset(pid, box)
    except Exception as e:  # it stays cut off; idle.py removes it
        store.emit(pid, "warn", f"could not remove the arena {box}: {e}")
    else:
        sandbox.allow_network(pid, box)
    shutil.rmtree(ws.parent, ignore_errors=True)
