import subprocess
import threading
import time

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
    names = [s["function"]["name"] for s in chat_agent.CHATS["requirements"](project).toolbox.schemas]
    assert "hand_over_to_realist" in names and "update_concept" in names
    assert "hand_over_to_realist" in chat_agent.CHATS["requirements"](project).system()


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


def test_thinker_sees_the_realists_concerns(project):
    store.update(project, concerns=["Integer-only input may surprise users", "No limit on input size"])
    ctx = chat_agent.context(store.load(project))
    assert "REALIST'S CONCERNS:\n1. Integer-only input may surprise users\n2. No limit on input size" in ctx
    names = [s["function"]["name"] for s in chat_agent.CHATS["requirements"](project).toolbox.schemas]
    assert "resolve_concern" in names and "resolve_concern" in chat_agent.CHATS["requirements"](project).system()


def test_resolve_concern_records_the_decision_and_removes_it(project):
    store.update(project, concerns=["Integer-only input may surprise users", "No limit on input size"],
                 concept=normalize_concept({"problem": "add numbers"}))
    out = chat_agent.req_hooks(project)["resolve_concern"](number=1, resolution="Floats print a clear error")
    p = store.load(project)
    assert p["concerns"] == ["No limit on input size"]
    assert p["concept"]["decisions"][-1].startswith("Floats print a clear error")
    assert "Integer-only input may surprise users" in p["concept"]["decisions"][-1]
    assert p["decisions"][-1]["by"] == "thinker" and "Concern resolved" in p["decisions"][-1]["text"]
    assert "Concerns left: 1" in out and "1. No limit on input size" in out


def test_resolve_concern_rejects_bad_input(project):
    store.update(project, concerns=["c"])
    resolve = chat_agent.req_hooks(project)["resolve_concern"]
    assert resolve(number=2, resolution="x").startswith("error: no concern 2")
    assert resolve(number="abc", resolution="x").startswith("error: no concern")
    assert resolve(number=1, resolution=" ").startswith("error: give the resolution")
    assert store.load(project)["concerns"] == ["c"]


def test_realist_is_a_chat_agent(project):
    assert chat_agent.addressed("@realist is US-2 testable?") == "realist" and "realist" in chat.MODES
    realist = chat_agent.CHATS["realist"](project)
    assert "you are @realist" in realist.system() and "@thinker (" in realist.system()
    # the batch Realist's prompt marker: the mock model and the chat must not mix them up
    assert "You are the Realist" not in realist.system()
    names = {s["function"]["name"] for s in realist.toolbox.schemas}
    assert {"list_requirements", "upsert_story", "upsert_requirement", "raise_concern", "resolve_concern",
            "rescore_stories", "ask_user"} <= names
    assert not names & {"update_concept", "hand_over_to_realist", "write_file", "run_command"}


def test_realist_raises_and_resolves_concerns(project):
    hooks = chat_agent.req_hooks(project, by="realist")
    assert hooks["raise_concern"](concern="  Division by zero   is not covered ") == "raised as concern 1"
    assert hooks["raise_concern"](concern="Division by zero is not covered") == "already listed as concern 1"
    assert hooks["raise_concern"](concern=" ").startswith("error")
    assert store.load(project)["concerns"] == ["Division by zero is not covered"]
    hooks["resolve_concern"](number=1, resolution="Print an error and exit 2")
    p = store.load(project)
    assert p["concerns"] == [] and p["decisions"][-1]["by"] == "realist"


def test_rescore_stories_runs_the_realist(project, monkeypatch):
    started = []
    monkeypatch.setattr(actions, "refine_requirements", lambda pid: started.append(pid))
    turn = {"needs_input": True}
    rescore = chat_agent.req_hooks(project, turn, by="realist")["rescore_stories"]
    assert rescore().startswith("error: there is no product concept") and started == []
    store.update(project, concept=normalize_concept({"problem": "add numbers"}))
    assert rescore(note="user agreed").startswith("Started.") and started == [project]
    p = store.load(project)
    assert p["decisions"][-1]["by"] == "realist" and "user agreed" in p["decisions"][-1]["text"]
    assert turn["needs_input"] is False


