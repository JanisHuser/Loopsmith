"""User stories: the Realist's structure on top of a requirement, scoring and the completeness gate (no LLM).

A requirement is a user story. Besides title, description, acceptance criteria, verification and priority it has
  story           {"as_a", "i_want", "so_that"}
  functional      functional requirements
  non_functional  non-functional requirements (performance, security, usability, ...)
  edge_cases      edge cases and failure scenarios
  depends_on      ids of stories that must be built first
  complexity      story points 1, 2, 3, 5, 8, 13
  scores          criteria from STORY_SCORING, each 1..5 (business_value, user_impact, complexity, risk, clarity)
  dod             story-specific Definition of Done (the global DEFINITION_OF_DONE always applies too)
evaluate() adds the derived fields: score (weighted, for prioritising), ready and missing (completeness gate).
"""
import re
from typing import Any

LIST_KEYS = ("functional", "non_functional", "edge_cases", "dod")
STORY_KEYS = ("story", *LIST_KEYS, "depends_on", "complexity", "scores")
DERIVED = ("score", "ready", "missing")
POINTS = (1, 2, 3, 5, 8, 13)
PARTS = ("as_a", "i_want", "so_that")


def lines(v: Any) -> list[str]:
    """One entry per item; models sometimes send one bulleted text block."""
    items = v if isinstance(v, list) else [v or ""]
    out = []
    for item in items:
        for line in str(item).splitlines():
            line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line).strip()
            if line:
                out.append(line)
    return out


def weights(spec: str) -> dict[str, float]:
    """'business_value:3, risk:-1' -> {'business_value': 3.0, 'risk': -1.0}; malformed parts are ignored."""
    out = {}
    for part in (spec or "").split(","):
        name, _, w = part.partition(":")
        try:
            out[name.strip()] = float(w)
        except ValueError:
            continue
    return {k: v for k, v in out.items() if k}


def _number(v: Any) -> float | None:
    """A number from whatever the model sent ("3", 3.0, ...); None when it is not one."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def normalize(r: dict, req_ids: list[str] | None = None, criteria: list[str] | None = None) -> dict:
    """Clean the story fields of one requirement in place (missing fields become empty)."""
    raw_story = r.get("story")
    st: dict = raw_story if isinstance(raw_story, dict) else {}
    r["story"] = {k: str(st.get(k) or "").strip() for k in PARTS}
    for k in LIST_KEYS:
        r[k] = lines(r.get(k))
    deps = r.get("depends_on") or []
    deps = [d.strip() for d in (deps.split(",") if isinstance(deps, str) else deps) if str(d).strip()]
    r["depends_on"] = [d for d in deps if d != r.get("id") and (req_ids is None or d in req_ids)]
    c = _number(r.get("complexity"))
    r["complexity"] = None if c is None else min(POINTS, key=lambda pt: abs(pt - c))
    raw_scores = r.get("scores")
    raw: dict = raw_scores if isinstance(raw_scores, dict) else {}
    scores = {}
    for k, v in raw.items():
        n = _number(v)
        if n is not None and (criteria is None or k in criteria):
            scores[k] = max(1, min(5, round(n)))
    r["scores"] = scores
    return r


def score(r: dict, w: dict[str, float]) -> float | None:
    s = r.get("scores") or {}
    if not s or not w:
        return None
    return round(sum(w[k] * s[k] for k in w if k in s), 1)


def missing(r: dict, min_clarity: int) -> list[str]:
    """What keeps a story from being ready for implementation."""
    out = []
    st = r.get("story") or {}
    if not all(st.get(k) for k in PARTS):
        out.append("story (As a / I want / So that)")
    if not r.get("acceptance_criteria"):
        out.append("acceptance criteria")
    if not r.get("complexity"):
        out.append("complexity")
    clarity = (r.get("scores") or {}).get("clarity")
    if clarity is None:
        out.append("clarity score")
    elif clarity < min_clarity:
        out.append(f"clarity {clarity} < {min_clarity}: needs clarification")
    return out


def evaluate(reqs: list[dict], weight_spec: str, min_clarity: int) -> None:
    """Add score / ready / missing to every requirement (in place)."""
    w = weights(weight_spec)
    ids = [r["id"] for r in reqs]
    for r in reqs:
        normalize(r, ids)
        r["score"] = score(r, w)
        r["missing"] = missing(r, min_clarity)
        r["ready"] = not r["missing"]


def brief(r: dict) -> str:
    """Story lines for agent prompts (empty for plain requirements)."""
    st = r.get("story") or {}
    out = []
    if all(st.get(k) for k in PARTS):
        out.append(f"  As a {st['as_a']}, I want {st['i_want']}, so that {st['so_that']}.")
    for key, label in (("functional", "Functional"), ("non_functional", "Non-functional"),
                       ("edge_cases", "Edge cases"), ("dod", "Definition of Done")):
        if r.get(key):
            out.append(f"  {label}:\n" + "\n".join(f"    - {x}" for x in r[key]))
    if r.get("depends_on"):
        out.append(f"  Depends on: {', '.join(r['depends_on'])}")
    return "\n".join(out)
