"""The DevOps engineer: makes the project's sandbox ready for the plan and records what it installed as an
idempotent script, .loopsmith/sandbox/setup.sh (re-run whenever the sandbox container is recreated)."""
from ..core import store
from .briefs import commands
from .runtime import run_agent
from .tools import ToolBox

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

# builder mode: any shell command (apt-get, redirects); no file tools, so the script is its only written output
TOOLS = ["list_files", "read_file", "run_command", "write_env_script", "finish"]


def set_up(pid: str, should_stop=lambda: False, meter: dict | None = None) -> tuple[dict, bool]:
    """One DevOps run for the current plan. Returns the agent result and whether it wrote the environment script."""
    p = store.load(pid)
    script = store.lsdir(pid) / SCRIPT
    written: dict = {}

    def write_env_script(content):
        script.parent.mkdir(parents=True, exist_ok=True)
        text = str(content)
        if not text.startswith("#!"):
            text = "#!/bin/bash\nset -e\n" + text
        script.write_text(text if text.endswith("\n") else text + "\n")
        written["chars"] = len(text)
        return f"saved .loopsmith/{SCRIPT} ({len(text)} characters); it is re-run whenever the sandbox is recreated"

    tb = ToolBox(store.workspace(pid), "builder", TOOLS, hooks={"write_env_script": write_env_script})
    plan = p["plan"]
    task = (f"Project: {p['name']}\n{p['description']}\n\nStack: {plan.get('stack')}\n"
            f"Setup command: {plan.get('setup_command') or '(none)'}\n{commands(plan)}\n\n"
            f"Existing environment script: {script.read_text() if script.exists() else '(none yet)'}")
    res = run_agent(pid, "devops", SYSTEM, task, tb, should_stop=should_stop, meter=meter, max_steps=40)
    return res, bool(written)
