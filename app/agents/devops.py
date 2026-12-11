"""The DevOps engineer: makes the project's sandbox ready for the plan and records what it installed as three Ansible
playbooks in the project repo (ansible/base.yml, dev.yml, prod.yml). Feature sandboxes are provisioned with
base+dev, the run gate's sandbox with base+prod (apply_command). Before QA, fix_prod repairs the playbooks when the app
does not start in a fresh prod sandbox (app/loop/prod_check.py); fix_dev adds a package the unit tests import but the
dev sandbox lacks (app/loop/finish_gate.py)."""
import re
from collections.abc import Callable
from pathlib import Path

from ..core import store
from ..workspace import sandbox
from ..workspace.playbooks import KINDS, PLAYBOOK_DIR, apply_command, playbook_paths
from ..workspace.shell import run_shell
from .briefs import commands
from .runtime import run_agent
from .tools import DEFS, ToolBox, _fn

SCRIPT = "sandbox/setup.sh"  # under .loopsmith/: the old single setup script, still honoured until playbooks exist
__all__ = ["KINDS", "PLAYBOOK_DIR", "apply_command", "fix_dev", "fix_prod", "playbook_paths", "set_up",
           "write_playbook_hook"]
CHECK_TIMEOUT = 120

SYSTEM = """You are the DevOps engineer of the team. The project's commands, tests and app run in its own Linux
sandbox container (Debian; python3.12, pip, node, npm, git, build-essential, chromium, curl, ansible-core; you are
root). Make the sandbox ready for the plan BEFORE anyone builds, and record the setup as Ansible playbooks.

Write three playbooks with write_playbook (each targets `hosts: localhost` with `connection: local`,
`gather_facts: false` unless you need facts, and is idempotent: safe to apply again on a fresh container of the same
base image; apt tasks use update_cache):
- base: OS packages and language runtimes / SDKs every sandbox of this project needs.
- dev: what building and testing needs on top of base: test/build/lint tools, test databases, browser drivers.
- prod: only what the app itself needs to run on top of base (the run gate's sandbox), nothing for tests.

- Look first: which tools exist already (`which`, `--version`). Put only what is missing into the playbooks.
- Apply base and dev in your sandbox exactly as the pipeline does: `{apply_dev}`; it must succeed. Then check that
  each tool answers (`--version`) and run the plan's setup command once. Check prod.yml the same way
  (`{apply_prod}`): the app runs in a fresh sandbox with only base + prod, so everything it imports at runtime
  (e.g. its web server) belongs in prod.yml.
- Do not write or change any project code.
- Then call finish with a short summary: what you installed, versions, anything that could not be installed.""".format(
    apply_dev=apply_command(("base", "dev")), apply_prod=apply_command(("base", "prod")))

# builder mode: any shell command (apt-get, ansible-playbook); no file tools, so the playbooks are its only output
TOOLS = ["list_files", "read_file", "run_command", "write_playbook", "finish"]

DEFS.setdefault("write_playbook", _fn(
    "write_playbook",
    "Save one of the project's Ansible playbooks (ansible/<kind>.yml): base (OS packages, runtimes), dev (test, "
    "build and lint tools, test databases, browser drivers) or prod (only what the app needs to run). Targets "
    "localhost with connection: local. Refused when `ansible-playbook --syntax-check` fails.",
    {"kind": {"type": "string", "enum": list(KINDS), "description": "base, dev or prod"},
     "content": {"type": "string", "description": "the whole playbook (YAML)"}},
    ["kind", "content"]))


_LOCAL = re.compile(r"^\s*-?\s*hosts:\s*['\"]?localhost['\"]?\s*$", re.M)
_CONN = re.compile(r"^\s*connection:\s*['\"]?local['\"]?\s*$", re.M)


