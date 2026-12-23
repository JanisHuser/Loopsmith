"""The Architect: the implementation plan and its contract (stack, layout, interfaces, commands).

Architect.write_plan() asks once and returns the validated plan; app/loop/planning.py checks it against the structure
rules, asks again with the findings, and saves it. PlanRepair corrects its commands when they turn out wrong.
"""
from ..core import guidance, store
from ..project import mockups, notes, plan_commands, system_files
from .base import OneShot
from .briefs import all_reqs, existing_code, existing_note, file_tree, user_notes


LOOPSMITHS = (".loopsmith", "docs/requirements", "docs/architecture")  # in every project; no part of a plan


def validate_plan(d) -> None:
    assert isinstance(d, dict), "must be an object"
    assert d.get("contract"), "need 'contract'"
    if isinstance(d["contract"], list):  # an 8B: one string per line. Every reader gets text
        d["contract"] = "\n".join(str(x) for x in d["contract"])
    for extra in ("tasks", "features"):  # the stories are the plan's features, from their files
        d.pop(extra, None)
    d.setdefault("stack", "")
    d["setup_command"] = plan_commands.cleaned(str(d.get("setup_command") or ""))  # no stdlib module as a package
    d["test"] = {"command": plan_commands.from_the_root(str((d.get("test") or {}).get("command") or ""))}
    run = d.get("run") or {}
    d["run"] = plan_commands.of_a_program({k: str(run.get(k) or "").strip() for k in ("start", "ready", "smoke")})
    st = d.get("structure") or {}
    d["structure"] = {"preset": str(st.get("preset") or ""),
                      "layout": [str(x) for x in (st.get("layout") or []) if isinstance(x, (str, int))
                                 and not str(x).startswith(LOOPSMITHS)]}


EXTEND = (
    "The contract describes the existing system as it is plus what the requirements add. Read the code (setup, tests, "
    "entry points) and the codebase analysis before you plan; reuse its stack, test and run commands. "
    "structure.preset is \"custom\" (no preset layout: the existing one stays) and structure.layout is the existing "
    "layout plus the new files, inside the existing directories. Nothing "
    "restructures the code or recreates something that exists.")


class Architect(OneShot):
    name = "planning"
    skills = ("architecture",)

    def brief(self) -> str:
        """What the architect plans from: requirements, notes, mockups, guidance, agreed systems and existing files."""
        p, pid = self.project, self.pid
        user = (f"Project: {p['name']}\n\n{p['description']}\n\nRequirements:\n{all_reqs(p)}{user_notes(p)}"
                f"{notes.context(pid)}{mockups.context(pid)}{guidance.prompt(p, 'planner')}")
        if systems := system_files.agreed(store.main_workspace(pid)):
            user += ("\n\nTHE SYSTEMS, AGREED BY THE USER. Keep to them: their stack, their layers as the packages of "
                     "the layout, and who talks to whom. Plan nothing they do not hold:\n"
                     + "\n\n".join(f"--- {system_files.ROOT}/{x['name']}.md\n{x['text']}" for x in systems))
        user += f"\n\nExisting files in the repository (build on them if present):\n{file_tree(pid, 3)}"
        if existing_code(p):
            user += f"{existing_note(p)}\n{EXTEND}"
        return user

    def write_plan(self, user: str) -> dict:
        """One planning call: the validated plan. Not saved."""
        plan: dict = self.ask(user, validate_plan, *self.skills)
        return plan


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
