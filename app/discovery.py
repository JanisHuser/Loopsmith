"""Discovery and requirements: the Thinker's product concept and the Realist's user stories.

Thinker  – works out what the user actually wants: problem, goals, functionality, constraints, open questions and
           the decisions the user approved. Interactive in the requirements chat (update_concept tool); "Draft"
           writes a first concept from the description when there is none.
Realist  – challenges the concept and turns it into implementable user stories (see app/stories.py) with
           scores; what it cannot resolve goes back as questions. Re-run it with "Refine" after changes.
"""
from . import config, lifecycle, llm, store, stories

CONCEPT_KEYS = ("problem", "goals", "functionality", "constraints", "open_questions", "decisions")

THINKER_SYSTEM = """You are the Thinker: product discovery. Work out what the user actually wants to achieve before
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

REALIST_SYSTEM = """You are the Realist: requirements engineering and critical analysis. Take the product concept
and turn it into implementable user stories. Be critical: drop or flag unrealistic, ambiguous or unnecessary
functionality, find edge cases and failure scenarios, and ask instead of guessing.

Every user story has:
- title; story {"as_a","i_want","so_that"}; description (one or two sentences)
- acceptance_criteria: concrete and observable (commands, outputs, exit codes, HTTP responses, files)
- functional and non_functional requirements (non_functional may be empty); edge_cases
- depends_on: ids of stories it needs (stories are REQ-1, REQ-2, ... in the order of your list)
- verification: "automated" when a script can check it, "review" only for judgement calls
- priority: must | should | could; complexity: story points 1, 2, 3, 5, 8 or 13
- scores 1-5 for: {criteria}  (clarity = how complete and unambiguous the story is; complexity and risk: 5 = hard)
- dod: story-specific Definition of Done items (may be empty; a global one applies)
Keep stories small and independent. Keep what is good in existing stories and their ids' order.
Reply with ONLY JSON: {"requirements":[{"title":"...","story":{"as_a":"...","i_want":"...","so_that":"..."},
"description":"...","acceptance_criteria":["..."],"functional":["..."],"non_functional":[],"edge_cases":["..."],
"depends_on":[],"verification":"automated","priority":"must","complexity":3,"scores":{"clarity":4},"dod":[]}],
"questions":["what the user must clarify"],"concerns":["unrealistic or risky parts of the concept"]}"""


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


def _criteria() -> list[str]:
    return list(stories.weights(config.STORY_SCORING)) or ["clarity"]


def _validate_stories(d):
    from .pipeline import _validate_reqs  # title, acceptance criteria, ids, verification, priority
    _validate_reqs(d)
    ids = [r["id"] for r in d["requirements"]]
    for r in d["requirements"]:
        stories.normalize(r, ids, _criteria())


def think(pid: str) -> dict:
    """One-shot Thinker: a first product concept from the description."""
    p = store.load(pid)
    user = f"Project name: {p['name']}\n\nIdea:\n{p['description']}"
    if p.get("answers"):
        user += f"\n\nAnswers to earlier questions / extra details:\n{p['answers']}"
    user += store.knowledge_context(pid)
    concept = normalize_concept(llm.ask_json(THINKER_SYSTEM, user, lambda d: None,
                                             meter={"pid": pid, "role": "thinker"}))
    p = store.load(pid)
    p["concept"] = concept
    lifecycle.set_stage(p, "discovery", "Thinker wrote the product concept", "thinker")
    store.save(p)
    store.emit(pid, "concept", f"Product concept: {concept['problem'][:300]}")
    return concept


def realize(pid: str) -> list[dict]:
    """Realist: user stories from the concept (and the stories so far). Returns the new requirement list."""
    from .pipeline import _all_reqs, _fresh_req
    p = store.load(pid)
    crit = ", ".join(_criteria())
    user = (f"Project name: {p['name']}\n\nIdea:\n{p['description']}\n\n"
            f"PRODUCT CONCEPT:\n{concept_text(p.get('concept')) or '(none: work from the idea)'}")
    if p.get("answers"):
        user += f"\n\nAnswers to earlier questions:\n{p['answers']}"
    if p.get("requirements"):
        user += "\n\nCURRENT STORIES (improve them, keep what is good):\n" + _all_reqs(p)
    user += store.knowledge_context(pid)
    data = llm.ask_json(REALIST_SYSTEM.replace("{criteria}", crit),
                        user, _validate_stories, meter={"pid": pid, "role": "realist"})
    reqs = [_fresh_req(r) for r in data["requirements"]]
    stories.evaluate(reqs, config.STORY_SCORING, config.STORY_MIN_CLARITY)
    concept = normalize_concept(p.get("concept"))
    questions = list(dict.fromkeys(stories.lines(data.get("questions")) + concept["open_questions"]))
    p = store.load(pid)
    p.update(requirements=reqs, questions=questions, concerns=stories.lines(data.get("concerns")))
    lifecycle.set_stage(p, "requirements", f"Realist wrote {len(reqs)} user stories", "realist")
    store.save(p)
    return reqs


def draft(pid: str, stop_ev) -> None:
    """'Draft': Thinker (when there is no concept yet), then Realist."""
    from .pipeline import _phase, _step
    if not any(normalize_concept(store.load(pid).get("concept")).values()):
        _phase(pid, "requirements", "Thinker: writing the product concept")
        _step(pid, "thinker", "Thinker: writing the product concept")
        think(pid)
    _phase(pid, "requirements", "Realist: turning the concept into user stories")
    _step(pid, "realist", "Realist: turning the concept into user stories")
    reqs = realize(pid)
    flagged = [r["id"] for r in reqs if not r["ready"]]
    store.update(pid, status="draft", phase_detail="User stories drafted. Review, edit, then start the build.")
    store.emit(pid, "phase", f"Drafted {len(reqs)} user stories"
               + (f" · needs clarification: {', '.join(flagged)}" if flagged else ""), status="draft")


def incomplete(p: dict) -> list[dict]:
    reqs = [dict(r) for r in p["requirements"]]
    stories.evaluate(reqs, config.STORY_SCORING, config.STORY_MIN_CLARITY)
    return [r for r in reqs if not r["ready"]]