def test_a_realist_message_while_the_loop_runs_becomes_a_change_request(project, turns, monkeypatch):
    from app.loop import changes
    started, _ = turns
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    s = store.create_session(project, "ask")
    r = chat.send(project, s["id"], "@realist split US-1")
    assert r["reason"] == "change" and [c["text"] for c in changes.pending(project)] == ["@realist split US-1"]
    assert started == []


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
_REAL_COMMIT = store.git_commit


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
        names = [s["function"]["name"] for s in chat_agent.CHATS[mode](project).toolbox.schemas]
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


# --------------------------------------------------------------------------- queue while busy or while the loop runs
@pytest.fixture
def turns(monkeypatch):
    """Turns that hold their worker until released: records each turn's session and its user messages."""
    started: list[tuple[str, list[str]]] = []
    gate = threading.Event()

    def fake_turn(pid, sid, ev):
        started.append((sid, _users(pid, sid)))
        gate.wait(5)
    monkeypatch.setattr(chat, "_turn", fake_turn)
    monkeypatch.setattr(store, "emit", lambda *a, **k: None)
    yield started, gate
    gate.set()
    workqueue.wait_idle()


def _users(project, sid):
    return [m["content"] for m in store.load_session(project, sid)["messages"] if m["role"] == "user"]


def _until(cond, timeout=5.0):
    end = time.time() + timeout
    while not cond():
        assert time.time() < end, "timed out"
        time.sleep(0.01)


def test_a_message_while_answering_is_queued_and_sent_after_the_turn(project, turns):
    started, gate = turns
    s = store.create_session(project, "ask")
    assert chat.send(project, s["id"], "first") == {"queued": False}
    _until(lambda: chat.busy(s["id"]) == "running")
    r = chat.send(project, s["id"], "second")
    assert r["queued"] and r["reason"] == "busy"
    assert _users(project, s["id"]) == ["first"]
    assert [q["text"] for q in store.load_session(project, s["id"])["queue"]] == ["second"]
    assert not chat.drain(project, s["id"])  # still answering
    gate.set()  # the turn ends: the queue item's on_done sends what waited
    assert workqueue.wait_idle(pid=project)
    assert [x[0] for x in started] == [s["id"], s["id"]] and started[1][1] == ["first", "second"]
    assert store.load_session(project, s["id"])["queue"] == []


def test_messages_written_meanwhile_go_out_as_one_turn(project, turns):
    started, gate = turns
    s = store.create_session(project, "build")
    chat.send(project, s["id"], "zero")
    _until(lambda: chat.busy(s["id"]) == "running")
    chat.send(project, s["id"], "one")
    chat.send(project, s["id"], "two")
    gate.set()
    assert workqueue.wait_idle(pid=project)
    assert len(started) == 2 and started[1][1] == ["zero", "one", "two"]


def test_old_queue_entries_are_sent_when_the_project_drains(project, turns):
    started, gate = turns
    gate.set()
    s = store.create_session(project, "ask")
    saved = store.load_session(project, s["id"])  # waiting from before a restart (or an older version)
    saved["queue"] = [{"id": "x1", "text": "how is it going?", "created": 1.0, "reason": "loop"}]
    store.save_session(project, saved)
    assert next(x for x in store.list_sessions(project) if x["id"] == s["id"])["queued"] == 1
    chat.drain_project(project)
    assert workqueue.wait_idle(pid=project)
    assert started == [(s["id"], ["how is it going?"])]


def test_the_implementation_chat_talks_while_the_loop_runs(project, turns, monkeypatch):
    started, gate = turns
    gate.set()
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    s = store.create_session(project, "implementation")
    assert chat.send(project, s["id"], "status?") == {"queued": False}
    assert workqueue.wait_idle(pid=project) and [x[0] for x in started] == [s["id"]]


def test_a_requirements_message_while_the_loop_runs_becomes_a_change_request(project, turns, monkeypatch):
    from app.loop import changes
    started, _ = turns
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    s = store.create_session(project, "requirements")
    r = chat.send(project, s["id"], "also support sin and cos")
    assert r == {"queued": True, "reason": "change", "change": "CR-1"}
    assert [c["text"] for c in changes.pending(project)] == ["also support sin and cos"]
    saved = store.load_session(project, s["id"])
    assert saved["messages"][-1]["role"] == "assistant" and "CR-1" in saved["messages"][-1]["content"]
    assert saved["needs_input"] is False and started == []


