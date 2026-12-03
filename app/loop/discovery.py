"""Discovery and requirements: the Thinker's product concept and the Realist's user stories.

Thinker  – works out what the user actually wants: problem, goals, functionality, constraints, open questions and
           the decisions the user approved. Interactive in the requirements chat (update_concept tool); "Draft"
           writes a first concept from the description when there is none.
Realist  – challenges the concept and turns it into requirements (verifiable) and user stories (planning) linked
           to them, with scores (see app/stories.py); what it cannot resolve goes back as questions. Re-run it with
           "Refine" after changes.
"""
from ..core import config, llm, store
from ..project import lifecycle, notes, stories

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
and turn it into REQUIREMENTS (what the system must do or be; each one verifiable) and USER STORIES (value for a
user, the units sprints are planned in). Be critical: drop or flag unrealistic, ambiguous or unnecessary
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
        stories.normalize_story(st, req_ids, story_ids, _criteria())


def think(pid: str) -> dict:
    """One-shot Thinker: a first product concept from the description."""
    p = store.load(pid)
    user = f"Project name: {p['name']}\n\nIdea:\n{p['description']}"
    if p.get("answers"):
        user += f"\n\nAnswers to earlier questions / extra details:\n{p['answers']}"
    user += notes.context(pid)
    concept = normalize_concept(llm.ask_json(THINKER_SYSTEM, user, lambda d: None,
                                             meter={"pid": pid, "role": "thinker"}))
    p = store.load(pid)
    p["concept"] = concept
    lifecycle.set_stage(p, "discovery", "Thinker wrote the product concept", "thinker")
    store.save(p)
    store.emit(pid, "concept", f"Product concept: {concept['problem'][:300]}")
    return concept


def _current(p: dict) -> str:
    from .pipeline import _all_reqs
    out = []
    if p.get("stories"):
        out.append("CURRENT USER STORIES:\n" + "\n\n".join(stories.brief(st) for st in p["stories"]))
    if p.get("requirements"):
        out.append("CURRENT REQUIREMENTS:\n" + _all_reqs(p))
    return ("\n\n" + "\n\n".join(out) + "\n(improve them, keep what is good)") if out else ""


def realize(pid: str) -> list[dict]:
    """Realist: requirements + user stories from the concept (and what exists so far). Returns the stories."""
    from .pipeline import _fresh_req
    p = store.load(pid)
    crit = ", ".join(_criteria())
    user = (f"Project name: {p['name']}\n\nIdea:\n{p['description']}\n\n"
            f"PRODUCT CONCEPT:\n{concept_text(p.get('concept')) or '(none: work from the idea)'}")
    if p.get("answers"):
        user += f"\n\nAnswers to earlier questions:\n{p['answers']}"
    user += _current(p) + notes.context(pid)
    data = llm.ask_json(REALIST_SYSTEM.replace("{criteria}", crit),
                        user, _validate_stories, meter={"pid": pid, "role": "realist"})
    p = store.load(pid)
    # The concept's open_questions is the one list of open questions: the Thinker sees it in chat and replaces it
    # with update_concept once they are answered. A separate list would stay open forever.
    concept = normalize_concept(p.get("concept"))
    concept["open_questions"] = list(dict.fromkeys(concept["open_questions"] + stories.lines(data.get("questions"))))
    p.update(requirements=[_fresh_req(r) for r in data["requirements"]], stories=data["stories"], concept=concept,
             questions=[], concerns=stories.lines(data.get("concerns")))
    stories.evaluate(p, config.STORY_SCORING, config.STORY_MIN_CLARITY)
    lifecycle.set_stage(p, "requirements", f"Realist wrote {len(p['stories'])} user stories and "
                        f"{len(p['requirements'])} requirements", "realist")
    store.save(p)
    return p["stories"]


def draft(pid: str, stop_ev) -> None:
    """'Draft': Thinker (when there is no concept yet), then Realist."""
    from .pipeline import _phase, _step
    if not any(normalize_concept(store.load(pid).get("concept")).values()):
        _phase(pid, "requirements", "Thinker: writing the product concept")
        _step(pid, "thinker", "Thinker: writing the product concept")
        think(pid)
    _phase(pid, "requirements", "Realist: turning the concept into user stories")
    _step(pid, "realist", "Realist: turning the concept into user stories")
    sts = realize(pid)
    flagged = [st["id"] for st in sts if not st["ready"]]
    store.update(pid, status="draft", phase_detail="User stories drafted. Review, edit, then start the build.")
    store.emit(pid, "phase", f"Drafted {len(sts)} user stories"
               + (f" · needs clarification: {', '.join(flagged)}" if flagged else ""), status="draft")


def incomplete(p: dict) -> list[dict]:
    """Stories that do not pass the completeness gate (p comes from store.load, so it is evaluated)."""
    return [st for st in p.get("stories") or [] if not st.get("ready")]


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


def _keep_ids(items: list, prefix: str) -> None:
    """Keep the model's REQ-n / US-n ids when they are valid and unique; give the rest the next free ones."""
    import re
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


def _validate_changes(d):
    from .pipeline import normalize_criteria
    assert isinstance(d, dict) and isinstance(d.get("requirements"), list) and isinstance(d.get("stories"), list), \
        "need 'requirements' and 'stories' lists"
    for i, r in enumerate(d["requirements"], 1):
        r["acceptance_criteria"] = normalize_criteria(r.get("acceptance_criteria"))
        assert r.get("title") and r["acceptance_criteria"], f"requirement {i} needs title and acceptance_criteria"
    for i, st in enumerate(d["stories"], 1):
        assert isinstance(st, dict) and st.get("title"), f"story {i} needs a title"
    _keep_ids(d["requirements"], "REQ")
    _keep_ids(d["stories"], "US")


def apply_changes(pid: str, requests: list[str]) -> str:
    """Realist folds the user's change requests into the stories and requirements. Unchanged requirements keep their
    acceptance tests (pipeline.set_requirements). Returns the Realist's one-line summary."""
    from .pipeline import _all_reqs, _all_stories, set_requirements, set_stories
    p = store.load(pid)
    user = (f"Project: {p['name']}\n{p['description']}\n\nCURRENT USER STORIES:\n{_all_stories(p) or '(none)'}\n\n"
            f"CURRENT REQUIREMENTS:\n{_all_reqs(p) or '(none)'}\n\nCHANGE REQUESTS FROM THE USER:\n"
            + "\n".join(f"- {t}" for t in requests))
    data = llm.ask_json(CHANGE_SYSTEM.replace("{criteria}", ", ".join(_criteria())), user, _validate_changes,
                        meter={"pid": pid, "role": "realist"})
    keep = {"description": "", "verification": "automated", "priority": "must"}
    set_requirements(pid, [{**keep, **r} for r in data["requirements"]])
    set_stories(pid, data["stories"])
    return str(data.get("summary") or f"{len(requests)} change request(s) applied")[:300]
