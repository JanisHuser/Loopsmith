"""The Realist: requirements engineering and critical analysis.

Challenges the product concept and turns it into requirements (verifiable) and user stories (planning) linked to
them, with scores (see app/project/stories.py); what it cannot resolve goes back as questions. It also folds change
requests the user queues while the loop runs into the stories and requirements. Its replies are validated here and
returned; app/loop/discovery.py saves them.
"""
import re

from ..core import config, llm, store
from ..project import notes, stories
from ..project.concept import concept_text
from ..project.requirements import normalize_criteria, validate_reqs
from .briefs import all_reqs, all_stories

SYSTEM = """You are the Realist: requirements engineering and critical analysis. Take the product concept
and turn it into REQUIREMENTS (what the system must do or be; each one verifiable) and USER STORIES (value for a
user, the units features are planned in). Be critical: drop or flag unrealistic, ambiguous or unnecessary
functionality, find edge cases and failure scenarios, and ask instead of guessing.

Requirements (numbered REQ-1, REQ-2, ... in the order of your list):
- title; kind: "functional" (behaviour) or "non_functional" (performance, security, usability, compatibility, ...)
- description (one or two sentences); acceptance_criteria: concrete and observable (commands, outputs, exit
  codes, HTTP responses, files, measured limits). Each requirement is checked by one automated test or a reviewer.
- verification: "automated" when a script can check it, "review" only for judgement calls
- priority: must | should | could
User stories (numbered US-1, US-2, ... in the order of your list):
- title; story {"as_a","i_want","so_that"}; description
- requirements: ids of the requirements this story delivers (a requirement may serve several stories; a
  non-functional requirement usually serves many)
- edge_cases; depends_on: ids of stories it needs; priority; complexity: story points 1, 2, 3, 5, 8 or 13
- scores 1-5 for: {criteria}  (clarity = how complete and unambiguous the story is; complexity and risk: 5 = hard)
- dod: story-specific Definition of Done items (may be empty; a global one applies)
Every functional requirement belongs to at least one story. Keep stories small and independent, requirements
atomic. Keep what is good in the current stories and requirements and their order.
Reply with ONLY JSON:
{"requirements":[{"title":"...","kind":"functional","description":"...","acceptance_criteria":["..."],
  "verification":"automated","priority":"must"}],
 "stories":[{"title":"...","story":{"as_a":"...","i_want":"...","so_that":"..."},"description":"...",
  "requirements":["REQ-1"],"edge_cases":["..."],"depends_on":[],"priority":"must","complexity":3,
  "scores":{"clarity":4},"dod":[]}],
 "questions":["what the user must clarify [one: Option A | Option B]"],
 "concerns":["unrealistic or risky parts of the concept"]}
Questions go to the user in the chat as a card: write each with its input kind, [one: A | B] when they pick one
option, [many: A | B | C] when several can apply, [text] for a free answer; offer concrete options whenever you
can. Ask only what you cannot decide from the concept, at most 6, the most important first."""

CHANGE_SYSTEM = """You are the Realist. The user requested changes while the software is being built. Update the
user stories and requirements so they include the changes, as precisely as possible:
- Keep the id of everything that stays. Leave its text exactly unchanged when the change does not touch it: changed
  requirement text means its acceptance test is rewritten.
- Change what the request changes; add new requirements and stories with new ids (the next free REQ-n / US-n);
  drop only what the request removes. Keep links between stories and requirements consistent.
- Same fields as always: requirements {id,title,kind,description,acceptance_criteria,verification,priority};
  stories {id,title,story{as_a,i_want,so_that},description,requirements,edge_cases,depends_on,priority,complexity,
  scores{{criteria}},dod}.
Reply with ONLY JSON: {"requirements":[...all of them...],"stories":[...all of them...],
 "summary":"one sentence: what changed"}"""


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


def write_stories(pid: str) -> dict:
    """Requirements + user stories from the concept (and what exists so far):
    {"requirements", "stories", "questions", "concerns"}, validated. Not saved."""
    p = store.load(pid)
    user = (f"Project name: {p['name']}\n\nIdea:\n{p['description']}\n\n"
            f"PRODUCT CONCEPT:\n{concept_text(p.get('concept')) or '(none: work from the idea)'}")
    if p.get("answers"):
        user += ("\n\nDECIDED BY THE USER (answers to earlier questions: build them into the stories and "
                 f"requirements, and never ask these questions again):\n{p['answers']}")
    user += _current(p) + notes.context(pid)
    return llm.ask_json(SYSTEM.replace("{criteria}", ", ".join(criteria())), user, validate_stories,
                        meter={"pid": pid, "role": "realist"})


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


def fold_changes(pid: str, requests: list[str]) -> dict:
    """The stories and requirements with the user's change requests folded in:
    {"requirements", "stories", "summary"}, validated. Not saved."""
    p = store.load(pid)
    user = (f"Project: {p['name']}\n{p['description']}\n\nCURRENT USER STORIES:\n{all_stories(p) or '(none)'}\n\n"
            f"CURRENT REQUIREMENTS:\n{all_reqs(p) or '(none)'}\n\nCHANGE REQUESTS FROM THE USER:\n"
            + "\n".join(f"- {t}" for t in requests))
    return llm.ask_json(CHANGE_SYSTEM.replace("{criteria}", ", ".join(criteria())), user, validate_changes,
                        meter={"pid": pid, "role": "realist"})
