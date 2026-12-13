"""The user's demo (plain git, no LLM): a checkout and a sandbox of the user's own, apart from the loop's.

  projects/<pid>/demo/workspace      a clone of main; the sandbox `loopsmith-sbx-<project>-demo` mounts only it

The user runs the app there while the loop builds (the Sandboxes page), so nothing the user does touches a worker's
files, and nothing a worker does moves the demo under the user. prepare() puts the code to run in it: the latest
verified work (DEV_BRANCH of main), or a feature's work in progress as its clone has it right now ("Copy into my
demo"). What the demo runs is a detached commit: the demo never commits or pushes anywhere.

Every Start app is a new instance (start_app): the code is refreshed from its source and the demo's sandbox is thrown
away and made afresh from the project's provisioned image, so nothing a previous run left behind carries over. Stop
app removes the sandbox (stop_app): no demo sandbox is kept while the user does not use it.
"""
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from ..core import config, store
from . import branches, clones, leases, sandbox

MAIN = "main"  # the latest verified work: main's DEV_BRANCH

_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def _lock(pid: str) -> threading.Lock:
    with _guard:
        return _locks.setdefault(pid, threading.Lock())


def path(pid: str) -> Path:
    return store.project_dir(pid) / sandbox.DEMO / "workspace"


def _git(ws: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True)


def _ok(ws: Path, *args: str) -> str:
    r = _git(ws, *args)
    if r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {(r.stdout + r.stderr)[-400:]}")
    return r.stdout.strip()


def _source(pid: str, source: str) -> tuple[Path, str]:
    """Where the code comes from: (repository, ref)."""
    main = store.main_workspace(pid)
    if source == MAIN:
        return main, branches.DEV_BRANCH if branches.exists(main, branches.DEV_BRANCH) else "HEAD"
    if not clones.exists(pid, source):
        raise ValueError(f"{source} has no work in progress to copy (its clone is gone: it ended or never started)")
    return clones.path(pid, source), "HEAD"


def prepare(pid: str, source: str = MAIN) -> dict:
    """Put `source` (MAIN, or a feature id) into the demo checkout, replacing what was there. Returns what the demo
    runs now: {source, commit, subject, at}; also kept in the project as p["demo"]."""
    repo, ref = _source(pid, source)
    ws = path(pid)
    if not (ws / ".git").exists():
        if ws.exists():
            shutil.rmtree(ws)
        ws.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["git", "clone", "-q", "--no-checkout", str(store.main_workspace(pid)), str(ws)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"making the demo checkout failed: {(r.stdout + r.stderr)[-400:]}")
    _ok(ws, "fetch", "-q", str(repo), ref)
    _git(ws, "reset", "-q", "--hard")
    _git(ws, "clean", "-qfd")  # ignored files (installed dependencies) stay
    _ok(ws, "checkout", "-q", "--detach", "FETCH_HEAD")
    now = {"source": source, "commit": _ok(ws, "rev-parse", "--short", "HEAD"),
           "subject": _ok(ws, "log", "-1", "--format=%s"), "at": round(time.time(), 1)}
    store.update(pid, demo=now)
    return now


def ready(pid: str) -> bool:
    return (path(pid) / ".git").exists()


def source(pid: str) -> str:
    """What the demo runs: the source it was last given, or MAIN (also once that feature's clone is gone)."""
    src = (store.load(pid).get("demo") or {}).get("source") or MAIN
    return src if src == MAIN or clones.exists(pid, src) else MAIN


def _drop_sandbox(pid: str) -> None:
    if sandbox.enabled():
        sandbox.reset(pid, sandbox.DEMO, profiles=("dev",))


def start_app(pid: str, command: str, url: str = "", ready: str = "", src: str | None = None) -> dict:
    """Start the app on a new instance: `src` (default: what the demo runs now) freshly in the checkout, a new
    sandbox from the provisioned image (the previous one, and its app, are thrown away). Returns what the demo runs."""
    with _lock(pid):
        now = prepare(pid, src or source(pid))
        _drop_sandbox(pid)
        sandbox.app_start(pid, command, url, ready, box=sandbox.DEMO)
        now = {**now, "url": url}
        store.update(pid, demo=now)
    return now


def web_target(url: str) -> tuple[int, str] | None:
    """(port, path) of an app's web UI inside its sandbox; None when the URL names none there."""
    try:
        u = urlsplit(url)
        port = u.port or 80
    except ValueError:  # not a URL
        return None
    if u.scheme != "http" or u.hostname not in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        return None
    return port, (u.path or "/") + (f"?{u.query}" if u.query else "")


def run_command(pid: str, command: str) -> tuple[int, str]:
    """A command the user typed in the demo's console. Its sandbox must be running (Start app makes it), and the
    user never waits for a free sandbox."""
    name = sandbox.name(pid, sandbox.DEMO)
    with leases.acting_as(pid, "you"), leases.use(name, pid, sandbox.DEMO, "dev", command, capped=False):
        try:
            code, out = sandbox.run_in_running(pid, command, int(config.COMMAND_TIMEOUT), sandbox.DEMO)
        except Exception as e:
            leases.record_exit(name, 125, str(e))
            raise
        leases.record_exit(name, code, sandbox.plain_text(out))
        return code, out


def stop_app(pid: str) -> None:
    """Stop the app: its sandbox goes with it, so nothing is kept running for a demo nobody uses."""
    with _lock(pid):
        _drop_sandbox(pid)
