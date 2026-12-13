"""The Architect: the implementation plan and its contract (layout, interfaces, commands, tasks, features).

write_plan() asks once and returns the validated plan; app/loop/planning.py checks it against the structure rules,
asks again with the findings, and saves it.
"""
from ..core import guidance, llm, store
from ..project import mockups, notes, skills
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
    d.setdefault("setup_command", "")
    d["test"] = {"command": str((d.get("test") or {}).get("command") or "")}
    run = d.get("run") or {}
    d["run"] = {k: str(run.get(k) or "") for k in ("start", "ready", "smoke")}
    st = d.get("structure") or {}
    d["structure"] = {"preset": str(st.get("preset") or ""),
                      "layout": [str(x) for x in (st.get("layout") or []) if isinstance(x, (str, int))]}


def brief(pid: str) -> str:
    """What the architect plans from: requirements, stories, notes, mockups, guidance, existing files, and the user's
    feedback on a rejected architecture."""
    p = store.load(pid)
    user = (f"Project: {p['name']}\n\n{p['description']}\n\nUser stories:\n{all_stories(p) or '(none)'}"
            f"\n\nRequirements:\n{all_reqs(p)}{user_notes(p)}"
            f"{notes.context(pid)}{mockups.context(pid)}{guidance.prompt(p, 'planner')}")
    user += f"\n\nExisting files in the repository (build on them if present):\n{file_tree(pid, 3)}"
    if existing_code(p):
        user += (f"{existing_note(p)}\nThe contract describes the existing system as it is plus what the requirements "
                 f"add. Read the code (setup, tests, entry points) and the codebase analysis before you plan; reuse "
                 f"its stack, test and run commands. structure.preset is \"custom\" (no preset layout: the existing "
                 f"one stays) and structure.layout is the existing layout plus the new files, inside the existing "
                 f"directories. No feature restructures the code and no task recreates something that exists.")
    if p.get("plan_feedback"):
        user += f"\n\nTHE USER REJECTED THE PREVIOUS ARCHITECTURE. Their feedback (follow it):\n{p['plan_feedback']}"
    return user


def write_plan(pid: str, user: str, in_features: bool, existing: bool = False) -> dict:
    """One planning call: the validated plan (with features when in_features; on an existing codebase F0 is groundwork
    within its architecture). Not saved."""
    system = skills.text("architecture", pid)
    if in_features:
        system += "\n\n" + skills.text("architecture-groundwork" if existing else "architecture-features", pid)
    return llm.ask_json(system, user, validate_plan, meter={"pid": pid, "role": "planning"})