def write_playbook_hook(ws: Path, written: dict | None = None,
                        shell: Callable[[str, Path, int], tuple[int, str]] = run_shell) -> Callable[..., str]:
    """The write_playbook tool: saves ansible/<kind>.yml after a syntax check; a failing playbook is refused and the
    previous one kept. `written` collects the kinds saved (kind -> characters)."""
    paths = playbook_paths(ws)

    def write_playbook(kind, content):
        kind = str(kind).strip().lower()
        if kind not in paths:
            return f"error: unknown playbook kind {kind!r}; use one of {', '.join(KINDS)}"
        text = str(content).strip() + "\n"
        if not _LOCAL.search(text) or not _CONN.search(text):
            return "error: the playbook must target `hosts: localhost` with `connection: local`"
        path = paths[kind]
        old = path.read_text() if path.exists() else None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        rel = f"{PLAYBOOK_DIR}/{kind}.yml"
        rc, out = shell(f"ansible-playbook --syntax-check -i localhost, -c local {rel}", ws, CHECK_TIMEOUT)
        note = ""
        if rc == 127:  # no ansible here (sandbox off, local run): keep it, say it is unchecked
            note = "; not syntax-checked (ansible-playbook is not installed here)"
        elif rc != 0:
            if old is None:
                path.unlink()
            else:
                path.write_text(old)
            return f"error: {rel} failed `ansible-playbook --syntax-check`; not saved:\n{out.strip()[-3000:]}"
        if written is not None:
            written[kind] = len(text)
        return f"saved {rel} ({len(text)} characters){note}"

    return write_playbook


def set_up(pid: str, should_stop=lambda: False, meter: dict | None = None) -> tuple[dict, list[str]]:
    """One DevOps run for the current plan. Returns the agent result and the playbook kinds it wrote."""
    p = store.load(pid)
    ws = store.workspace(pid)
    written: dict = {}
    tb = ToolBox(ws, "builder", TOOLS, hooks={"write_playbook": write_playbook_hook(ws, written)})
    plan = p["plan"]
    existing = "\n".join(f"--- {PLAYBOOK_DIR}/{k}.yml ---\n{path.read_text()}"
                         for k, path in playbook_paths(ws).items() if path.exists()) or "(none yet)"
    old = store.lsdir(pid) / SCRIPT
    legacy = (f"\n\nOld setup script (.loopsmith/{SCRIPT}; move what it installs into the playbooks):\n"
              f"{old.read_text()}" if old.exists() else "")
    task = (f"Project: {p['name']}\n{p['description']}\n\nStack: {plan.get('stack')}\n"
            f"Setup command: {plan.get('setup_command') or '(none)'}\n{commands(plan)}\n\n"
            f"Existing playbooks:\n{existing}{legacy}")
    res = run_agent(pid, "devops", SYSTEM, task, tb, should_stop=should_stop, meter=meter, max_steps=40)
    return res, [k for k in KINDS if k in written]


SYSTEM_PROD = """You are the DevOps engineer of the team. The app does not start in a FRESH prod sandbox, but it does
start in the dev sandbox: the prod environment lacks something the app needs at runtime. Fix the playbooks.

- A prod sandbox is the base image (Debian; python3.12, pip, node, npm, curl, ansible-core) plus ansible/base.yml and
  ansible/prod.yml, nothing else: no dev.yml, no setup command, nothing installed by hand.
- Read the failure (app log, playbook errors), the app's start command, its entry point and its dependency files
  (requirements.txt, pyproject.toml, package.json) to find what is missing.
- Fix it with write_playbook (prod, or base for what every sandbox needs). pip tasks install into the sandbox's
  python3. List the packages in the playbook itself: the provisioned image is cached by the playbooks' content, so a
  task that reads requirements.txt would not see later changes to it.
- Call check_prod after every change: it builds a fresh prod sandbox from the playbooks and starts the app. Repeat
  until it passes. Your commands run in the prod sandbox, but what you install by hand is gone at the next check:
  only the playbooks count.
- If the app fails because of its own code (a syntax error, a missing project module), not the environment, leave
  the playbooks alone and say so in finish.
- Do not write or change any project code.
- Finish with a short summary: the cause and what you changed."""

PROD_TOOLS = ["list_files", "read_file", "search", "run_command", "write_playbook", "check_prod", "finish"]

