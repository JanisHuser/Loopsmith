import threading

import pytest

from app.chat import sessions as chat
from app.core import store
from app.loop import actions
from app.agents import chat as chat_agent
from app.project.concept import normalize_concept
from app.loop import runner, workqueue


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("calc", "a calculator")["id"]


def test_thinker_has_the_handover_tool(project):
    names = [s["function"]["name"] for s in chat_agent.toolbox(project, "requirements").schemas]
    assert "hand_over_to_realist" in names and "update_concept" in names
    assert "hand_over_to_realist" in chat_agent.REQ_CHAT


def test_handover_needs_a_concept(project, monkeypatch):
    started = []
    monkeypatch.setattr(actions, "refine_requirements", lambda pid: started.append(pid))
    out = chat_agent.req_hooks(project)["hand_over_to_realist"]()
    assert out.startswith("error: there is no product concept") and started == []


def test_handover_starts_the_realist_and_is_logged(project, monkeypatch):
    started = []
    monkeypatch.setattr(actions, "refine_requirements", lambda pid: started.append(pid))
    store.update(project, concept=normalize_concept({"problem": "plot functions", "goals": "- a graph"}))
    out = chat_agent.req_hooks(project)["hand_over_to_realist"](note="user accepts the open questions")
    p = store.load(project)
    assert out.startswith("Handed over.") and started == [project]
    assert p["decisions"][-1]["by"] == "thinker" and "user accepts the open questions" in p["decisions"][-1]["text"]


def test_no_handover_while_a_job_runs(project, monkeypatch):
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    store.update(project, concept=normalize_concept({"problem": "p"}))
    assert chat_agent.req_hooks(project)["hand_over_to_realist"]().startswith("error: a job is already running")


def test_upsert_story_creates_a_linked_requirement_and_updates(project):
    hooks = chat_agent.req_hooks(project)
    out = hooks["upsert_story"](title="Plot", as_a="student", i_want="to plot f(x)", so_that="I see the curve",
                                acceptance_criteria="- typing x^2 draws a parabola\n- axes are labelled")
    p = store.load(project)
    st, r = p["stories"][0], p["requirements"][0]
    assert out.startswith("saved US-1 (requirements: REQ-1") and st["requirements"] == ["REQ-1"]
    assert r["acceptance_criteria"] == ["typing x^2 draws a parabola", "axes are labelled"] and r["stories"] == ["US-1"]
    hooks["upsert_requirement"](title="Fast", acceptance_criteria=["renders < 100 ms"], kind="non_functional")
    hooks["upsert_story"](id="US-1", requirements="REQ-1, REQ-2", edge_cases="- empty input")
    p = store.load(project)
    assert p["stories"][0]["requirements"] == ["REQ-1", "REQ-2"] and p["stories"][0]["edge_cases"] == ["empty input"]
    assert p["stories"][0]["story"]["as_a"] == "student"  # untouched fields stay
    assert p["requirements"][1]["kind"] == "non_functional"
    listing = hooks["list_requirements"]()
    assert "USER STORIES:\nUS-1 Plot: As a student" in listing and "REQ-2 [must, non-functional] Fast" in listing
    assert hooks["upsert_story"]().startswith("error: a new story needs a title")


def test_answered_questions_leave_the_concept(project):
    concept = normalize_concept({"problem": "p", "open_questions": "- floats?\n- units?"})
    store.update(project, concept=concept)
    update = chat_agent.req_hooks(project)["update_concept"]
    update(open_questions=["units?"], decisions=["floats: yes"])
    assert store.load(project)["concept"]["open_questions"] == ["units?"]
    update(open_questions=[])
    c = store.load(project)["concept"]
    assert c["open_questions"] == [] and c["decisions"] == ["floats: yes"] and c["problem"] == "p"
    update(problem="")  # an empty problem is ignored, not wiped
    assert store.load(project)["concept"]["problem"] == "p"


