"""The DevOps engineer: makes the project's sandbox ready for the plan and records what it installed as three Ansible
playbooks in the project repo (ansible/base.yml, dev.yml, prod.yml). Feature sandboxes are provisioned with
base+dev, the run gate's sandbox with base+prod (apply_command). Before QA, ProdRepair fixes the playbooks when the app
does not start in a fresh prod sandbox (app/loop/prod_check.py). A package that is missing while code is written, the
worker adds itself with write_playbook (skill `environment`)."""
import re
from collections.abc import Callable
from functools import cached_property
from pathlib import Path

from ..core import config, store
from ..workspace import sandbox
from ..workspace.playbooks import KINDS, PLAYBOOK_DIR, PROFILES, apply_command, playbook_paths
from ..workspace.shell import run_shell
from .base import ToolAgent
from .briefs import commands
from .tools import DEFS, _fn

SCRIPT = "sandbox/setup.sh"  # under .loopsmith/: the old single setup script, still honoured until playbooks exist
__all__ = ["KINDS", "PLAYBOOK_DIR", "EnvironmentSetup", "ProdRepair", "apply_command", "playbook_paths",
           "write_playbook_hook"]
CHECK_TIMEOUT = 120
RUN_TIMEOUT = 900  # a playbook run at its save: installing a runtime takes minutes
RUN_AT_SAVE = PROFILES["dev"]  # base and dev are what the sandbox of the run is made of; prod has check_prod
_NO_PACKAGE = re.compile(r"No package matching '([A-Za-z0-9][A-Za-z0-9+.-]*)' is available")

DEFS.setdefault("write_playbook", _fn(
    "write_playbook",
    "Save one of the project's Ansible playbooks (hosts: localhost, connection: local). base: OS packages, runtimes; "
    "dev: test, build and lint tools, test databases, browser drivers; prod: only what the app needs to run. base "
    "and dev are run when they are saved: one that fails is not saved.",
    {"kind": {"type": "string", "enum": list(KINDS)},
     "content": {"type": "string", "description": "the whole playbook (YAML)"}},
    ["kind", "content"]))


_LOCAL = re.compile(r"^\s*-?\s*hosts:\s*['\"]?localhost['\"]?\s*$", re.M)
_CONN = re.compile(r"^\s*connection:\s*['\"]?local['\"]?\s*$", re.M)


def on() -> bool:
    """Whether agents may change the project's environment (SANDBOX_ENV_AGENT)."""
    mode = config.SANDBOX_ENV_AGENT
    return mode == "always" or (mode == "auto" and sandbox.enabled())


def unescape_lines(text: str) -> str:
    """A playbook a small model sent with its line breaks escaped ("---\\n- hosts: localhost\\n  ..."): more literal
    \\n than real line breaks means the breaks were meant. A real playbook has a break on every line, so a \\n inside
    one of its shell strings stays as it is."""
    escaped = text.count("\\n")
    if escaped >= 3 and escaped > text.count("\n"):
        return text.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "  ")
    return text


_BUILTIN = re.compile(r"^\s*-?\s*(?:ansible\.builtin\.)?(?:command|shell):\s*['\"]?"
                      r"(?:cd|source|\.|export)\s+[^;&|\n]*$", re.M)
_CLONE = re.compile(r"\bgit clone\b|^\s*-?\s*(?:ansible\.builtin\.)?git:\s*$", re.M)
_PLACEHOLDER = re.compile(r"your[-_]?(?:user ?name|org|repo|project)|example\.com/", re.I)
_NPM_MODULE = re.compile(r"^\s*-?\s*(?:community\.general\.)?npm:\s*$", re.M)
# file: with content: (TKT-11's leaf wrote package.json so): the parameters of a file task, then content among them
_FILE_CONTENT = re.compile(r"^(?P<i>[ \t]*)(?:-[ \t]+)?(?:ansible\.builtin\.)?file:[ \t]*\n"
                           r"(?:(?P=i)[ \t]+\S.*\n)*?(?P=i)[ \t]+content:", re.M)
