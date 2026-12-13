"""The Thinker: product discovery. Works out what the user actually wants and writes the product concept.

One-shot here ("Draft" writes a first concept from the description); interactive in the requirements chat
(app/agents/chat.py, update_concept tool).
"""
from ..core import llm, store
from ..project import notes, skills
from ..project.concept import normalize_concept

def write_concept(pid: str) -> dict:
    """A first product concept from the project's description (and earlier answers). Not saved."""
    p = store.load(pid)
    user = f"Project name: {p['name']}\n\nIdea:\n{p['description']}"
    if p.get("answers"):
        user += f"\n\nAnswers to earlier questions / extra details:\n{p['answers']}"
    user += notes.context(pid)
    return normalize_concept(llm.ask_json(skills.text("concept", pid), user, lambda d: None,
                                          meter={"pid": pid, "role": "thinker"}))
