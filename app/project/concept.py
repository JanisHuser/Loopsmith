"""The product concept the Thinker writes: problem, goals, functionality, constraints, open questions, decisions."""
from . import stories

CONCEPT_KEYS = ("problem", "goals", "functionality", "constraints", "open_questions", "decisions")


def normalize_concept(c) -> dict:
    c = c if isinstance(c, dict) else {}
    out: dict = {"problem": str(c.get("problem") or "").strip()}
    for k in CONCEPT_KEYS[1:]:
        out[k] = stories.lines(c.get(k))
    return out


def concept_text(c: dict | None) -> str:
    c = normalize_concept(c)
    if not any(c.values()):
        return ""
    parts = [f"Problem: {c['problem']}"] if c["problem"] else []
    for k in CONCEPT_KEYS[1:]:
        if c[k]:
            parts.append(f"{k.replace('_', ' ').capitalize()}:\n" + "\n".join(f"- {x}" for x in c[k]))
    return "\n".join(parts)


def is_empty(c) -> bool:
    return not any(normalize_concept(c).values())
