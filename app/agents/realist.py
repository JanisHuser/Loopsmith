"""The Realist: requirements engineering and critical analysis.

Challenges the product concept and turns it into requirements (verifiable) and user stories (planning) linked to
them, with scores (see app/project/stories.py); what it cannot resolve goes back as questions. It also folds change
requests the user queues while the loop runs into the stories and requirements. Its replies are validated here and
returned; app/loop/discovery.py saves them.
"""
import re

from ..core import config
from ..project import notes, stories
from ..project.concept import concept_text
from ..project.requirements import normalize_criteria, validate_reqs
from .base import OneShot
from .briefs import all_reqs, all_stories


def criteria() -> list[str]:
    return list(stories.weights(config.STORY_SCORING)) or ["clarity"]


def validate_stories(d) -> None:
    validate_reqs(d)  # title, acceptance criteria, ids, verification, priority
    req_ids = [r["id"] for r in d["requirements"]]
    raw = d.get("stories")
    assert isinstance(raw, list) and raw, "need a non-empty 'stories' list"
    for i, st in enumerate(raw, 1):
        assert isinstance(st, dict) and (st.get("title") or (st.get("story") or {}).get("i_want")), \
            f"story {i} needs a title"
        st["id"] = f"US-{i}"
    story_ids = [st["id"] for st in raw]
    for r in d["requirements"]:
        r["kind"] = stories.kind(r.get("kind"))
    for st in raw:
        stories.normalize_story(st, req_ids, story_ids, criteria())


def _current(p: dict) -> str:
    out = []
    if p.get("stories"):
        out.append("CURRENT USER STORIES:\n" + all_stories(p))
    if p.get("requirements"):
        out.append("CURRENT REQUIREMENTS:\n" + all_reqs(p))
    return ("\n\n" + "\n\n".join(out) + "\n(improve them, keep what is good)") if out else ""


def keep_ids(items: list, prefix: str) -> None:
    """Keep the model's REQ-n / US-n ids when they are valid and unique; give the rest the next free ones."""
    seen: set[str] = set()
    for x in items:
        xid = str(x.get("id") or "")
        if re.fullmatch(rf"{prefix}-\d+", xid) and xid not in seen:
            seen.add(xid)
            x["id"] = xid
        else:
            x["id"] = ""
    for x in items:
        if not x["id"]:
            x["id"] = stories.next_id([{"id": i} for i in seen], prefix)
            seen.add(x["id"])


def validate_changes(d) -> None:
    assert isinstance(d, dict) and isinstance(d.get("requirements"), list) and isinstance(d.get("stories"), list), \
        "need 'requirements' and 'stories' lists"
    for i, r in enumerate(d["requirements"], 1):
        r["acceptance_criteria"] = normalize_criteria(r.get("acceptance_criteria"))
        assert r.get("title") and r["acceptance_criteria"], f"requirement {i} needs title and acceptance_criteria"
    for i, st in enumerate(d["stories"], 1):
        assert isinstance(st, dict) and st.get("title"), f"story {i} needs a title"
    keep_ids(d["requirements"], "REQ")
    keep_ids(d["stories"], "US")


class Realist(OneShot):
    name = "realist"
    skills = ("stories",)

    def skill_values(self) -> dict[str, str]:
        return {"criteria": ", ".join(criteria())}

    def write_stories(self) -> dict:
        """Requirements + user stories from the concept (and what exists so far):
        {"requirements", "stories", "questions", "concerns"}, validated. Not saved."""
        p = self.project
        user = (f"Project name: {p['name']}\n\nIdea:\n{p['description']}\n\n"
                f"PRODUCT CONCEPT:\n{concept_text(p.get('concept')) or '(none: work from the idea)'}")
        if p.get("answers"):
            user += ("\n\nDECIDED BY THE USER (answers to earlier questions: build them into the stories and "
                     f"requirements, and never ask these questions again):\n{p['answers']}")
        return self.ask(user + _current(p) + notes.context(self.pid), validate_stories)

    def fold_changes(self, requests: list[str]) -> dict:
        """The stories and requirements with the user's change requests folded in:
        {"requirements", "stories", "summary"}, validated. Not saved."""
        p = self.project
        user = (f"Project: {p['name']}\n{p['description']}\n\nCURRENT USER STORIES:\n{all_stories(p) or '(none)'}\n\n"
                f"CURRENT REQUIREMENTS:\n{all_reqs(p) or '(none)'}\n\nCHANGE REQUESTS FROM THE USER:\n"
                + "\n".join(f"- {t}" for t in requests))
        return self.ask(user, validate_changes, "story-changes")
