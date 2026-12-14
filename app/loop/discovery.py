"""Discovery and requirements: runs the Thinker (app/agents/thinker.py) and the Realist (app/agents/realist.py) and
saves what they write.

"Draft" writes a first concept when there is none, then user stories; "Refine" runs the Realist again after changes.
"""
from ..agents import roles
from ..agents.realist import Realist
from ..agents.thinker import Thinker
from ..core import config, store
from ..project import lifecycle, stories
from ..project.concept import is_empty, normalize_concept, unanswered
from ..project.requirements import fresh_req, set_requirements, set_stories
from . import analysis, runner


def think(pid: str) -> dict:
    """One-shot Thinker: a first product concept from the description, saved."""
    concept = roles.pick(pid, "thinker", Thinker)(pid).write_concept()
    p = store.load(pid)
    p["concept"] = concept
    lifecycle.set_stage(p, "discovery", "Thinker wrote the product concept", "thinker")
    store.save(p)
    store.emit(pid, "concept", f"Product concept: {concept['problem'][:300]}")
    return concept


def realize(pid: str) -> list[dict]:
    """Realist: requirements + user stories from the concept (and what exists so far), saved. Returns the stories."""
    data = roles.pick(pid, "realist", Realist)(pid).write_stories()
    p = store.load(pid)
    # The concept's open_questions is the one list of open questions: the Thinker sees it in chat and replaces it
    # with update_concept once they are answered. A separate list would stay open forever.
    concept = normalize_concept(p.get("concept"))
    # A model asks answered questions again: those never come back (concept.unanswered).
    asked = unanswered(stories.lines(data.get("questions")), p.get("answers"))
    concept["open_questions"] = unanswered(concept["open_questions"] + asked, p.get("answers"))
    p.update(requirements=[fresh_req(r) for r in data["requirements"]], stories=data["stories"], concept=concept,
             questions=[], concerns=stories.lines(data.get("concerns")))
    stories.evaluate(p, config.STORY_SCORING, config.STORY_MIN_CLARITY)
    lifecycle.set_stage(p, "requirements", f"Realist wrote {len(p['stories'])} user stories and "
                        f"{len(p['requirements'])} requirements", "realist")
    store.save(p)
    flagged = [st["id"] for st in p["stories"] if not st.get("ready")]
    summary = (f"**I wrote {len(p['stories'])} user stories and {len(p['requirements'])} requirements.**"
               + (f" Not ready yet: {', '.join(flagged)}." if flagged else ""))
    # app/chat/realist_review.py posts them to the chat, as @realist with the questions on a card
    store.emit(pid, "realist_questions", summary, questions=asked, concerns=p["concerns"])
    return p["stories"]


def draft(pid: str, stop_ev) -> None:
    """'Draft': the codebase analysis (existing code, once), Thinker (when there is no concept yet), then Realist."""
    analysis.ensure(pid, stop_ev)
    if is_empty(store.load(pid).get("concept")):
        runner.phase(pid, "requirements", "Thinker: writing the product concept")
        runner.step(pid, "thinker", "Thinker: writing the product concept")
        think(pid)
    runner.phase(pid, "requirements", "Realist: turning the concept into user stories")
    runner.step(pid, "realist", "Realist: turning the concept into user stories")
    sts = realize(pid)
    flagged = [st["id"] for st in sts if not st["ready"]]
    store.update(pid, status="draft", phase_detail="User stories drafted. Review, edit, then start the build.")
    store.emit(pid, "phase", f"Drafted {len(sts)} user stories"
               + (f" · needs clarification: {', '.join(flagged)}" if flagged else ""), status="draft")


def refine(pid: str, stop_ev) -> None:
    """'Refine': the Realist again over the current concept and stories."""
    runner.phase(pid, "requirements", "Realist: refining the user stories")
    runner.step(pid, "realist", "Realist: refining the user stories")
    reqs = realize(pid)
    store.update(pid, status="draft", phase_detail=f"{len(reqs)} user stories refined.")


def incomplete(p: dict) -> list[dict]:
    """Stories that do not pass the completeness gate (p comes from store.load, so it is evaluated)."""
    return [st for st in p.get("stories") or [] if not st.get("ready")]


def apply_changes(pid: str, requests: list[str]) -> str:
    """Realist folds the user's change requests into the stories and requirements. Unchanged requirements keep their
    acceptance tests (requirements.set_requirements). Returns the Realist's one-line summary."""
    data = roles.pick(pid, "realist", Realist)(pid).fold_changes(requests)
    keep = {"description": "", "verification": "automated", "priority": "must"}
    set_requirements(pid, [{**keep, **r} for r in data["requirements"]])
    set_stories(pid, data["stories"])
    return str(data.get("summary") or f"{len(requests)} change request(s) applied")[:300]
