"""The sandbox environment step: runs the DevOps agent (app/agents/devops.py) once the plan exists, and again when
the plan's stack or commands change, and records the result on the project.

The base image (sandbox/Dockerfile) has Python, Node, build tools, a browser and the analysis tools. Everything else a
project needs is installed by the agent and recorded as .loopsmith/sandbox/setup.sh, which is re-run whenever the
project's sandbox container is created again (sandbox.ensure).

SANDBOX_ENV_AGENT: auto (only when sandboxes are on, so nothing is installed into Loopsmith's own container),
always, off.
"""
import hashlib
import json
import time

from ..agents import devops
from ..core import config, store
from . import runner

SCRIPT = devops.SCRIPT


def mode_on() -> bool:
    from ..workspace import sandbox
    mode = config.SANDBOX_ENV_AGENT
    return mode == "always" or (mode == "auto" and sandbox.enabled())


def fingerprint(plan: dict | None) -> str:
    """What the environment depends on: a different stack or different commands need another look."""
    plan = plan or {}
    data = [plan.get("stack"), plan.get("setup_command"), (plan.get("test") or {}).get("command"),
            plan.get("run")]
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:16]


def needed(p: dict) -> bool:
    env = p.get("environment") or {}
    return bool(p.get("plan")) and mode_on() and not (env.get("status") == "ready"
                                                      and env.get("fingerprint") == fingerprint(p["plan"]))


def configure(pid: str, stop_ev, meter: dict | None = None, force: bool = False) -> dict:
    """Run the DevOps agent (when needed, or forced). Returns the environment record."""
    p = store.load(pid)
    if not force and not needed(p):
        return p.get("environment") or {}
    runner.phase(pid, "planning", "DevOps: setting up the sandbox for the plan")  # status, not a stale "stopped"
    runner.step(pid, "environment", "DevOps: setting up the sandbox for the plan")
    res, written = devops.set_up(pid, should_stop=stop_ev.is_set, meter=meter)
    runner.check(stop_ev)
    ok = bool(res.get("ok")) and written
    summary = str(res.get("result") or "")[:2000]
    if not written:
        summary = "the DevOps agent wrote no environment script. " + summary
    env = {"status": "ready" if ok else "failed", "fingerprint": fingerprint(p["plan"]), "at": round(time.time(), 1),
           "summary": summary, "script": f".loopsmith/{SCRIPT}" if written else ""}
    store.update(pid, environment=env)
    store.git_commit(pid, "environment: sandbox setup script")
    store.emit(pid, "environment", f"Sandbox environment {env['status']}: {summary[:300]}", role="devops")
    return env
