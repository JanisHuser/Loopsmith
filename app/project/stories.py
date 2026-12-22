"""User stories and requirements: two layers (pure functions, no LLM, no I/O).

Requirements (p["requirements"], REQ-n) are what gets verified: acceptance criteria, a locked acceptance test, a QA
verdict. kind is "functional" or "non_functional" (performance, security, usability, ...). A non-functional
requirement is project-wide: it is verified with the first feature whose stories need it and re-checked after that.

User stories (p["stories"], US-n) are the planning layer: value for a user, sized for a feature.
  story          {"as_a", "i_want", "so_that"}
  requirements   ids of the requirements this story delivers (many-to-many: a requirement can serve several stories)
  edge_cases     edge cases and failure scenarios
  depends_on     ids of stories that must be built first
  priority       must | should | could;  complexity: story points 1, 2, 3, 5, 8, 13
  scores         criteria from STORY_SCORING, each 1..5 (business_value, user_impact, complexity, risk, clarity)
  dod            story-specific Definition of Done (the global DEFINITION_OF_DONE always applies too)
evaluate() adds score / ready / missing (the completeness gate) to stories, and to every requirement the ids of the
stories it serves plus their text (story_context), which goes into every agent's brief of that requirement.
A story is done when all its requirements pass.
"""
import re
from typing import Any

PARTS = ("as_a", "i_want", "so_that")
POINTS = (1, 2, 3, 5, 8, 13)
PRIORITIES = ("must", "should", "could")
DERIVED = ("score", "ready", "missing")
# Story fields that lived on requirements before the two layers existed (migrated by migrate()).
LEGACY_KEYS = ("story", "functional", "non_functional", "edge_cases", "depends_on", "complexity", "scores", "dod",
               "score", "ready", "missing")


# What models write for an empty list: "None", "N/A", "-", "No open questions."
_NOTHING = re.compile(r"(?:n/?a|null|nil|-+|—|(?:none|nothing|no(?: open| further| other)? (?:questions?|concerns?|"
                      r"edge cases?))(?: (?:yet|at this time|so far))?)\.?", re.IGNORECASE)


def lines(v: Any) -> list[str]:
    """One entry per item; models sometimes send one bulleted text block, or a placeholder for nothing."""
    items = v if isinstance(v, list) else [v or ""]
    out = []
    for item in items:
        if item is None:
            continue
        for line in str(item).splitlines():
            line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line).strip()
            if line and not _NOTHING.fullmatch(line):
                out.append(line)
    return out


def ids(v: Any) -> list[str]:
    """'REQ-1, REQ-2' / ['REQ-1'] -> ['REQ-1', 'REQ-2']"""
    items = v if isinstance(v, list) else re.split(r"[,\s]+", str(v or ""))
    return [str(x).strip() for x in items if str(x).strip()]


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


def kind(v: Any) -> str:
    return "non_functional" if str(v or "").lower().replace("-", "_") in ("non_functional", "nfr", "nonfunctional") \
        else "functional"


def normalize_story(s: dict, req_ids: list[str] | None = None, story_ids: list[str] | None = None,
                    criteria: list[str] | None = None) -> dict:
    """Clean one story in place (missing fields become empty)."""
    raw_story = s.get("story")
    st: dict = raw_story if isinstance(raw_story, dict) else {}
    s["story"] = {k: str(st.get(k) or "").strip() for k in PARTS}
    s["title"] = str(s.get("title") or s["story"]["i_want"] or "").strip()[:200]
    s["description"] = str(s.get("description") or "").strip()
    s["requirements"] = [r for r in dict.fromkeys(ids(s.get("requirements"))) if req_ids is None or r in req_ids]
    s["edge_cases"] = lines(s.get("edge_cases"))
    s["dod"] = lines(s.get("dod"))
    s["depends_on"] = [d for d in ids(s.get("depends_on"))
                       if d != s.get("id") and (story_ids is None or d in story_ids)]
    s["priority"] = s.get("priority") if s.get("priority") in PRIORITIES else "must"
    c = _number(s.get("complexity"))
    s["complexity"] = None if c is None else min(POINTS, key=lambda pt: abs(pt - c))
    raw_scores = s.get("scores")
    scores: dict[str, int] = {}
    for k, v in (raw_scores if isinstance(raw_scores, dict) else {}).items():
        n = _number(v)
        if n is not None and (criteria is None or k in criteria):
            scores[k] = max(1, min(5, round(n)))
    s["scores"] = scores
    return s


def score(s: dict, w: dict[str, float]) -> float | None:
    sc = s.get("scores") or {}
    if not sc or not w:
        return None
    return round(sum(w[k] * sc[k] for k in w if k in sc), 1)