DEFS.setdefault("check_prod", _fn(
    "check_prod",
    "Build a fresh prod sandbox from the playbooks as they are now (base + prod) and start the app in it (start -> "
    "ready -> stop). Returns PASS, or where it failed with the app log and any playbook errors.",
    {}, []))


SYSTEM_DEV = """You are the DevOps engineer of the team. The project's unit tests fail in its dev sandbox:
a module they import is not installed, so the dev environment lacks a package.

- A dev sandbox is the base image (Debian; python3.12, pip, node, npm, git, build-essential, chromium, curl,
  ansible-core) plus ansible/base.yml and ansible/dev.yml. Packages installed by hand are lost with the sandbox.
- Find the package that provides the missing module: the dependency files (requirements.txt, pyproject.toml,
  package.json), ansible/prod.yml (the app may need it at runtime too) and the code that imports it.
- Add it with write_playbook: dev.yml for what only tests need, base.yml for what the app needs everywhere (then
  prod.yml need not list it too). pip tasks install into the sandbox's python3. Keep the existing tasks.
- Do not write or change any project code, and do not install anything by hand.
- Finish with a short summary: the missing module, the package and the playbook you changed."""

DEV_TOOLS = ["list_files", "read_file", "search", "run_command", "write_playbook", "finish"]


def fix_dev(pid: str, failure: str, should_stop=lambda: False, meter: dict | None = None) -> tuple[dict, list[str]]:
    """One DevOps run that adds a package the unit tests import but the dev sandbox lacks (app/loop/finish_gate.py
    decides when). The changed playbooks rebuild the dev sandbox at its next command. Returns the agent result and
    the playbook kinds it wrote."""
    p = store.load(pid)
    ws = store.workspace(pid)
    written: dict = {}
    tb = ToolBox(ws, "builder", DEV_TOOLS, hooks={"write_playbook": write_playbook_hook(ws, written)})
    plan = p["plan"]
    books = "\n".join(f"--- {PLAYBOOK_DIR}/{k}.yml ---\n{path.read_text()}"
                      for k, path in playbook_paths(ws).items() if path.exists()) or "(none yet)"
    task = (f"Project: {p['name']}\n\nStack: {plan.get('stack')}\n{commands(plan)}\n\n"
            f"THE UNIT TESTS IN THE DEV SANDBOX:\n{failure}\n\nPlaybooks:\n{books}")
    res = run_agent(pid, "devops", SYSTEM_DEV, task, tb, should_stop=should_stop, meter=meter, max_steps=25)
    return res, [k for k in KINDS if k in written]


def fix_prod(pid: str, failure: str, check_prod: Callable[[], str], should_stop=lambda: False,
             meter: dict | None = None) -> tuple[dict, list[str]]:
    """One DevOps run that makes the app start in a fresh prod sandbox (app/loop/prod_check.py decides when).
    `check_prod` is the loop's check, as a tool. Returns the agent result and the playbook kinds it wrote."""
    p = store.load(pid)
    ws = store.workspace(pid)
    written: dict = {}
    tb = ToolBox(ws, "builder", PROD_TOOLS,
                 hooks={"write_playbook": write_playbook_hook(ws, written), "check_prod": check_prod})
    plan = p["plan"]
    books = "\n".join(f"--- {PLAYBOOK_DIR}/{k}.yml ---\n{path.read_text()}"
                      for k, path in playbook_paths(ws).items() if path.exists()) or "(none yet)"
    task = (f"Project: {p['name']}\n\nStack: {plan.get('stack')}\n"
            f"Setup command (dev only, not run in prod): {plan.get('setup_command') or '(none)'}\n{commands(plan)}\n\n"
            f"THE FRESH PROD SANDBOX:\n{failure}\n\nPlaybooks:\n{books}")
    with sandbox.fresh_prod(ws, "devops"):
        res = run_agent(pid, "devops", SYSTEM_PROD, task, tb, should_stop=should_stop, meter=meter, max_steps=30)
    return res, [k for k in KINDS if k in written]