def test_requirements_written_while_answering_become_change_requests_if_the_loop_started(project, turns, monkeypatch):
    from app.loop import changes
    started, gate = turns
    running = {"on": False}
    monkeypatch.setattr(runner, "is_running", lambda pid: running["on"])
    s = store.create_session(project, "requirements")
    chat.send(project, s["id"], "build a calculator")
    _until(lambda: chat.busy(s["id"]) == "running")
    assert chat.send(project, s["id"], "with a dark theme")["reason"] == "busy"
    running["on"] = True  # the Thinker handed over and the loop started
    gate.set()
    assert workqueue.wait_idle(pid=project)
    assert len(started) == 1 and [c["text"] for c in changes.pending(project)] == ["with a dark theme"]
    assert store.load_session(project, s["id"])["queue"] == []


def test_a_queued_message_can_be_cancelled(project, turns):
    s = store.create_session(project, "ask")
    chat.send(project, s["id"], "first")
    _until(lambda: chat.busy(s["id"]) == "running")
    qid = chat.send(project, s["id"], "never mind")["id"]
    chat.cancel_queued(project, s["id"], qid)
    assert store.load_session(project, s["id"])["queue"] == []
    with pytest.raises(ValueError):
        chat.cancel_queued(project, s["id"], qid)


def test_an_empty_message_is_refused(project, turns):
    s = store.create_session(project, "ask")
    with pytest.raises(ValueError):
        chat.send(project, s["id"], "   ")


def test_a_turn_keeps_what_was_queued_while_it_ran(project, monkeypatch):
    s = store.create_session(project, "ask")
    _send(project, monkeypatch, s["id"], "first")
    monkeypatch.setattr(store, "git_commit", lambda *a, **k: None)
    saved = store.load_session(project, s["id"])

    def fake_loop(pid, role, messages, toolbox, **kw):
        cur = store.load_session(project, s["id"])  # what send() writes while the turn runs
        cur["queue"] = [{"id": "q1", "text": "written meanwhile", "created": 1.0, "reason": "busy"}]
        store.save_session(project, cur)
        messages.append({"role": "assistant", "content": "answer"})
        kw["on_step"]()
        return {"ok": True, "result": "ok"}
    monkeypatch.setattr(chat, "loop", fake_loop)
    _REAL_TURN(project, saved["id"], threading.Event())
    after = store.load_session(project, s["id"])
    assert [q["text"] for q in after["queue"]] == ["written meanwhile"]  # not lost under the turn's save
    assert after["messages"][-1]["content"] == "answer"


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
    r = chat.send(project, s["id"], "hello again")  # waits for the answers instead of starting a turn
    assert r["queued"] and r["reason"] == "question" and not chat.busy(s["id"])
    assert _status(project, s["id"]) == "blocked"
    other = store.create_session(project, "ask")  # only this chat is blocked
    _send(project, monkeypatch, other["id"], "hi")


def test_answering_the_card_unblocks_the_chat_and_reaches_the_model(project, monkeypatch):
    s = _ask(project, monkeypatch)
    chat.send(project, s["id"], "and keep it small")  # typed while the card is open: goes with the answers
    seen = []
    monkeypatch.setattr(chat, "_turn", lambda pid, sid, ev: seen.append(store.load_session(pid, sid)))
    with pytest.raises(ValueError, match="at least one"):
        chat.answer(project, s["id"], {})
    chat.answer(project, s["id"], {"q1": "Yes", "q2": ["mul", "pow"], "q3": ""})
    assert workqueue.wait_idle(pid=project)
    assert len(seen) == 1 and seen[0]["question"] is None and seen[0]["queue"] == []
    card, extra = seen[0]["messages"][-2:]
    assert card["role"] == "user" and extra == {"role": "user", "content": "and keep it small"}
    assert "Floats?\n   → Yes" in card["content"] and "→ mul, pow" in card["content"]
    assert "→ (no answer)" in card["content"]
    assert card["answers"]["given"]["q2"] == "mul, pow"
    with pytest.raises(RuntimeError, match="no open questions"):
        chat.answer(project, s["id"], {"q1": "No"})


# --------------------------------------------------------------------------- deleting a chat
def _git_log(project):
    return subprocess.run(["git", "log", "--all", "--format=%s", "--name-only"], cwd=store.workspace(project),
                          capture_output=True, text=True).stdout


