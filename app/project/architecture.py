"""The existing architecture is fixed: rules a plan for an existing codebase must keep (pure functions, no LLM).

A plan for a cloned or forked repository extends what is there. It must not add new top-level directories (a new
layout), and no feature or task may restructure, rewrite or migrate the code. app/loop/planning.py asks the
planner again with these findings, like the structure rules. The repository's top level comes from
app/workspace/survey.py.
"""
import re

ALLOWED_NEW_TOP = {"docs", ".github"}  # adding documentation or CI does not change the architecture

RESTRUCTURE = re.compile(
    r"\b(restructur\w*|reorgani[sz]\w*|re-?architect\w*|rewrit\w*|re-?implement\w*|from scratch|"
    r"migrat\w* (?:to|from)|port(?:ing)? (?:to|from)|replace the (?:framework|architecture|stack)|"
    r"new (?:architecture|project layout|folder structure)|walking skeleton)\b", re.I)


def _finding(file: str, rule: str, message: str) -> dict:
    return {"file": file, "category": "architecture", "rule": rule, "message": message}


def new_top_level(layout: list[str], existing_top: list[str]) -> list[str]:
    """Top-level directories the planned layout adds."""
    have = {t.rstrip("/") for t in existing_top}
    new = []
    for path in layout:
        parts = str(path).strip().removeprefix("./").lstrip("/").split("/")
        if len(parts) > 1 or str(path).endswith("/"):
            top = parts[0]
            if top and top not in have and top not in ALLOWED_NEW_TOP and top not in new:
                new.append(top)
    return new


def findings(plan: dict, existing_top: list[str]) -> list[dict]:
    """How a plan breaks the existing architecture (empty when it keeps it)."""
    out = [_finding(f"{d}/", "layout", "a new top-level directory changes the project's layout: put new code into the "
                    "existing packages and directories (see docs/notes/codebase-analysis.md)")
           for d in new_top_level((plan.get("structure") or {}).get("layout") or [], existing_top)]
    items = [(t.get("id") or "task", f"{t.get('title', '')} {t.get('details', '')}") for t in plan.get("tasks") or []]
    items += [(x.get("id") or "feature", str(x.get("goal") or ""))
              for x in (plan.get("features") or plan.get("features") or []) if isinstance(x, dict)]
    for where, text in items:
        m = RESTRUCTURE.search(text)
        if m:
            out.append(_finding(where, "restructure", f"'{m.group(0)}': the existing architecture is fixed; extend the "
                                "existing modules with focused changes instead of restructuring or rewriting them"))
    return out
