"""Fix iterations: what failed verification becomes fix work for builder agents on branch iteration-<n>, which is
then merged into the development branch. Checks a reviewer found invalid go back to the Verifier."""
import json

from ..agents.briefs import req_brief
from ..core import store
from ..workspace import branches, github, phases, quality
from . import acceptance, build, runner


def fix_instruction(req: dict, r: dict, stalled: bool) -> str:
    parts = [f"Requirement {req['id']} FAILS verification. Make it pass without breaking other requirements.",
             "", req_brief(req)]
    chk = r.get("check")
    if chk:
        parts += ["", f"Acceptance check `{req['check']['command']}` exit {chk['exit']}. Output (tail):",
                  chk["output"][-3000:]]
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
        tail = ("Fix the code (not the tests), then call run_tests until they pass." if kind == "tests" else
                "Find out why with run_app and the log, fix it, then call run_app until it passes. If the plan's "
                "run commands themselves are wrong, say so in finish.")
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
    parts = [head, "", body, "", tail]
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


def fix_iteration(pid: str, stop_ev, n: int, failing: list[dict], blocked: list[str], gates: dict, stalled: bool,
                  on_item=None) -> None:
    """Run the fix agents for iteration n on branch iteration-<n>, then merge it into development.
    on_item(item, "start") may return text put before the item's instruction and may set item["ref"] (the ticket
    the fix works on); on_item(item, "done", result) follows with the fix agent's result (its report included)."""
    ws = store.workspace(pid)
    store.git_commit(pid, f"verification results before iteration {n}")  # keeps it out of the first fix commit
    branches.start_iteration(ws, n)
    store.emit(pid, "info", f"Iteration {n}: fixing on branch {branches.iteration_branch(n)}")
    # Invalid checks go to the verifier, everything else to the builder.
    for r in failing:
        v = r.get("verdict") or {}
        if v.get("check_is_wrong"):
            acceptance.resolve_disputes(pid, stop_ev, [{"req_id": r["id"],
                                                        "reason": "Reviewer: " + v.get("evidence", "")}])
    for item in fix_items(store.load(pid), failing, blocked, gates, stalled):
        runner.phase(pid, "building", f"Iteration {n}: {item['label']}")
        head = (on_item(item, "start") or "") if on_item else ""
        res = build.run_builder(pid, stop_ev, item["role"], head + item["instruction"], focus=item["focus"],
                                ref=item.get("ref"))
        if on_item:
            on_item(item, "done", res)
    store.git_commit(pid, f"iteration {n}: bookkeeping", push=False)
    branches.finish_iteration(ws, n)
    store.emit(pid, "info", f"Iteration {n}: merged {branches.iteration_branch(n)} into {branches.DEV_BRANCH}")
    push_branches(pid, [branches.iteration_branch(n), branches.DEV_BRANCH])


def push_branches(pid: str, names: list[str]) -> None:
    repo = store.load(pid).get("repo") or {}
    if not (repo.get("url") and repo.get("auto_push")):
        return
    for name in names:
        code, out = github.git(store.workspace(pid), "push", "-u", "origin", f"refs/heads/{name}:refs/heads/{name}")
        if code != 0:
            store.emit(pid, "warn", f"git push of {name} failed: {out[-400:]}")
