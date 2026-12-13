"""The Thinker: product discovery. Works out what the user actually wants and writes the product concept.

One-shot here ("Draft" writes a first concept from the description); interactive in the requirements chat
(app/agents/chat.py, update_concept tool).
"""
from ..project import notes
from ..project.concept import normalize_concept
from .base import OneShot


class Thinker(OneShot):
    name = "thinker"
    skills = ("concept",)

    def write_concept(self) -> dict:
        """A first product concept from the project's description (and earlier answers). Not saved."""
        p = self.project
        user = f"Project name: {p['name']}\n\nIdea:\n{p['description']}"
        if p.get("answers"):
            user += f"\n\nAnswers to earlier questions / extra details:\n{p['answers']}"
        return normalize_concept(self.ask(user + notes.context(self.pid), lambda d: None))
