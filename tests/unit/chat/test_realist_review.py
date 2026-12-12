import threading

import pytest

from app.agents import chat as chat_agent
from app.chat import realist_review as review
from app.chat import sessions as chat
from app.core import llm, store
from app.loop import discovery
from app.project.concept import normalize_concept

QUESTIONS = ["Floats too? [one: Integers only | Floats too]", "Which units?"]
STORY = {"title": "Add", "story": {"as_a": "user", "i_want": "to add", "so_that": "speed"}, "requirements": ["REQ-1"],
         "complexity": 2, "scores": {"clarity": 4}}


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("calc", "a calculator")["id"]
    store.update(pid, concept=normalize_concept({"problem": "Slow math", "open_questions": ["Floats too?"]}))
    return pid


@pytest.fixture
def realist(monkeypatch):
    def ask_json(system, user, validate, **kw):
        data = {"requirements": [{"title": "Adds", "acceptance_criteria": ["2+3 prints 5"]}],
                "stories": [dict(STORY)], "questions": list(QUESTIONS), "concerns": ["too vague"]}
        validate(data)
        return data
    monkeypatch.setattr(llm, "ask_json", ask_json)


def realist_chats(pid):
    return [store.load_session(pid, r["id"]) for r in store.list_sessions(pid)]


def test_the_realists_questions_open_a_review_chat_with_a_card(project, realist):
    discovery.draft(project, threading.Event())
    [s] = realist_chats(project)
    assert (s["mode"], s["title"]) == ("realist", review.TITLE) and store.load(project)[review.KEY] == s["id"]
    msg = s["messages"][-1]
    assert msg["agent"] == "realist" and "1 user stories and 1 requirements" in msg["content"]
    assert "too vague" in msg["content"] and "discuss them with me" in msg["content"]
    card = s["question"]
    assert card["by"] == review.BY and [(q["text"], q["kind"]) for q in card["items"]] == [
        ("Floats too?", "one"), ("Which units?", "text")]
    assert card["items"][0]["options"] == ["Integers only", "Floats too"]
    assert store.session_status(s) == "blocked"


def test_they_go_to_the_chat_that_handed_over_and_hand_it_to_the_realist(project, realist, monkeypatch):
    s = store.create_session(project, "requirements", "Idea")
    from app.loop import actions
    monkeypatch.setattr(actions, "refine_requirements", lambda pid: discovery.refine(pid, threading.Event()))
    assert chat_agent._run_realist(project, {"session": s["id"]}, "hand over", "thinker") == ""
    [s] = realist_chats(project)
    assert s["mode"] == "realist" and s["question"]["by"] == review.BY


def test_answers_are_kept_for_the_next_run_and_leave_the_open_questions(project, realist, monkeypatch):
    discovery.draft(project, threading.Event())
    [s] = realist_chats(project)
    monkeypatch.setattr(chat, "_enqueue", lambda pid, s, msgs: store.save_session(pid, s))
    chat.answer(project, s["id"], {"q1": "Floats too"})
    p = store.load(project)
    assert p["answers"] == "Q: Floats too?\nA: Floats too"
    assert p["concept"]["open_questions"] == ["Which units?"]
    assert store.load_session(project, s["id"])["question"] is None


def test_skipping_keeps_the_questions_open(project, realist, monkeypatch):
    discovery.draft(project, threading.Event())
    [s] = realist_chats(project)
    monkeypatch.setattr(chat, "_enqueue", lambda pid, s, msgs: store.save_session(pid, s))
    chat.answer(project, s["id"], None)
    # still open, each once: the Thinker's "Floats too?" and the Realist's copy with input kinds are one question
    assert store.load(project)["concept"]["open_questions"] == ["Floats too?", "Which units?"]
    assert not store.load(project).get("answers")


def test_more_questions_than_a_card_holds_are_listed_in_the_message():
    lines = [f"Question {n}?" for n in range(8)]
    items, rest = review.card_items(lines)
    assert len(items) == 6 and rest == lines[6:]
    assert "- Question 7?" in review.message("Done.", [], rest)


def test_no_questions_and_no_concerns_post_nothing(project):
    store.emit(project, review.EVENT, "Done.", questions=[], concerns=[])
    assert realist_chats(project) == []


def test_answered_questions_never_come_back(project, realist, monkeypatch):
    """The local model asked the six answered questions again after every rescore: the card came back each time."""
    discovery.draft(project, threading.Event())
    [s] = realist_chats(project)
    monkeypatch.setattr(chat, "_enqueue", lambda pid, s, msgs: store.save_session(pid, s))
    chat.answer(project, s["id"], {"q1": "Floats too", "q2": "metric"})
    discovery.refine(project, threading.Event())  # the Realist asks both again
    s = store.load_session(project, s["id"])
    assert s["question"] is None and "No open questions from me" in s["messages"][-1]["content"]
    assert store.load(project)["concept"]["open_questions"] == []


def test_a_question_answered_again_replaces_its_answer():
    from app.project.concept import answered, record_answers, unanswered
    text = record_answers("Feedback on the plan: smaller", {"Floats? [one: A | B]": "A"})
    text = record_answers(text, {"Floats?": "B", "Units?": "metric"})
    assert text.startswith("Feedback on the plan: smaller") and answered(text) == {"Floats?": "B", "Units?": "metric"}
    assert unanswered(["floats", "Which units?", "Colours?", "Colours?"], text) == ["Which units?", "Colours?"]
