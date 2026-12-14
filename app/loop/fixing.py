"""Fix iterations: what failed verification becomes fix work for builder agents, each on the branch the caller gives
it or on iteration-<n> (hardening), merged back into the branch that is verified next. Checks a reviewer found
invalid go back to the Verifier."""
import json
import re

from ..agents.briefs import req_brief
from ..core import store
from ..project import exploits
from ..workspace import branches, phases, quality
from ..workspace.shell import PROTECTED
from . import acceptance, build, runner

_PROTECTED_WRITE = re.compile(r"(Read-only file system|Permission denied|PermissionError)[^\n]*" + re.escape(PROTECTED))
PROTECTED_HINT = (f"ROOT CAUSE: the code writes into `{PROTECTED}/`, which is mounted read-only wherever the app and "
                  f"tests run (it holds Loopsmith's locked checks). This is not an environment limitation to work "
                  f"around: move that data (files, directories, caches) to a path outside `{PROTECTED}/`, such as "
                  f"the app's own data directory.")


def protected_hint(*texts: str) -> list[str]:
    """Lines to add when a failure shows the code writing into the read-only .loopsmith/ directory."""
    return ["", PROTECTED_HINT] if any(_PROTECTED_WRITE.search(t or "") for t in texts) else []


def fix_instruction(req: dict, r: dict, stalled: bool) -> str:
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
    if stalled:
        parts += ["", "WARNING: previous fix attempts did not improve the results. Step back: re-read the "
                      "requirement, the check and the code from scratch, find the real root cause, and consider a "
                      "different approach instead of patching symptoms."]
    parts += ["", f"Re-run `{req['check']['command']}` to confirm it passes before you finish."
              if (req.get("check") or {}).get("command") else ""]
    return "\n".join(parts)


def gate_instruction(kind: str, gates: dict, stalled: bool, p: dict) -> str:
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
    if stalled:
        parts += ["", "WARNING: previous attempts did not improve the results. Step back and find the root cause."]
    return "\n".join(parts)


def fix_items(p: dict, failing: list[dict], blocked: list[str], gates: dict, stalled: bool) -> list[dict]:
    """The fix work of one iteration: one item per failing requirement, then the gates to fix. Functional gates
    are fixed together with requirements; structure/quality only once everything functional passes, so small
    models are not handed both at once."""
    reqs = {r["id"]: r for r in p["requirements"]}
    failing = [r for r in failing if r.get("outcome") != "NEEDS_REVIEW"]
    items = [{"key": r["id"], "role": f"fixer:{r['id']}", "label": f"fixing {r['id']}", "focus": [r["id"]],
              "requirements": [r["id"]], "instruction": fix_instruction(reqs[r["id"]], r, stalled)} for r in failing]
    functional = [k for k in blocked if k in ("tests", "run")]
    cosmetic = [k for k in blocked if k in ("structure", "quality")]
    for kind in functional + (cosmetic if not failing and not functional else []):
        items.append({"key": f"gate:{kind}", "role": f"fixer:{kind}", "label": f"fixing the {kind} gate",
                      "focus": None, "requirements": [], "instruction": gate_instruction(kind, gates, stalled, p)})
    return items


def exploit_items(broken: list[dict]) -> list[dict]:
    return [{"key": exploits.key(x), "role": f"fixer:{x['id']}", "label": f"fixing exploit {x['id']}", "focus": None,
             "requirements": [], "instruction": exploits.instruction(x)} for x in broken]


def fix_iteration(pid: str, stop_ev, n: int, failing: list[dict], blocked: list[str], gates: dict, stalled: bool,
                  on_item=None, base: str = branches.DEV_BRANCH, broken: list[dict] | None = None) -> None:
    """Run the fix agents for iteration n and merge their work into `base` (development, or the feature's branch).
    broken: the exploits that work (app/loop/attack.py).
    A fix works on the branch on_item gives it (item["branch"]: its ticket's branch), else on iteration-<n>.
    on_item(item, "start") may return text put before the item's instruction and may set item["ref"] (the ticket
    the fix works on) and item["branch"]; on_item(item, "done", result) follows with the fix agent's result."""
    store.git_commit(pid, f"verification results before iteration {n}")  # keeps it out of the first fix commit
    own = branches.iteration_branch(n)
    current, used = build.enter(pid, own, base), False
    store.emit(pid, "info", f"Iteration {n}: fixing off {base}")
    # Invalid checks go to the verifier, everything else to the builder.
    for r in failing:
        v = r.get("verdict") or {}
        if v.get("check_is_wrong"):
            acceptance.resolve_disputes(pid, stop_ev, [{"req_id": r["id"],
                                                        "reason": "Reviewer: " + v.get("evidence", "")}])
    for item in fix_items(store.load(pid), failing, blocked, gates, stalled) + exploit_items(broken or []):
        runner.phase(pid, "building", f"Iteration {n}: {item['label']}")
        head = (on_item(item, "start") or "") if on_item else ""
        name = item.get("branch") or own
        if name != current:
            used = (build.leave(pid, current, base) and current == own) or used
            current = build.enter(pid, name, base)
        res = build.run_builder(pid, stop_ev, item["role"], head + item["instruction"], focus=item["focus"],
                                ref=item.get("ref"))
        if on_item:
            on_item(item, "done", res)
    used = (build.leave(pid, current, base) and current == own) or used
    if not used:  # nothing was fixed on iteration-<n> itself: every fix went to a ticket's branch
        branches.drop(store.workspace(pid), own)
    store.emit(pid, "info", f"Iteration {n}: fixes merged into {base}")