# --------------------------------------------------------------------------- waiting for the user
_REAL_TURN = chat._turn


def _send(project, monkeypatch, sid, text):
    """Send a message whose queued turn does nothing."""
    monkeypatch.setattr(chat, "_turn", lambda pid, sid, ev: None)
    chat.send(project, sid, text)
    assert workqueue.wait_idle(pid=project)


def _run_turn(project, monkeypatch, mode, calls, ok=True):
    """Run one chat turn whose 'model' only calls the given tools."""
    s = store.create_session(project, mode)
    _send(project, monkeypatch, s["id"], "hello")
    assert store.load_session(project, s["id"])["needs_input"] is True

    def fake_loop(pid, role, messages, toolbox, **kw):
        for name, args in calls:
            toolbox.execute(name, args)
        messages.append({"role": "assistant", "content": "ok"})
        return {"ok": ok, "result": "ok" if ok else "stopped"}
    monkeypatch.setattr(chat, "loop", fake_loop)
    monkeypatch.setattr(store, "git_commit", lambda *a, **k: None)
    _REAL_TURN(project, s["id"], threading.Event())
    return store.load_session(project, s["id"])


def _status(project, sid):
    return next(x["status"] for x in store.list_sessions(project) if x["id"] == sid)


def test_every_chat_mode_can_clear_waiting(project):
    for mode in chat.MODES:
        names = [s["function"]["name"] for s in chat_agent.toolbox(project, mode).schemas]
        assert {"mark_no_input_needed", "mark_input_needed"} <= set(names), mode


def test_a_turn_waits_for_the_user_by_default(project, monkeypatch):
    s = _run_turn(project, monkeypatch, "ask", [])
    assert s["needs_input"] is True and _status(project, s["id"]) == "waiting"


def test_mark_no_input_needed_clears_waiting(project, monkeypatch):
    s = _run_turn(project, monkeypatch, "ask", [("mark_no_input_needed", {"reason": "nothing open"})])
    assert _status(project, s["id"]) == "idle"
    assert store.list_projects()[0]["waiting"] == 0


def test_mark_input_needed_undoes_it(project, monkeypatch):
    s = _run_turn(project, monkeypatch, "ask", [("mark_no_input_needed", {}), ("mark_input_needed", {"question": "?"})])
    assert _status(project, s["id"]) == "waiting"


def test_a_stopped_turn_still_waits(project, monkeypatch):
    s = _run_turn(project, monkeypatch, "ask", [("mark_no_input_needed", {})], ok=False)
    assert _status(project, s["id"]) == "waiting"


def test_handover_clears_waiting_on_its_own(project, monkeypatch):
    monkeypatch.setattr(actions, "refine_requirements", lambda pid: None)
    chat_agent.req_hooks(project)["update_concept"](problem="add numbers")
    s = _run_turn(project, monkeypatch, "requirements", [("hand_over_to_realist", {})])
    assert _status(project, s["id"]) == "idle"


def test_a_new_message_waits_again(project, monkeypatch):
    s = _run_turn(project, monkeypatch, "ask", [("mark_no_input_needed", {})])
    _send(project, monkeypatch, s["id"], "one more thing")
    assert store.load_session(project, s["id"])["needs_input"] is True


def test_old_sessions_without_the_flag_still_wait():
    s = {"messages": [{"role": "user", "content": "hi"}]}
    assert store.session_status(s) == "waiting"
    assert store.session_status({**s, "needs_input": False}) == "idle"
    assert store.session_status({**s, "needs_input": False, "closed": True}) == "done"


def test_queued_and_running_turns_and_open_cards_have_their_own_status():
    s = {"messages": [{"role": "user", "content": "hi"}], "needs_input": True}
    assert store.session_status(s, "queued") == "queued" and store.session_status(s, "running") == "working"
    assert store.session_status({**s, "question": {"items": []}}) == "blocked"


