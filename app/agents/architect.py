"""The Architect: the implementation plan and its contract (layout, interfaces, commands, tasks, features).

Architect.write_plan() asks once and returns the validated plan; app/loop/planning.py checks it against the structure
rules, asks again with the findings, and saves it. PlanRepair corrects its commands when they turn out wrong.
"""
from ..core import guidance, store
from ..project import mockups, notes, plan_commands, system_files
from .base import OneShot
from .briefs import all_reqs, all_stories, existing_code, existing_note, file_tree, user_notes


def validate_plan(d) -> None:
    assert isinstance(d, dict), "must be an object"
    assert d.get("contract") and d.get("tasks"), "need 'contract' and 'tasks'"
    for i, t in enumerate(d["tasks"], 1):
        assert t.get("title"), f"task {i} needs a title"
        t["id"] = f"T{i}"
        t.setdefault("details", "")
        t.setdefault("requirements", [])
        t["done"] = False
    d.setdefault("stack", "")
    d["setup_command"] = plan_commands.cleaned(str(d.get("setup_command") or ""))  # no stdlib module as a package
    d["test"] = {"command": str((d.get("test") or {}).get("command") or "")}
    run = d.get("run") or {}
    d["run"] = {k: str(run.get(k) or "") for k in ("start", "ready", "smoke")}
    st = d.get("structure") or {}
    d["structure"] = {"preset": str(st.get("preset") or ""),
                      "layout": [str(x) for x in (st.get("layout") or []) if isinstance(x, (str, int))]}


EXTEND = (
    "The contract describes the existing system as it is plus what the requirements add. Read the code (setup, tests, "
    "entry points) and the codebase analysis before you plan; reuse its stack, test and run commands. "
    "structure.preset is \"custom\" (no preset layout: the existing one stays) and structure.layout is the existing "
    "layout plus the new files, inside the existing directories. No feature restructures the code and no task "
    "recreates something that exists.")


class Architect(OneShot):
    name = "planning"
    skills = ("architecture",)

    def brief(self) -> str:
        """What the architect plans from: requirements, stories, notes, mockups, guidance, existing files, and the
        user's feedback on a rejected architecture."""
        p, pid = self.project, self.pid
        user = (f"Project: {p['name']}\n\n{p['description']}\n\nUser stories:\n{all_stories(p) or '(none)'}"
                f"\n\nRequirements:\n{all_reqs(p)}{user_notes(p)}"
                f"{notes.context(pid)}{mockups.context(pid)}{guidance.prompt(p, 'planner')}")
        if systems := system_files.agreed(store.main_workspace(pid)):
            user += ("\n\nTHE SYSTEMS, AGREED BY THE USER. Keep to them: their stack, their layers as the packages of "
                     "the layout, and who talks to whom. Plan nothing they do not hold:\n"
                     + "\n\n".join(f"--- {system_files.ROOT}/{x['name']}.md\n{x['text']}" for x in systems))
        user += f"\n\nExisting files in the repository (build on them if present):\n{file_tree(pid, 3)}"
        if existing_code(p):
            user += f"{existing_note(p)}\n{EXTEND}"
        if p.get("plan_feedback"):
            user += ("\n\nTHE USER REJECTED THE PREVIOUS ARCHITECTURE. Their feedback (follow it):\n"
                     f"{p['plan_feedback']}")
        return user

    def write_plan(self, user: str, in_features: bool, existing: bool = False) -> dict:
        """One planning call: the validated plan (with features when in_features; on an existing codebase F0 is
        groundwork within its architecture). Not saved."""
        variant = "architecture-groundwork" if existing else "architecture-features"
        return self.ask(user, validate_plan, *self.skills, *([variant] if in_features else []))


def validate_commands(d) -> None:
    assert isinstance(d, dict) and isinstance(d.get("commands"), dict), "need 'commands' (an object, may be empty)"
    unknown = set(d["commands"]) - set(plan_commands.KEYS)
    assert not unknown, f"unknown commands {sorted(unknown)}; use {', '.join(plan_commands.KEYS)}"
    d["commands"] = {k: str(v or "").strip() for k, v in d["commands"].items()}
    d["cause"] = str(d.get("cause") or "")


class PlanRepair(OneShot):
    """Corrects the plan's commands; app/loop/plan_repair.py tries the correction out and decides."""
    name = "planning"
    skills = ("repair-plan",)

    def correct(self, plan: dict, failure: str, why: str, tried: list[str]) -> dict:
        """{cause, commands}. `failure`: how the plan fails; `why`: the supervisor's diagnosis; `tried`: corrections
        that did not help."""
        now = "\n".join(f"{k}: {v or '(none)'}" for k, v in plan_commands.of(plan).items())
        user = (f"Project: {self.project['name']}\nStack: {plan.get('stack', '')}\n\nTHE PLAN'S COMMANDS:\n{now}\n\n"
                f"HOW THEY FAIL:\n{failure}\n\nCONTRACT:\n{plan.get('contract', '')}\n\n"
                f"FILES:\n{file_tree(self.pid)}")
        if why:
            user += f"\n\nDIAGNOSIS:\n{why}"
        if tried:
            user += "\n\nALREADY TRIED (give a different correction):\n" + "\n".join(f"- {x}" for x in tried)
        return self.ask(user, validate_commands)
