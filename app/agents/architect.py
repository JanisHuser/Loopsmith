"""The Architect: the implementation plan and its contract (layout, interfaces, commands, tasks, sprints).

write_plan() asks once and returns the validated plan; app/loop/planning.py checks it against the structure rules,
asks again with the findings, and saves it.
"""
from ..core import guidance, llm, store
from ..project import mockups, notes
from .briefs import all_reqs, all_stories, existing_code, existing_note, file_tree, user_notes

SYSTEM = """You are a pragmatic software architect. Produce an implementation plan for the requirements.

The plan has a CONTRACT: the exact file layout, entry points, public functions/classes/CLI commands/HTTP
endpoints with signatures, data formats, and how to run the software. Independent testers will write
acceptance tests against this contract BEFORE the code exists, so it must be precise.

The code runs inside a Linux container (Debian, python3, node/npm, git, build-essential available; you can
install more packages with pip/npm/apt-get in setup_command). Choose a stack that fits the requirements
(prefer what the user asked for).

Tasks are small, ordered steps (as many as the work needs). Each task lists the requirement ids it serves.
setup_command installs all dependencies (including test frameworks, coverage and dev tools) idempotently; it is
re-run before every verification round.

Testing and running are SEPARATE:
- test.command runs the project's own unit/integration tests from the workspace root (e.g. `python3 -m pytest -q
  tests`, `npm test`). Not the acceptance tests: those are written separately.
- run.start starts the app in the background-able foreground form (e.g. `uvicorn app.main:app --port 8000`); leave
  it empty for a library or CLI. run.ready is a command that exits 0 once the app is ready (e.g. `curl -sf
  localhost:8000/health`). run.smoke exercises the main path once (for a CLI: run it directly).
- structure.preset names the layout preset you follow; structure.layout lists every file and directory (ending
  in /) the project will have, including tests, README and config files. It is checked against the structure
  rules before the plan is accepted.

Reply with ONLY JSON:
{"stack":"...","setup_command":"...",
 "test":{"command":"..."},
 "run":{"start":"...","ready":"...","smoke":"..."},
 "structure":{"preset":"...","layout":["README.md","src/pkg/","src/pkg/core.py","tests/unit/test_core.py"]},
 "contract":"...multi-line contract...",
 "tasks":[{"id":"T1","title":"...","details":"...","requirements":["REQ-1"]}]}"""

SPRINTS = """
WORK IN SPRINTS (like Scrum). The contract still covers the COMPLETE system, but it is built in order:
- Sprint S0 is the ARCHITECTURE sprint: the walking skeleton of the whole system: the full file layout, entry
  points, every public module/class/function/CLI command/endpoint from the contract with its real signature, the
  wiring between components, setup, the unit test harness with a first passing test, and working run commands.
  S0 serves no requirement on its own.
- Then as many feature sprints S1..Sn as the system needs: each delivers ONE coherent, demoable feature,
  ordered so that each builds on the ones before. Prefer more, smaller sprints over a few big ones. Sprints are
  planned in USER STORIES: every story belongs to exactly one feature sprint, and its requirements are built and
  verified there. Requirements that no story covers go to the sprint where they fit ("requirements").
- Every task names its sprint ("sprint": "S0", "S1", ...). Keep tasks small; a sprint has as many as it needs.
Add to the JSON: "sprints":[{"id":"S0","goal":"Architecture: ...","stories":[],"requirements":[]},
 {"id":"S1","goal":"...","stories":["US-1"],"requirements":[]}] and "sprint" on every task."""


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
                 f"add. Read the code (setup, tests, entry points) before you plan; reuse its stack, test and run "
                 f"commands. Sprint S0 only adds the skeleton of the NEW parts and wires them into the existing code; "
                 f"no task recreates something that already exists.")
    if p.get("plan_feedback"):
        user += f"\n\nTHE USER REJECTED THE PREVIOUS ARCHITECTURE. Their feedback (follow it):\n{p['plan_feedback']}"
    return user


def write_plan(pid: str, user: str, in_sprints: bool) -> dict:
    """One planning call: the validated plan (with sprints when in_sprints). Not saved."""
    return llm.ask_json(SYSTEM + (SPRINTS if in_sprints else ""), user, validate_plan,
                        meter={"pid": pid, "role": "planning"})
