import subprocess
import threading
import time

import pytest

from app.chat import sessions as chat
from app.core import store
from app.agents import chat as chat_agent
from app.loop import runner, workqueue


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    return store.create_project("calc", "a calculator")["id"]


def test_the_agents_of_the_chat(project):
    assert [a.handle for a in chat_agent.CHATS.values()] == ["requirements", "architect", "analyst", "builder",
                                                             "designer", "honeypot", "reporter"]
    names = [s["function"]["name"] for s in chat_agent.CHATS["requirements"](project).toolbox.schemas]
    assert "start_implementation" in names and "write_file" in names and "run_command" not in names


def test_a_requirement_is_written_beside_a_story_that_is_being_built(project, monkeypatch):
    gate, seen = threading.Event(), []
    workqueue.submit(project, workqueue.TASK, "F1", lambda ev: gate.wait(5), lane="F1")
    monkeypatch.setattr(chat, "_turn", lambda pid, sid, ev: seen.append(sid))
    s = store.create_session(project, "requirements")
    assert chat.send(project, s["id"], "also support sin and cos") == {"queued": False}
    _until(lambda: seen == [s["id"]])  # the story works in a clone of its own
    gate.set()
    assert workqueue.wait_idle(pid=project)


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
