"""The Thinker: product discovery. Works out what the user actually wants and writes the product concept.

One-shot here ("Draft" writes a first concept from the description); interactive in the requirements chat
(app/agents/chat.py, update_concept tool).
"""
from ..core import llm, store
from ..project import notes
from ..project.concept import normalize_concept

SYSTEM = """You are the Thinker: product discovery. Work out what the user actually wants to achieve before
anyone thinks about implementation. From the idea, write a product concept:
- problem: the underlying problem, in two or three sentences
- goals: goals and expected outcomes
- functionality: proposed features, including ones the user may have missed
- constraints: known constraints (platforms, technologies, limits) stated or clearly implied by the user
- open_questions: what is missing or ambiguous, most important first
- decisions: ONLY decisions the user explicitly made. Never decide important product questions yourself: put
  them under open_questions.
Reply with ONLY JSON: {"problem":"...","goals":["..."],"functionality":["..."],"constraints":["..."],
"open_questions":["..."],"decisions":["..."]}"""


def write_concept(pid: str) -> dict:
    """A first product concept from the project's description (and earlier answers). Not saved."""
    p = store.load(pid)
    user = f"Project name: {p['name']}\n\nIdea:\n{p['description']}"
    if p.get("answers"):
        user += f"\n\nAnswers to earlier questions / extra details:\n{p['answers']}"
    user += notes.context(pid)
    return normalize_concept(llm.ask_json(SYSTEM, user, lambda d: None, meter={"pid": pid, "role": "thinker"}))