MISTAKES = (
    (_BUILTIN, "a task that only runs cd, source, export or `.`: every task starts a new shell, so it changes nothing "
               "for the next one (and `command:` cannot run them at all). Give the task that needs it `args: chdir: "
               "<dir>`; install into a virtualenv with pip's `virtualenv:`"),
    (_CLONE, "a git clone: the sandbox's /workspace is the project already. Install from it (pip `name: /workspace`, "
             "or `requirements: /workspace/requirements.txt`)"),
    (_PLACEHOLDER, "a placeholder (yourusername, example.com/...): write the real value or leave the task out"),
    (_NPM_MODULE, "the npm module, which is not installed here: use `command: npm install` with `args: chdir: "
                  "/workspace`"),
    (_FILE_CONTENT, "the file module with `content:`: file only makes paths, directories and links. Write a file's "
                    "text with `copy:` (`dest:` and `content:`), or leave project files to the project"),
)


def mistakes(text: str) -> list[str]:
    """What in a playbook passes `--syntax-check` and still cannot work (the recipe manager's base.yml had all of
    these, and every sandbox made from it failed)."""
    return [why for rx, why in MISTAKES if rx.search(text)]


def _back(path: Path, old: str | None) -> None:
    """A refused playbook leaves the one before it, or none."""
    if old is None:
        path.unlink()
    else:
        path.write_text(old)


def write_playbook_hook(ws: Path, written: dict | None = None,
                        shell: Callable[[str, Path, int], tuple[int, str]] = run_shell) -> Callable[..., str]:
    """The write_playbook tool: saves ansible/<kind>.yml after a syntax check; a failing playbook is refused and the
    previous one kept. `written` collects the kinds saved (kind -> characters)."""
    paths = playbook_paths(ws)

    def write_playbook(kind, content):
        kind = str(kind).strip().lower()
        if kind not in paths:
            return f"error: unknown playbook kind {kind!r}; use one of {', '.join(KINDS)}"
        text = unescape_lines(str(content)).strip() + "\n"
        if not _LOCAL.search(text) or not _CONN.search(text):
            return "error: the playbook must target `hosts: localhost` with `connection: local`"
        if found := mistakes(text):
            return "error: not saved; this playbook cannot work:\n" + "\n".join(f"- {why}" for why in found)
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
            _back(path, old)
            return f"error: {rel} failed `ansible-playbook --syntax-check`; not saved:\n{out.strip()[-3000:]}"
        if rc == 0 and kind in RUN_AT_SAVE and (failed := _run(kind, rel, old is not None)):
            _back(path, old)
            return failed
        if written is not None:
            written[kind] = len(text)
        return f"saved {rel} ({len(text)} characters){note}"

    def _run(kind: str, rel: str, had_one: bool) -> str:
        """The refusal when the playbook fails as it runs in the sandbox, '' when it runs through. RecipeManager2's
        dev.yml was saved twice with a package apt does not have (python3-distutils, then firefox): the sandbox
        made from it failed in the background, and the agent found out by running the playbook by hand."""
        rc, out = shell(apply_command([kind]), ws, RUN_TIMEOUT)
        if rc in (0, 127):
            return ""
        kept = "the playbook before it is kept" if had_one else "nothing is saved"
        return (f"error: not saved; {rel} fails when it runs in the sandbox (exit {rc}), {kept}:\n"
                f"{out.strip()[-2000:]}{_names(out)}\nCorrect the task that failed and save the whole playbook again.")

    def _names(out: str) -> str:
        """What a refusal says besides when the run ended on apt not finding a package: the names apt has that are
        close to it. A hint from ansible's own error, never a reason to refuse: whether a playbook is saved is decided
        by its run alone (it may add the source its packages come from)."""
        missing = sorted(set(_NO_PACKAGE.findall(out)))
        if not missing:
            return ""
        rows = []
        for name in missing:
            _, near = shell(f"apt-cache search --names-only -- {name.split('-')[-1]} | cut -d' ' -f1 | head -8", ws,
                            CHECK_TIMEOUT)
            close = ", ".join(near.split()[:8])
            rows.append(f"- the sandbox's package sources have no `{name}`"
                        + (f"; names close to it: {close}" if close else ""))
        return ("\n" + "\n".join(rows) + "\nUse the name the sources have (run_command: `apt-cache policy <name>` "
                "prints nothing for a name they lack), or, when the package comes from another source, add that "
                "source in a task before this one. Leave out what the plan's commands do not need.")

    return write_playbook


