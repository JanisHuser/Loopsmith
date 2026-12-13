import threading
import time

import pytest

from app.chat import implementation
from app.chat import sessions as chat
from app.loop import pipeline
from app.core import store
from app.agents import chat as chat_agent
from app.loop import runner, workqueue


@pytest.fixture
def project(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    pid = store.create_project("calc", "a calculator")["id"]
    store.update(pid, requirements=[{"id": "REQ-1", "title": "adds", "description": "",
                                     "acceptance_criteria": ["1+1=2"], "verification": "automated",
                                     "priority": "must"}])
    return pid


@pytest.fixture
def builds(monkeypatch):
    started = []
    monkeypatch.setattr(pipeline, "start_build", lambda pid: started.append(pid))
    return started


def messages(pid):
    return store.load_session(pid, store.load(pid)[implementation.KEY])["messages"]


def test_start_opens_the_implementation_chat_and_starts_the_loop(project, builds):
    s = implementation.start(project)
    assert builds == [project]
    assert (s["mode"], s["title"]) == ("implementation", "Implementation")
    assert store.load(project)[implementation.KEY] == s["id"] == implementation.active(project)
    assert messages(project)[0]["content"].startswith("**Implementation started.**")


def test_start_refuses_while_a_job_runs_or_without_requirements(project, builds, monkeypatch):
    store.update(project, requirements=[])
    with pytest.raises(RuntimeError, match="no user stories or requirements"):
        implementation.start(project)
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    with pytest.raises(RuntimeError, match="already running"):
        implementation.start(project)
    assert builds == [] and store.list_sessions(project) == []


def test_a_failed_start_leaves_no_chat(project, monkeypatch):
    def boom(pid):
        raise RuntimeError("1 user story is not ready")
    monkeypatch.setattr(pipeline, "start_build", boom)
    with pytest.raises(RuntimeError, match="not ready"):
        implementation.start(project)
    assert store.list_sessions(project) == [] and not store.load(project).get(implementation.KEY)


def test_pipeline_events_become_progress_messages(project, builds):
    implementation.start(project)
    store.emit(project, "plan", "Plan: python CLI — 2 tasks")
    store.emit(project, "agent", "thinking out loud", role="builder:T1")  # not worth a message
    store.emit(project, "summary", "calc.py implemented\nmore details", role="builder:T1")
    store.emit(project, "gate", "run: PASS: started, ready, smoke passed", gate="run", passed=True,
               screenshot="shot-20261203-101010-abcdef.png")
    store.emit(project, "iteration", "Iteration 1: 1/1 requirements met", passed=1, total=1)
    store.emit(project, "phase", "All 1 requirements verified in iteration 1", status="done")
    texts = [m["content"] for m in messages(project)[1:]]
    assert texts[0] == "**Plan ready.** Plan: python CLI — 2 tasks"
    assert texts[1] == "**Built** `T1`: calc.py implemented"
    assert texts[2].startswith("**Run phase:** run: PASS") and \
        texts[2].endswith("![Screenshot](screenshots/shot-20261203-101010-abcdef.png)")
    assert texts[3] == "**Verification:** Iteration 1: 1/1 requirements met"
    assert texts[4].startswith("**Finished:**") and len(texts) == 5
    evs, _ = store.read_events(project, 0)
    assert any(e["kind"] == "implementation" and e.get("session") for e in evs)  # the UI reloads the chat


def test_describe_skips_noise_and_reports_attention():
    assert implementation.describe({"kind": "check", "text": "REQ-1 check PASS"}) is None
    assert implementation.describe({"kind": "phase", "text": "verifying", "status": "verifying"}) is None
    assert implementation.describe({"kind": "clarification", "text": "C1 answered: yes"}) is None
    assert implementation.describe({"kind": "phase", "text": "Stopped by user"}).startswith("**Stopped:**")
    assert "no screenshot: no headless browser" in implementation.describe(
        {"kind": "gate", "gate": "run", "text": "run: PASS", "screenshot_note": "no headless browser"})
    assert implementation.describe({"kind": "approval", "text": "Plan: waiting", "gate": "architecture"}) \
        .startswith("**Waiting for you:**")


def test_no_posts_without_an_open_implementation_chat(project, builds):
    assert implementation.post(project, "hello") is False
    s = implementation.start(project)
    store.set_session(project, s["id"], closed=True)
    store.emit(project, "plan", "Plan: x")
    assert len(store.load_session(project, s["id"])["messages"]) == 1


def test_posts_during_a_chat_turn_wait_for_its_save(project, builds, monkeypatch):
    s = implementation.start(project)
    monkeypatch.setattr(chat, "busy", lambda sid: "running")
    assert implementation.post(project, "built T1")
    assert len(messages(project)) == 1  # queued, not written under the running turn
    turn = store.load_session(project, s["id"])
    turn["messages"].append({"role": "user", "content": "how is it going?"})
    implementation.flush(turn)
    assert [m["content"] for m in turn["messages"][1:]] == ["how is it going?", "built T1"]


def test_thinker_starts_the_implementation(project, builds):
    thinker = chat_agent.CHATS["requirements"](project)
    names = [x["function"]["name"] for x in thinker.toolbox.schemas]
    assert "start_implementation" in names and "start_implementation" in thinker.system()
    out = chat_agent.req_hooks(project)["start_implementation"](note="user said go")
    assert out.startswith("Implementation started") and builds == [project]
    assert "user said go" in store.load(project)["decisions"][-1]["text"]


def test_thinker_gets_the_refusal_as_an_error(project, builds, monkeypatch):
    monkeypatch.setattr(runner, "is_running", lambda pid: True)
    assert chat_agent.req_hooks(project)["start_implementation"]().startswith("error: a job is already running")


def test_chats_queue_beside_the_loop_and_writers_wait_for_it(project, builds, monkeypatch):
    """The loop is a task in the work queue: the Implementation and ask chats run beside it, a requirements chat
    waits for it (a build chat), and every chat goes before a queued task."""
    s = implementation.start(project)
    loop_go, ran = threading.Event(), []
    workqueue.submit(project, workqueue.TASK, "the build loop", lambda ev: loop_go.wait(5))
    monkeypatch.setattr(chat, "_turn", lambda pid, sid, ev: ran.append(sid))
    chat.send(project, s["id"], "how far is it?")
    ask = store.create_session(project, "ask")
    chat.send(project, ask["id"], "what is in calc.py?")
    req = store.create_session(project, "build")  # a requirements chat would make it a change request
    chat.send(project, req["id"], "add sin and cos")
    deadline = time.time() + 5
    while len(ran) < 2 and time.time() < deadline:
        time.sleep(0.01)
    assert set(ran) == {s["id"], ask["id"]}
    assert chat.busy(req["id"]) == "queued" and chat.queue_note(req["id"]) == "waits for the build loop"
    assert runner.is_running(project) and not runner.is_queued(project)
    loop_go.set()
    assert workqueue.wait_idle(pid=project) and ran[-1] == req["id"]
    names = [x["function"]["name"] for x in chat_agent.CHATS["implementation"](project).toolbox.schemas]
    assert "run_command" not in names and "write_file" not in names


def test_start_build_queues_the_loop_even_while_a_chat_answers(project, monkeypatch):
    launched = []
    monkeypatch.setattr(runner, "launch", lambda pid, target: launched.append(pid))
    pipeline.start_build(project)
    assert launched == [project]
