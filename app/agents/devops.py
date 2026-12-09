"""The DevOps engineer: makes the project's sandbox ready for the plan and records what it installed as three Ansible
playbooks in the project repo (ansible/base.yml, dev.yml, prod.yml). Feature sandboxes are provisioned with
base+dev, the run gate's sandbox with base+prod (apply_command)."""
import re
import shlex
from collections.abc import Callable
from pathlib import Path

from ..core import store
from ..workspace.shell import run_shell
from .briefs import commands
from .runtime import run_agent
from .tools import DEFS, ToolBox, _fn

SCRIPT = "sandbox/setup.sh"  # under .loopsmith/: the old single setup script, still honoured until playbooks exist
PLAYBOOK_DIR = "ansible"
KINDS = ("base", "dev", "prod")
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
- Apply base and dev in your sandbox: `ansible-playbook -i localhost, -c local ansible/base.yml ansible/dev.yml`;
  it must succeed. Then check that each tool answers (`--version`) and run the plan's setup command once.
- Do not write or change any project code.
- Then call finish with a short summary: what you installed, versions, anything that could not be installed."""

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


def playbook_paths(ws: Path) -> dict[str, Path]:
    """The project's playbooks by kind (they may not exist yet)."""
    return {k: ws / PLAYBOOK_DIR / f"{k}.yml" for k in KINDS}


def apply_command(kinds: list[str] | tuple[str, ...]) -> str:
    """The bash command (run from the repo root) that applies the given playbooks in order, e.g. base+dev."""
    bad = [k for k in kinds if k not in KINDS]
    if bad or not kinds:
        raise ValueError(f"unknown playbook kind(s): {', '.join(bad) or '(none)'}; use {', '.join(KINDS)}")
    books = " ".join(shlex.quote(f"{PLAYBOOK_DIR}/{k}.yml") for k in kinds)
    return f"ANSIBLE_NOCOLOR=1 ansible-playbook -i localhost, -c local {books}"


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