DEFS.setdefault("check_prod", _fn(
    "check_prod",
    "Build a fresh prod sandbox from the current playbooks (base + prod) and start the app in it. Returns PASS, or "
    "where it failed with the app log and playbook errors.",
    {}, []))


DEP_FILES = frozenset({"requirements.txt", "requirements-dev.txt", "pyproject.toml", "package.json", "go.mod"})


class DevOps(ToolAgent):
    """Works on the project's playbooks and its dependency files (workspace/deps.py installs those in every sandbox),
    nothing else: it may run any command (apt-get, ansible-playbook), but its file tools write only DEP_FILES."""
    name = "devops"
    access = "builder"

    @cached_property
    def toolbox(self):
        return self.make_toolbox(writable=set(DEP_FILES))

    def __init__(self, pid: str, **kw):
        super().__init__(pid, **kw)
        self.written: dict = {}

    def hooks(self):
        return {"write_playbook": write_playbook_hook(self.workspace(), self.written)}

    def books(self) -> str:
        return "\n".join(f"--- {PLAYBOOK_DIR}/{k}.yml ---\n{path.read_text()}"
                         for k, path in playbook_paths(self.workspace()).items() if path.exists()) or "(none yet)"

    def work(self) -> tuple[dict, list[str]]:
        """The agent result and the playbook kinds it wrote."""
        res = self.run()
        return res, [k for k in KINDS if k in self.written]


class EnvironmentSetup(DevOps):
    """Makes the sandbox ready for the current plan."""
    skills = ("environment-setup",)
    tools = ("list_files", "read_file", "edit_file", "write_file", "run_command", "write_playbook", "finish")
    max_steps = 40

    def __init__(self, pid: str, problem: str = "", **kw):
        super().__init__(pid, **kw)
        self.problem = problem  # what is broken (a lane halted on it, app/loop/lanehalt.py); "" for a plain setup

    def skill_values(self) -> dict[str, str]:
        return {"apply_dev": apply_command(("base", "dev")), "apply_prod": apply_command(("base", "prod"))}

    def task(self) -> str:
        p, plan = self.project, self.project["plan"]
        broken = (f"\n\nWHAT IS BROKEN: workers' tickets fail on the environment, and their lane waits for you. "
                  f"The supervisor's diagnosis:\n{self.problem}\nFix the playbooks so this works, apply them and "
                  f"check it with run_command before you finish." if self.problem else "")
        old = store.lsdir(self.pid) / SCRIPT
        legacy = (f"\n\nOld setup script (.loopsmith/{SCRIPT}; move what it installs into the playbooks):\n"
                  f"{old.read_text()}" if old.exists() else "")
        return (f"Project: {p['name']}\n{p['description']}\n\nStack: {plan.get('stack')}\n"
                f"Setup command: {plan.get('setup_command') or '(none)'}\n{commands(plan)}\n\n"
                f"Existing playbooks:\n{self.books()}{legacy}{broken}")


class ProdRepair(DevOps):
    """Makes the app start in a fresh prod sandbox (app/loop/prod_check.py decides when). failure: how it failed;
    check_prod: the loop's check, as a tool."""
    skills = ("environment-prod",)
    tools = ("list_files", "read_file", "search", "edit_file", "write_file", "run_command", "write_playbook",
             "check_prod", "finish")
    max_steps = 30

    def __init__(self, pid: str, failure: str, check_prod: Callable[[], str], **kw):
        super().__init__(pid, **kw)
        self.failure, self.check_prod = failure, check_prod

    def hooks(self):
        return {**super().hooks(), "check_prod": self.check_prod}

    def task(self) -> str:
        p, plan = self.project, self.project["plan"]
        return (f"Project: {p['name']}\n\nStack: {plan.get('stack')}\nSetup command (dev only, not run in prod): "
                f"{plan.get('setup_command') or '(none)'}\n{commands(plan)}\n\n"
                f"THE FRESH PROD SANDBOX:\n{self.failure}\n\nPlaybooks:\n{self.books()}")

    def run(self) -> dict:
        with sandbox.fresh_prod(self.workspace(), self.name):
            return super().run()
