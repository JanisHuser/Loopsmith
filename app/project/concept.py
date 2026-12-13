"""The product concept the Thinker writes: problem, goals, functionality, constraints, open questions, decisions."""
import difflib
import re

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


# The user's answers to earlier questions live in the project's `answers` text as "Q: question\nA: answer" blocks
# (app/chat/realist_review.py); other text there (feedback on an approval) is left alone.
_QA = re.compile(r"^Q: (?P<q>.+?)\nA: (?P<a>.*?)(?=\n\nQ: |\n\n|\Z)", re.MULTILINE | re.DOTALL)
SAME = 0.85  # how alike two questions must be to count as the same one (difflib ratio)


def plain_question(line: str) -> str:
    """A question without its input kind: 'Floats? [one: A | B]' -> 'Floats?'."""
    return line.split("[", 1)[0].strip() or line.strip()


def _key(q: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", plain_question(q).lower())).strip()


def answered(answers: str | None) -> dict[str, str]:
    """The questions answered so far: question -> answer (the latest one when a question was answered twice)."""
    return {m["q"].strip(): m["a"].strip() for m in _QA.finditer(answers or "")}


def is_answered(question: str, answers: str | None) -> bool:
    k = _key(question)
    return any(k == _key(q) or difflib.SequenceMatcher(None, k, _key(q)).ratio() >= SAME for q in answered(answers))


def unanswered(questions: list[str], answers: str | None) -> list[str]:
    """The questions the user has not answered yet, each once (a model asks answered ones again)."""
    out: list[str] = []
    for q in questions:
        if not is_answered(q, answers) and _key(q) not in {_key(x) for x in out}:
            out.append(q)
    return out


def record_answers(answers: str | None, new: dict[str, str]) -> str:
    """`answers` with the new answers: a question answered again replaces its earlier answer."""
    keys = {_key(q) for q in new}
    text = _QA.sub(lambda m: "" if _key(m["q"]) in keys else m.group(0), answers or "")
    blocks = [b.strip() for b in re.split(r"\n{2,}", text) if b.strip()]
    blocks += [f"Q: {plain_question(q)}\nA: {a}" for q, a in new.items()]
    return "\n\n".join(blocks)
