"""The user's demo (plain git, no LLM): a checkout and a sandbox of the user's own, apart from the loop's.

  projects/<pid>/demo/workspace      a clone of main; the sandbox `loopsmith-sbx-<project>-demo` mounts only it

The user runs the app there while the loop builds (the Sandboxes page), so nothing the user does touches a worker's
files, and nothing a worker does moves the demo under the user. prepare() puts the code to run in it: the latest
verified work (DEV_BRANCH of main), or a feature's work in progress as its clone has it right now ("Copy into my
demo"). What the demo runs is a detached commit: the demo never commits or pushes anywhere.
"""
import shutil
import subprocess
import time
from pathlib import Path

from ..core import store
from . import branches, clones, sandbox

MAIN = "main"  # the latest verified work: main's DEV_BRANCH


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