def missing(s: dict, reqs: dict[str, dict], min_clarity: int) -> list[str]:
    """What keeps a story from being ready for implementation. A story that is a folder of requirement files
    (project/filed.py) is complete by its format: it is here because the user agreed every one of them."""
    if s.get("folder"):
        return [] if s.get("requirements") else ["requirements (none agreed)"]
    out = []
    st = s.get("story") or {}
    if not all(st.get(k) for k in PARTS):
        out.append("story (As a / I want / So that)")
    if not s.get("requirements"):
        out.append("requirements (none linked)")
    out += [f"acceptance criteria of {r}" for r in s.get("requirements") or []
            if r in reqs and not reqs[r].get("acceptance_criteria")]
    if not s.get("complexity"):
        out.append("complexity")
    clarity = (s.get("scores") or {}).get("clarity")
    if clarity is None:
        out.append("clarity score")
    elif clarity < min_clarity:
        out.append(f"clarity {clarity} < {min_clarity}: needs clarification")
    return out


def story_line(s: dict) -> str:
    st = s.get("story") or {}
    if all(st.get(k) for k in PARTS):
        return f"{s['id']} {s['title']}: As a {st['as_a']}, I want {st['i_want']}, so that {st['so_that']}."
    return f"{s['id']} {s['title']}"


def evaluate(p: dict, weight_spec: str, min_clarity: int) -> None:
    """Normalise stories and requirements, add the derived story fields and link requirements to their stories."""
    reqs = {r["id"]: r for r in p.get("requirements") or []}
    stories = p.setdefault("stories", [])
    story_ids = [s.get("id") for s in stories]
    w = weights(weight_spec)
    for s in stories:
        normalize_story(s, list(reqs), story_ids)
        s["score"] = score(s, w)
        s["missing"] = missing(s, reqs, min_clarity)
        s["ready"] = not s["missing"]
    for r in reqs.values():
        r["kind"] = kind(r.get("kind"))
        mine = [s for s in stories if r["id"] in s["requirements"]]
        r["stories"] = [s["id"] for s in mine]
        r["story_context"] = "\n".join(story_line(s) for s in mine)


def brief(s: dict) -> str:
    """A story for agent prompts."""
    out = [story_line(s)]
    if s.get("description"):
        out.append(f"  {s['description']}")
    if s.get("requirements"):
        out.append(f"  Requirements: {', '.join(s['requirements'])}")
    for key, label in (("edge_cases", "Edge cases"), ("dod", "Definition of Done")):
        if s.get(key):
            out.append(f"  {label}:\n" + "\n".join(f"    - {x}" for x in s[key]))
    if s.get("depends_on"):
        out.append(f"  Depends on: {', '.join(s['depends_on'])}")
    return "\n".join(out)


def requirement_lines(r: dict) -> str:
    """The stories a requirement serves, for its brief (empty when it serves none)."""
    ctx = r.get("story_context") or ""
    return "  Part of the user stor" + ("ies" if "\n" in ctx else "y") + ":\n" + \
        "\n".join(f"    {x}" for x in ctx.splitlines()) if ctx else ""


def next_id(items: list[dict], prefix: str) -> str:
    nums = [int(x["id"].split("-")[1]) for x in items if str(x.get("id", "")).startswith(prefix + "-")
            and str(x["id"]).split("-")[1].isdigit()]
    return f"{prefix}-{max(nums, default=0) + 1}"


def migrate(p: dict) -> bool:
    """Projects from before the two layers: story fields on requirements become stories (one per requirement,
    linked to it). Plain requirements without any story data get no story. Returns whether anything changed."""
    if "stories" in p:
        return False
    stories: list[dict] = []
    for r in p.get("requirements") or []:
        legacy = {k: r.pop(k) for k in LEGACY_KEYS if k in r}
        r["kind"] = kind(r.get("kind"))
        if not any(legacy.get(k) for k in ("story", "scores", "complexity", "edge_cases", "functional")):
            continue
        notes = [*(f"Functional: {x}" for x in lines(legacy.get("functional"))),
                 *(f"Non-functional: {x}" for x in lines(legacy.get("non_functional")))]
        stories.append({"id": f"US-{len(stories) + 1}", "title": r.get("title", ""), "story": legacy.get("story"),
                        "description": "\n".join(notes), "requirements": [r["id"]],
                        "edge_cases": legacy.get("edge_cases"), "depends_on": ids(legacy.get("depends_on")),
                        "priority": r.get("priority"), "complexity": legacy.get("complexity"),
                        "scores": legacy.get("scores"), "dod": legacy.get("dod")})
    by_req = {s["requirements"][0]: s["id"] for s in stories}  # old dependencies pointed at requirement ids
    for s in stories:
        s["depends_on"] = [by_req[d] for d in s["depends_on"] if d in by_req]
    p["stories"] = stories
    return True