def test_deleting_a_chat_removes_it_everywhere(project, monkeypatch):
    from app.core import livecalls, usage
    monkeypatch.setattr(usage, "PROJECTS_DIR", store.PROJECTS_DIR)
    s = _run_turn(project, monkeypatch, "ask", [])
    sid = s["id"]
    _REAL_COMMIT(project, f"session ask: {s['title'][:50]}")  # the subject a turn commits with: the title
    store.emit(project, "chat_done", "secret words", session=sid)
    store.emit(project, "info", "kept")
    usage.record({"pid": project, "session": sid, "role": "chat-ask"}, model="m", prompt=10, completion=5, ms=1,
                 estimated=False)
    store.update(project, implementation_session=sid)
    cid = livecalls.begin({"pid": project, "session": sid}, "m", [{"role": "user", "content": "secret words"}])
    livecalls.end(cid, content="ok")
    before = (store.project_dir(project) / "events.jsonl").read_bytes()
    assert store.session_path(sid) in _git_log(project)

    monkeypatch.setattr(store, "git_commit", _REAL_COMMIT)
    assert chat.delete(project, sid) == {"history": "purged", "note": ""}
    with pytest.raises(FileNotFoundError):
        store.load_session(project, sid)
    log = _git_log(project)
    assert store.session_path(sid) not in log and "secret words" not in log and "hello" not in log
    f = store.project_dir(project) / "events.jsonl"
    after = f.read_bytes()
    newlines = [i for i, b in enumerate(before) if b == 10]
    assert [i for i, b in enumerate(after[:len(before)]) if b == 10] == newlines  # the offsets the UI holds stay valid
    assert b"secret words" not in after
    texts = [e["text"] for e in store.read_events(project, 0)[0]]
    assert "kept" in texts and "secret words" not in texts
    assert usage.summary(project)["total"]["prompt"] == 10 and not usage.summary(project)["by_session"]
    assert store.load(project)["implementation_session"] is None
    assert all(r["session"] != sid for r in livecalls.snapshot()["recent"])


def test_a_running_chat_or_job_blocks_the_delete(project, turns):
    _, gate = turns
    s = store.create_session(project, "ask")
    chat.send(project, s["id"], "hi")
    _until(lambda: chat.busy(s["id"]) == "running")
    with pytest.raises(RuntimeError, match="still answering"):
        chat.delete(project, s["id"])
    other = store.create_session(project, "ask")
    with pytest.raises(RuntimeError, match="rewrites the project's git history"):
        chat.delete(project, other["id"])
    gate.set()
    assert workqueue.wait_idle(pid=project)
    chat.delete(project, other["id"])
    with pytest.raises(FileNotFoundError):
        store.load_session(project, other["id"])


# --------------------------------------------------------------------------- linked files
def test_a_message_links_attached_and_mentioned_files(project, monkeypatch):
    from app.chat import files
    files.save(project, "spec.md", b"add numbers")
    files.save(project, "logo.png", b"\x89PNG\x00")
    s = store.create_session(project, "ask")
    _send_files(project, monkeypatch, s["id"], "build it like #spec.md", ["logo.png"])
    msg = store.load_session(project, s["id"])["messages"][-1]
    assert msg["content"] == "build it like #spec.md"
    assert [f["name"] for f in msg["files"]] == ["logo.png", "spec.md"]
    seen = []

    def fake_loop(pid, role, messages, toolbox, **kw):
        seen.append(messages[-1]["content"])
        assert "files" not in messages[-1]
        messages.append({"role": "assistant", "content": "ok"})
        kw["on_step"]()
        return {"ok": True, "result": "ok"}
    monkeypatch.setattr(chat, "loop", fake_loop)
    monkeypatch.setattr(store, "git_commit", lambda *a, **k: None)
    _REAL_TURN(project, s["id"], threading.Event())
    assert "add numbers" in seen[0] and ".loopsmith/sessions/files/logo.png" in seen[0]
    stored = store.load_session(project, s["id"])["messages"][-2]
    assert stored["content"] == "build it like #spec.md" and len(stored["files"]) == 2  # kept as sent, for the UI


