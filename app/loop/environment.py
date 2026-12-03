"""The DevOps agent: configures the project's sandbox for the plan, once the sandbox is available.

The base image (sandbox/Dockerfile) has Python, Node, build tools, a browser and the analysis tools. Everything else a
project needs (system packages, runtimes, SDKs, global tools, browser drivers) is installed by this agent, which also
records it as an idempotent script, .loopsmith/sandbox/setup.sh. The script is re-run whenever the project's sandbox
container is created again (sandbox.ensure), and the agent runs again when the plan's stack or commands change.

SANDBOX_ENV_AGENT: auto (only when sandboxes are on, so nothing is installed into Loopsmith's own container),
always, off.
"""
import hashlib
import json
import time

from ..core import config, store
from ..agents.runtime import run_agent
from ..agents.tools import ToolBox

SCRIPT = "sandbox/setup.sh"  # under .loopsmith/

SYSTEM = """You are the DevOps engineer of the team. The project's commands, tests and app run in its own Linux
sandbox container (Debian; python3.12, pip, node, npm, git, build-essential, chromium, curl; you are root). Make the
sandbox ready for the plan BEFORE anyone builds: install what the stack needs that is not there yet (system packages
with apt-get, language runtimes and SDKs, global CLI tools, browser drivers, databases the tests need), and check that
each tool answers (`--version`).

- Look first: which tools exist already (`which`, `--version`). Install only what is missing.
- Run the plan's setup command once; it must succeed. Do not write or change any project code.
- Record EVERYTHING you installed with write_env_script: one idempotent bash script (set -e; safe to run again on a
  fresh container of the same base image; apt-get update before apt-get install; no interactive prompts). It is
  re-run whenever the sandbox is recreated.
- Then call finish with a short summary: what you installed, versions, anything that could not be installed."""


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
    from .pipeline import _commands, _phase, _Stopped, _step
    _phase(pid, "planning", "DevOps: setting up the sandbox for the plan")  # status, not a stale "stopped"
    _step(pid, "environment", "DevOps: setting up the sandbox for the plan")
    written: dict = {}

    def write_env_script(content):
        path = store.lsdir(pid) / SCRIPT
        path.parent.mkdir(parents=True, exist_ok=True)
        text = str(content)
        if not text.startswith("#!"):
            text = "#!/bin/bash\nset -e\n" + text
        path.write_text(text if text.endswith("\n") else text + "\n")
        written["chars"] = len(text)
        return f"saved .loopsmith/{SCRIPT} ({len(text)} characters); it is re-run whenever the sandbox is recreated"

    # builder mode: any shell command (apt-get, redirects); no file tools, so the script is its only written output
    tb = ToolBox(store.workspace(pid), "builder", ["list_files", "read_file", "run_command", "write_env_script",
                                                   "finish"], hooks={"write_env_script": write_env_script})
    plan = p["plan"]
    task = (f"Project: {p['name']}\n{p['description']}\n\nStack: {plan.get('stack')}\n"
            f"Setup command: {plan.get('setup_command') or '(none)'}\n{_commands(plan)}\n\n"
            f"Existing environment script: "
            f"{(store.lsdir(pid) / SCRIPT).read_text() if (store.lsdir(pid) / SCRIPT).exists() else '(none yet)'}")
    res = run_agent(pid, "devops", SYSTEM, task, tb, should_stop=stop_ev.is_set, meter=meter, max_steps=40)
    if stop_ev.is_set():
        raise _Stopped()
    ok = bool(res.get("ok")) and bool(written)
    summary = str(res.get("result") or "")[:2000]
    if not written:
        summary = "the DevOps agent wrote no environment script. " + summary
    env = {"status": "ready" if ok else "failed", "fingerprint": fingerprint(plan), "at": round(time.time(), 1),
           "summary": summary, "script": f".loopsmith/{SCRIPT}" if written else ""}
    store.update(pid, environment=env)
    store.git_commit(pid, "environment: sandbox setup script")
    store.emit(pid, "environment", f"Sandbox environment {env['status']}: {summary[:300]}", role="devops")
    return env
