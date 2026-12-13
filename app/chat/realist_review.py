"""The batch Realist's questions, asked in a chat (app/loop/discovery.py emits them; no LLM here).

After the Realist turned the concept into user stories, its questions and concerns are posted as a message from
@realist with the questions on a card. The chat is handed to @realist, so the user answers the card or skips it and
discusses the questions with @realist. The chat is the one the handover came from (the project's
`realist_session`), else the latest open requirements or @realist chat, else a new "Realist review" chat.

Answers given on the card are kept for the Realist's next run (project `answers`) and the answered questions leave
the concept's open questions.
"""
import time

from ..core import store
from ..project.concept import normalize_concept, plain_question, record_answers, unanswered
from . import implementation, questions

EVENT = "realist_questions"  # app/loop/discovery.py: store.emit(pid, EVENT, summary, questions=[...])
KEY = "realist_session"  # project field: the chat that handed the concept to the Realist
BY = "realist"  # card["by"]: a card of the batch Realist's questions
MODES = ("realist", "requirements")
TITLE = "Realist review"


def card_items(lines: list[str]) -> tuple[list[dict], list[str]]:
    """The questions that fit on a card (each keeps its line as `raw`) and the ones left over."""
    items: list[dict] = []
    rest: list[str] = []
    for line in lines:
        if len(items) >= questions.MAX_QUESTIONS:
            rest.append(line)
            continue
        try:
            q = questions.parse(line)[0]
        except ValueError:
            q = {"text": plain_question(line), "kind": "text", "options": []}
        items.append({**q, "id": f"q{len(items) + 1}", "raw": line})
    return items, rest


def message(summary: str, concerns: list[str], rest: list[str], card: bool = True) -> str:
    out = [summary]
    if concerns:
        out.append("**Concerns:**\n" + "\n".join(f"{i}. {c}" for i, c in enumerate(concerns, 1)))
    if rest:
        out.append("**Also open:**\n" + "\n".join(f"- {q}" for q in rest))
    out.append("Answer the questions on the card, or skip it and discuss them with me here." if card else
               "No open questions from me. Tell me if you want to discuss the concerns.")
    return "\n\n".join(out)


def _target(pid: str) -> dict:
    """The chat the questions go to (see the module doc), handed to @realist."""
    sid = store.load(pid).get(KEY)
    if sid:
        try:
            s = store.load_session(pid, sid)
            if not s.get("closed"):
                return s
        except (FileNotFoundError, ValueError):
            pass
    for row in store.list_sessions(pid):
        if row["mode"] in MODES and row["status"] != "done":
            return store.load_session(pid, row["id"])
    return store.create_session(pid, "realist", TITLE)


def post(pid: str, summary: str, lines: list[str], concerns: list[str]) -> str:
    """Post the Realist's results with its questions on a card. Returns the chat's id."""
    items, rest = card_items(lines)
    msg = {"role": "assistant", "content": message(summary, concerns, rest, card=bool(items)), "agent": BY}
    from . import sessions  # sessions imports this module's neighbours; imported when used
    with implementation.lock:
        s = _target(pid)
        if sessions.busy(s["id"]) == "running":  # its turn saves its own copy: the message goes after it, no card
            implementation._pending.setdefault(s["id"], []).append(msg)
        else:
            s = store.load_session(pid, s["id"])
            s["messages"].append(msg)
            s["mode"] = "realist"
            if items and not s.get("question"):
                s["question"] = {"items": items, "asked": round(time.time(), 1), "by": BY}
            s["needs_input"] = True
            store.save_session(pid, s)
    store.update(pid, **{KEY: s["id"]})
    store.emit(pid, "chat_done", "", session=s["id"])
    return s["id"]


def answered(pid: str, card: dict, given: dict[str, str] | None) -> None:
    """The user answered (or skipped: given None) a card: keep the Realist's answers for its next run."""
    if card.get("by") != BY or not given:
        return
    done = {q["raw"]: given[q["id"]] for q in card["items"] if given.get(q["id"]) and q.get("raw")}
    if not done:
        return
    p = store.load(pid)
    p["answers"] = record_answers(p.get("answers"), done)
    concept = normalize_concept(p.get("concept"))  # the Thinker may have listed it too, without the input kind
    concept["open_questions"] = unanswered(concept["open_questions"], p["answers"])
    p["concept"] = concept
    store.save(p)


def on_event(pid: str, ev: dict) -> None:
    """store listener: the Realist's questions after a run."""
    if ev.get("kind") == EVENT and (ev.get("questions") or ev.get("concerns")):
        post(pid, ev.get("text") or "", list(ev.get("questions") or []), list(ev.get("concerns") or []))


store.subscribe(on_event)
