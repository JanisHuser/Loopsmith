"""The sandbox environment step: runs the DevOps agent (app/agents/devops.py) once the plan exists, and again when
the plan's stack or commands change, and records the result on the project.

The base image (sandbox/Dockerfile) has Python, Node, build tools, a browser and the analysis tools. Everything else a
project needs is installed by the agent and recorded as three Ansible playbooks in the repo (ansible/base.yml, dev.yml,
prod.yml; see devops.apply_command). A project that only has the old .loopsmith/sandbox/setup.sh keeps counting it
until the agent runs again.

SANDBOX_ENV_AGENT: auto (only when sandboxes are on, so nothing is installed into Loopsmith's own container),
always, off.
"""
import hashlib
import json
import time
from pathlib import Path

from ..agents import devops
from ..core import config, store
from . import runner

SCRIPT = devops.SCRIPT  # the old single setup script (fallback while a project has no playbooks)


def mode_on() -> bool:
    from ..workspace import sandbox
    mode = config.SANDBOX_ENV_AGENT
    return mode == "always" or (mode == "auto" and sandbox.enabled())


def playbooks(ws: Path) -> list[str]:
    """The playbooks the project has (workspace-relative paths, base/dev/prod order)."""
    return [f"{devops.PLAYBOOK_DIR}/{k}.yml" for k, path in devops.playbook_paths(ws).items() if path.exists()]


def _setup_files(ws: Path | None) -> list[list[str]]:
    """[name, content] of the files the environment is recorded in: the playbooks, else the old setup script."""
    if ws is None:
        return []
    files = [[rel, (ws / rel).read_text(errors="replace")] for rel in playbooks(ws)]
    old = ws / store.LS / SCRIPT
    if not files and old.exists():
        files = [[f"{store.LS}/{SCRIPT}", old.read_text(errors="replace")]]
    return files


def fingerprint(plan: dict | None, ws: Path | None = None) -> str:
    """What the environment depends on: a different stack, different commands or changed playbooks (in workspace
    `ws`) need another look."""
    plan = plan or {}
    data = [plan.get("stack"), plan.get("setup_command"), (plan.get("test") or {}).get("command"),
            plan.get("run"), *_setup_files(ws)]
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def needed(p: dict) -> bool:
    env = p.get("environment") or {}
    if not (p.get("plan") and mode_on()):
        return False
    return not (env.get("status") == "ready"
                and env.get("fingerprint") == fingerprint(p["plan"], store.workspace(p["id"])))


def configure(pid: str, stop_ev, meter: dict | None = None, force: bool = False) -> dict:
    """Run the DevOps agent (when needed, or forced). Returns the environment record."""
    p = store.load(pid)
    if not force and not needed(p):
        return p.get("environment") or {}
    runner.phase(pid, "planning", "DevOps: setting up the sandbox for the plan")  # status, not a stale "stopped"
    runner.step(pid, "environment", "DevOps: setting up the sandbox for the plan")
    res, written = devops.set_up(pid, should_stop=stop_ev.is_set, meter=meter)
    runner.check(stop_ev)
    ws = store.workspace(pid)
    books = playbooks(ws)
    missing = [k for k in devops.KINDS if f"{devops.PLAYBOOK_DIR}/{k}.yml" not in books]
    ok = bool(res.get("ok")) and bool(written) and not missing
    summary = str(res.get("result") or "")[:2000]
    if not written:
        summary = "the DevOps agent wrote no playbooks. " + summary
    elif missing:
        summary = f"missing playbook(s): {', '.join(f'{devops.PLAYBOOK_DIR}/{k}.yml' for k in missing)}. " + summary
    env = {"status": "ready" if ok else "failed", "fingerprint": fingerprint(p["plan"], ws),
           "at": round(time.time(), 1), "summary": summary, "playbooks": books, "written": written,
           "script": ", ".join(books)}
    store.update(pid, environment=env)
    store.git_commit(pid, "environment: sandbox playbooks")
    store.emit(pid, "environment", f"Sandbox environment {env['status']}: {summary[:300]}", role="devops")
    return env