def test_a_message_of_only_files_is_sent_and_unknown_files_are_refused(project, monkeypatch):
    from app.chat import files
    files.save(project, "data.csv", b"a,b")
    s = store.create_session(project, "ask")
    _send_files(project, monkeypatch, s["id"], "", ["data.csv"])
    assert store.load_session(project, s["id"])["messages"][-1]["files"][0]["name"] == "data.csv"
    with pytest.raises(ValueError, match="no uploaded file"):
        chat.send(project, s["id"], "hi", ["missing.txt"])


def test_queued_messages_keep_their_files(project, turns):
    from app.chat import files
    _, gate = turns
    files.save(project, "a.txt", b"1")
    s = store.create_session(project, "ask")
    chat.send(project, s["id"], "first")
    _until(lambda: chat.busy(s["id"]) == "running")
    chat.send(project, s["id"], "see this", ["a.txt"])
    assert store.load_session(project, s["id"])["queue"][0]["files"][0]["name"] == "a.txt"
    gate.set()
    assert workqueue.wait_idle(pid=project)
    assert store.load_session(project, s["id"])["messages"][-1]["files"][0]["name"] == "a.txt"


def _send_files(project, monkeypatch, sid, text, names):
    monkeypatch.setattr(chat, "_turn", lambda pid, sid, ev: None)
    chat.send(project, sid, text, names)
    assert workqueue.wait_idle(pid=project)


# --------------------------------------------------------------------------- @agents
def test_mentions_name_known_agents_only(project):
    assert chat_agent.addressed("@builder add a test") == "build"
    assert chat_agent.addressed("ask @Analyst why, then @builder") == "ask"
    assert chat_agent.addressed("mail me@builder.com or @nobody") is None
    assert chat_agent.CHATS["mockup"].handle == "designer" and chat_agent.CHATS["implementation"].handle == "reporter"
    text = chat_agent.CHATS["ask"](project).system()
    assert "you are @analyst" in text and "@builder (" in text


def test_a_mention_hands_the_chat_to_that_agent_until_another_is_named(project, monkeypatch):
    s = store.create_session(project, "requirements")
    _send(project, monkeypatch, s["id"], "@builder add a sqrt button")
    assert store.load_session(project, s["id"])["mode"] == "build"
    _send(project, monkeypatch, s["id"], "and a test for it")
    assert store.load_session(project, s["id"])["mode"] == "build"
    _send(project, monkeypatch, s["id"], "@analyst is it covered?")
    assert store.load_session(project, s["id"])["mode"] == "ask"


def test_replies_carry_the_agent_that_wrote_them(project, monkeypatch):
    s = _run_turn(project, monkeypatch, "ask", [])
    assert s["messages"][-1] == {"role": "assistant", "content": "ok", "agent": "analyst"}
    _send(project, monkeypatch, s["id"], "@builder fix it")
    seen = []

    def fake_loop(pid, role, messages, toolbox, **kw):
        seen.append((role, messages[0]["content"], [m for m in messages if m.get("agent")]))
        messages.append({"role": "assistant", "content": "fixed"})
        return {"ok": True, "result": "ok"}
    monkeypatch.setattr(chat, "loop", fake_loop)
    _REAL_TURN(project, s["id"], threading.Event())
    role, system, tagged = seen[0]
    assert role == "chat-build" and "you are @builder" in system and tagged == []  # the model never sees the tag
    msgs = store.load_session(project, s["id"])["messages"]
    assert [m.get("agent") for m in msgs if m["role"] == "assistant"] == ["analyst", "builder"]


def test_a_queued_mention_hands_over_when_it_is_sent(project, turns):
    _, gate = turns
    s = store.create_session(project, "ask")
    chat.send(project, s["id"], "first")
    _until(lambda: chat.busy(s["id"]) == "running")
    chat.send(project, s["id"], "@designer draw the login screen")
    assert store.load_session(project, s["id"])["mode"] == "ask"  # the running turn keeps its agent
    gate.set()
    assert workqueue.wait_idle(pid=project)
    assert store.load_session(project, s["id"])["mode"] == "mockup"


def test_naming_the_thinker_while_the_loop_runs_makes_a_change_request(project, turns, monkeypatch):
    from app.loop import changes
    started, _ = turns
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    s = store.create_session(project, "ask")
    assert chat.send(project, s["id"], "@thinker also support sin")["reason"] == "change"
    assert [c["text"] for c in changes.pending(project)] == ["@thinker also support sin"] and started == []