# --------------------------------------------------------------------------- question cards
def _ask(project, monkeypatch, mode="requirements"):
    calls = [("ask_user", {"questions": "Floats? [one: Yes | No]\nWhich ops? [many: mul | div | pow]\nName? [text]",
                           "intro": "Two things first"})]
    return _run_turn(project, monkeypatch, mode, calls)


def test_ask_user_blocks_the_chat_with_a_card(project, monkeypatch):
    s = _ask(project, monkeypatch)
    items = s["question"]["items"]
    assert [q["kind"] for q in items] == ["one", "many", "text"] and items[1]["options"] == ["mul", "div", "pow"]
    assert items[0]["intro"] == "Two things first"
    assert _status(project, s["id"]) == "blocked" and store.list_projects()[0]["waiting"] == 1
    with pytest.raises(RuntimeError, match="answer or skip the card"):
        chat.send(project, s["id"], "hello again")
    other = store.create_session(project, "ask")  # only this chat is blocked
    _send(project, monkeypatch, other["id"], "hi")


def test_answering_the_card_unblocks_the_chat_and_reaches_the_model(project, monkeypatch):
    s = _ask(project, monkeypatch)
    seen = []
    monkeypatch.setattr(chat, "_turn", lambda pid, sid, ev: seen.append(store.load_session(pid, sid)))
    with pytest.raises(ValueError, match="at least one"):
        chat.answer(project, s["id"], {})
    chat.answer(project, s["id"], {"q1": "Yes", "q2": ["mul", "pow"], "q3": ""})
    assert workqueue.wait_idle(pid=project)
    last = seen[0]["messages"][-1]
    assert seen[0]["question"] is None and last["role"] == "user"
    assert "Floats?\n   → Yes" in last["content"] and "→ mul, pow" in last["content"]
    assert "→ (no answer)" in last["content"]
    assert last["answers"]["given"]["q2"] == "mul, pow"
    with pytest.raises(RuntimeError, match="no open questions"):
        chat.answer(project, s["id"], {"q1": "No"})


def test_a_skipped_card_tells_the_model(project, monkeypatch):
    s = _ask(project, monkeypatch)
    monkeypatch.setattr(chat, "_turn", lambda pid, sid, ev: None)
    chat.answer(project, s["id"], None)
    assert workqueue.wait_idle(pid=project)
    last = store.load_session(project, s["id"])["messages"][-1]
    assert last["answers"]["skipped"] and "rather not answer" in last["content"]


def test_a_bad_card_goes_back_to_the_model(project):
    turn: dict = {}
    tb = chat_agent.toolbox(project, "ask", turn)
    out, done = tb.execute("ask_user", {"questions": "Pick one [one: only]"})
    assert out.startswith("error: question 1") and not done and "question" not in turn
    out, done = tb.execute("ask_user", {"questions": "Pick one [one: a | b]"})
    assert done and turn["question"][0]["options"] == ["a", "b"]


def test_card_answers_stay_out_of_the_model_messages(project, monkeypatch):
    s = _ask(project, monkeypatch)
    monkeypatch.setattr(chat, "_turn", lambda pid, sid, ev: None)
    chat.answer(project, s["id"], {"q1": "No"})
    assert workqueue.wait_idle(pid=project)
    sent = []

    def fake_loop(pid, role, messages, toolbox, **kw):
        sent.extend(messages)
        messages.append({"role": "assistant", "content": "thanks"})
        return {"ok": True, "result": "thanks"}
    monkeypatch.setattr(chat, "loop", fake_loop)
    monkeypatch.setattr(store, "git_commit", lambda *a, **k: None)
    _REAL_TURN(project, s["id"], threading.Event())
    assert not any("answers" in m for m in sent)
    stored = store.load_session(project, s["id"])["messages"]
    assert stored[-2]["answers"]["given"]["q1"] == "No" and stored[-1]["content"] == "thanks"
