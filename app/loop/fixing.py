"""What a failed check or gate says to the worker who fixes it: the text of the ticket or bug it becomes."""
import json
import re

from ..agents.briefs import req_brief
from ..core import store
from ..workspace import phases, quality
from ..workspace.shell import PROTECTED

_PROTECTED_WRITE = re.compile(r"(Read-only file system|Permission denied|PermissionError)[^\n]*" + re.escape(PROTECTED))
PROTECTED_HINT = (f"ROOT CAUSE: the code writes into `{PROTECTED}/`, which is mounted read-only wherever the app and "
                  f"tests run (it holds Loopsmith's locked checks). This is not an environment limitation to work "
                  f"around: move that data (files, directories, caches) to a path outside `{PROTECTED}/`, such as "
                  f"the app's own data directory.")


def protected_hint(*texts: str) -> list[str]:
    """Lines to add when a failure shows the code writing into the read-only .loopsmith/ directory."""
    return ["", PROTECTED_HINT] if any(_PROTECTED_WRITE.search(t or "") for t in texts) else []


def fix_instruction(req: dict, r: dict) -> str:
    parts = [f"Requirement {req['id']} FAILS verification. Make it pass without breaking other requirements.",
             "", req_brief(req)]
    chk = r.get("check")
    if chk:
        parts += ["", f"Acceptance check `{req['check']['command']}` exit {chk['exit']}. Output (tail):",
                  chk["output"][-3000:]]
        parts += protected_hint(chk["output"])
    v = r.get("verdict")
    if v:
        parts += ["", f"Reviewer evidence: {v.get('evidence', '')}",
                  f"Reviewer fix instructions: {v.get('fix_instructions', '')}"]
    parts += ["", f"Re-run `{req['check']['command']}` to confirm it passes before you finish."
              if (req.get("check") or {}).get("command") else ""]
    return "\n".join(parts)


def gate_instruction(kind: str, gates: dict, p: dict) -> str:
    head = {"tests": "The project's own unit tests FAIL verification (the test gate).",
            "run": "The app FAILS verification in the run phase (start -> ready -> smoke).",
            "structure": "The project FAILS verification on the structure gate: the layout breaks structure rules.",
            "quality": "The project FAILS verification on the quality gate: these quality goals are not met."}[kind]
    if kind in ("tests", "run"):
        body = phases.summary(kind, gates[kind])
        tail = ("Fix the cause, then call run_tests until they pass. Never weaken a test; update one only when it "
                "pins behaviour that was changed on purpose." if kind == "tests" else
                "Find out why with run_app and the log, fix it, then call run_app until it passes. If the plan's "
                "commands themselves are wrong (setup installs a package that does not exist, the ready probe asks "
                "for a URL the app does not serve, the port does not match), correct them with set_run_commands "
                "(skill `run-commands`). A port already in use is a process"
                " an earlier command left running: stop it with run_command.")
    else:
        try:
            analysis = json.loads((store.project_dir(p["id"]) / "quality.json").read_text())
        except (OSError, json.JSONDecodeError):
            analysis = None
        body = quality.summary(analysis, 40)
        tail = ("Fix the findings at their root: split long functions and files, remove duplication, fix types and "
                "lint, move files to where the structure rules want them. Never add suppression comments. Run "
                "`ruff format` / `prettier --write` for format findings. Keep all tests passing; call run_quality "
                "and run_tests before you finish.")
    parts = [head, "", body, *(protected_hint(body) if kind in ("tests", "run") else []), "", tail]
    return "\n".join(parts)
