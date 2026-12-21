import contextlib
import json
import threading
import time

import httpx
import pytest

from app.core import config, llm


class FakeResponse:
    def __init__(self, lines=None, body=None, status=200):
        self.status_code = status
        self.headers = {"content-type": "text/event-stream" if lines is not None else "application/json"}
        self._lines, self._body = lines or [], body

    def iter_lines(self):
        yield from self._lines

    def read(self):
        return b""

    def json(self):
        return self._body

    @property
    def text(self):
        return json.dumps(self._body)


def sse(*chunks):
    return [f"data: {json.dumps(c)}" for c in chunks] + ["data: [DONE]"]


@pytest.fixture
def server(monkeypatch):
    """Queue of responses (or exceptions) returned by successive httpx.stream calls."""
    queue, sent = [], []

    @contextlib.contextmanager
    def fake_stream(method, url, json=None, headers=None, timeout=None):
        sent.append({"body": json, "timeout": timeout, "url": url, "headers": headers})
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        yield item

    monkeypatch.setattr(llm.httpx, "stream", fake_stream)
    return queue, sent


def test_stream_assembles_content_tool_calls_and_usage(server, monkeypatch):
    queue, sent = server
    queue.append(FakeResponse(sse(
        {"choices": [{"delta": {"content": "Let me "}}]},
        {"choices": [{"delta": {"content": "look.", "tool_calls": [
            {"index": 0, "id": "c1", "function": {"name": "read_", "arguments": '{"pa'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"name": "file", "arguments": 'th": "a"}'}}]}}]},
        {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 9}},
    )))
    meter = {"pid": "p", "role": "builder:T1"}
    recorded = []
    monkeypatch.setattr(llm.usage, "record", lambda m, **kw: recorded.append(kw))
    out = llm.chat([{"role": "user", "content": "hi"}], meter=meter)
    assert out["content"] == "Let me look."
    assert out["tool_calls"] == [{"id": "c1", "type": "function",
                                  "function": {"name": "read_file", "arguments": '{"path": "a"}'}}]
    assert sent[0]["body"]["stream"] is True and sent[0]["timeout"].read == config.LLM_STALL_TIMEOUT
    assert recorded[0]["prompt"] == 120 and recorded[0]["completion"] == 9


def test_a_reply_cut_off_at_the_output_limit_says_so(server):
    queue, _ = server
    queue.append(FakeResponse(sse({"choices": [{"delta": {"content": "def a():\n    ..."}}]},
                                  {"choices": [{"delta": {}, "finish_reason": "length"}]})))
    queue.append(FakeResponse(sse({"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]})))
    assert llm.chat([{"role": "user", "content": "hi"}])["cut_off"] is True
    assert "cut_off" not in llm.chat([{"role": "user", "content": "hi"}])


def test_server_that_ignores_stream_still_works(server):
    queue, _ = server
    queue.append(FakeResponse(body={"choices": [{"message": {"role": "assistant", "content": "plain"}}]}))
    assert llm.chat([{"role": "user", "content": "hi"}])["content"] == "plain"


def test_a_stalled_call_is_retried(server):
    queue, sent = server
    queue.extend([httpx.ReadTimeout("stuck"), FakeResponse(sse({"choices": [{"delta": {"content": "ok"}}]}))])
    assert llm.chat([{"role": "user", "content": "hi"}])["content"] == "ok"
    assert len(sent) == 2


def test_repeated_stalls_raise(server):
    queue, _ = server
    queue.extend([httpx.ReadTimeout("stuck")] * (llm.STALL_RETRIES + 1))
    with pytest.raises(llm.LLMError, match="stalled"):
        llm.chat([{"role": "user", "content": "hi"}])


def test_http_error_is_reported(server):
    queue, _ = server
    queue.append(FakeResponse(body={"error": "bad model"}, status=404))
    with pytest.raises(llm.LLMError, match="404"):
        llm.chat([{"role": "user", "content": "hi"}])


def test_stall_timeout_zero_uses_a_plain_request(monkeypatch):
    monkeypatch.setenv("LLM_STALL_TIMEOUT", "0")
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen.update(json)
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "x"}}]},
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(llm.httpx, "post", fake_post)
    assert llm.chat([{"role": "user", "content": "hi"}])["content"] == "x"
    assert seen["stream"] is False


def test_the_debug_page_sees_output_while_it_streams(server, monkeypatch):
    monkeypatch.setattr(llm.usage, "record", lambda m, **kw: None)
    from app.core import livecalls
    queue, _ = server
    seen = []

    def lines():
        yield f"data: {json.dumps({'choices': [{'delta': {'content': 'Hel'}}]})}"
        seen.append(livecalls.snapshot("p")["active"])
        yield f"data: {json.dumps({'choices': [{'delta': {'content': 'lo'}}]})}"
        yield "data: [DONE]"

    queue.append(FakeResponse(lines()))
    llm.chat([{"role": "user", "content": "hi"}], meter={"pid": "p", "role": "builder:T1"})
    assert seen[0][0]["output_preview"] == "Hel" and seen[0][0]["role"] == "builder:T1"
    snap = livecalls.snapshot("p")
    assert snap["active"] == [] and snap["recent"][0]["output_preview"] == "Hello"


def test_a_failed_call_shows_its_error_on_the_debug_page(server):
    from app.core import livecalls
    queue, _ = server
    queue.append(FakeResponse(body={"error": "bad model"}, status=404))
    with pytest.raises(llm.LLMError):
        llm.chat([{"role": "user", "content": "hi"}], meter={"pid": "p-err"})
    assert "404" in livecalls.snapshot("p-err")["recent"][0]["error"]


# --------------------------------------------------------------------------- the model-call gate
def test_the_gate_lets_waiting_chat_calls_go_first(monkeypatch):
    import threading
    import time
    monkeypatch.setattr(config, "LLM_PARALLEL", 1, raising=False)
    gate, order = llm.Gate(), []

    def call(name, urgent):
        with gate.slot(urgent):
            order.append(name)

    with gate.slot(urgent=False):  # a task call holds the only slot
        task = threading.Thread(target=call, args=("task", False))
        task.start()
        time.sleep(0.05)
        chat = threading.Thread(target=call, args=("chat", True))
        chat.start()
        time.sleep(0.05)
        assert gate.state() == {"busy": 1, "chats_waiting": 1} and order == []
    task.join(5)
    chat.join(5)
    assert order == ["chat", "task"] and gate.state()["busy"] == 0


def _waiters(monkeypatch, roles, age=None):
    """One slot, held; calls of `roles` arrive in that order and wait. Returns the order they got the slot in."""
    monkeypatch.setattr(config, "LLM_PARALLEL", 1, raising=False)
    if age is not None:
        monkeypatch.setattr(llm, "AGE", age)
    gate, order = llm.Gate(), []

    def call(role):
        with gate.slot(False, role=role):
            order.append(role)

    with gate.slot(False, role="builder:T0"):
        threads = []
        for role in roles:
            threads.append(threading.Thread(target=call, args=(role,)))
            threads[-1].start()
            time.sleep(0.05)
        time.sleep(0.05 if age is None else age + 0.05)
    for th in threads:
        th.join(5)
    return order


def test_work_on_tickets_gets_the_slot_before_planning_ahead(monkeypatch):
    order = _waiters(monkeypatch, ["scrum:F3", "verifier", "leaf:TKT-11", "scrum:F4", "qa:TKT-9"])
    assert order == ["leaf:TKT-11", "qa:TKT-9", "scrum:F3", "verifier", "scrum:F4"]  # then first come, first served


def test_a_call_waiting_too_long_goes_first_whatever_its_rank(monkeypatch):
    order = _waiters(monkeypatch, ["scrum:F3", "leaf:TKT-11"], age=0.2)
    assert order == ["scrum:F3", "leaf:TKT-11"]  # both aged: arrival decides, nothing starves


def test_the_order_holds_only_where_two_calls_want_the_same_server(monkeypatch):
    monkeypatch.setattr(config, "LLM_PARALLEL", 1, raising=False)
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} roles=leaf slots=1")
    gate, got, done = llm.Gate(), [], threading.Event()

    def on_gpu_only():  # earlier in line, but its run is placed on the GPU
        with gate.slot(False, role="leaf:TKT-1", only=config.LLM_BASE_URL.rstrip("/")) as w:
            got.append(("TKT-1", w.url))
            done.wait(5)

    with gate.slot(False, role="builder:T0"):  # the GPU is full
        first = threading.Thread(target=on_gpu_only)
        first.start()
        time.sleep(0.05)
        with gate.slot(False, role="leaf:TKT-2") as w:  # the Mac is free, and TKT-1 cannot use it
            got.append(("TKT-2", w.url))
    assert first.is_alive() or got[0][0] == "TKT-2"
    done.set()
    first.join(5)
    assert got == [("TKT-2", MAC), ("TKT-1", config.LLM_BASE_URL.rstrip("/"))]


def test_no_limit_means_no_waiting(monkeypatch):
    monkeypatch.setattr(config, "LLM_PARALLEL", 0, raising=False)
    gate = llm.Gate()
    with gate.slot(False), gate.slot(False), gate.slot(True):
        assert gate.state()["busy"] == 3


# --------------------------------------------------------------------------- several model servers
MAC = "http://mac.local:8080/v1"


def test_a_call_goes_to_the_least_busy_server_with_its_model_and_key(server, monkeypatch):
    queue, sent = server
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} model=small key=k2")
    queue.append(FakeResponse(sse({"choices": [{"delta": {"content": "ok"}}]})))
    with llm.gate.slot(urgent=False):  # the default server's only slot is taken
        assert llm.chat([{"role": "user", "content": "hi"}])["content"] == "ok"
    assert sent[0]["url"] == f"{MAC}/chat/completions"
    assert sent[0]["body"]["model"] == "small" and sent[0]["headers"]["Authorization"] == "Bearer k2"


def test_a_server_is_only_given_the_roles_it_takes(server, monkeypatch):
    queue, sent = server
    monkeypatch.setenv("LLM_PARALLEL", "0")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} roles=ask")
    queue.extend([FakeResponse(sse({"choices": [{"delta": {"content": "a"}}]})) for _ in range(2)])
    with llm.gate.slot(urgent=False):  # the default server is busier than the Mac now
        llm.chat([{"role": "user", "content": "hi"}], meter={"role": "builder:T1"})
        llm.chat([{"role": "user", "content": "hi"}], meter={"role": "chat-ask"})
    assert [s["url"].split("/chat")[0] for s in sent] == [config.LLM_BASE_URL, MAC]


def test_an_unreachable_server_is_skipped_and_the_call_goes_to_the_next(server, monkeypatch):
    from app.core import workers
    queue, sent = server
    monkeypatch.setenv("LLM_PARALLEL", "0")
    monkeypatch.setenv("LLM_WORKERS", MAC)
    queue.extend([httpx.ConnectError("refused"), FakeResponse(sse({"choices": [{"delta": {"content": "ok"}}]}))])
    assert llm.chat([{"role": "user", "content": "hi"}])["content"] == "ok"
    assert [s["url"].split("/chat")[0] for s in sent] == [config.LLM_BASE_URL, MAC]
    down = {w["url"]: w["down"] for w in workers.status()["workers"]}
    assert down == {config.LLM_BASE_URL: True, MAC: False}
    queue.append(FakeResponse(sse({"choices": [{"delta": {"content": "again"}}]})))
    llm.chat([{"role": "user", "content": "hi"}])  # the next call does not try the down server first
    assert sent[-1]["url"].startswith(MAC)


def test_with_no_other_server_an_unreachable_one_raises(server, monkeypatch):
    queue, _ = server
    monkeypatch.setenv("LLM_OUTAGE_WAIT", "0")
    queue.append(httpx.ConnectError("refused"))
    with pytest.raises(llm.Unreachable, match="cannot reach"):
        llm.chat([{"role": "user", "content": "hi"}])


def test_a_call_waits_out_an_outage_of_every_server(server, monkeypatch):
    """The office PC's llama-server was restarted mid-run: the one call in flight failed and the whole loop ended
    with "cannot reach LLM". The call tries every server again until one answers."""
    queue, sent = server
    monkeypatch.setenv("LLM_WORKERS", MAC)
    pauses = []
    monkeypatch.setattr(llm.Outage, "pause", lambda self: pauses.append(1))
    queue.extend([httpx.ConnectError("refused")] * 4 + [FakeResponse(sse({"choices": [{"delta": {"content": "ok"}}]}))])
    assert llm.chat([{"role": "user", "content": "hi"}])["content"] == "ok"
    assert len(sent) == 5 and len(pauses) == 2  # both servers twice, a pause after each round, then the answer


def test_an_outage_longer_than_the_wait_raises(server, monkeypatch):
    queue, sent = server
    monkeypatch.setenv("LLM_OUTAGE_WAIT", "30")
    clock = [1000.0]
    monkeypatch.setattr(llm.time, "time", lambda: clock[0])
    monkeypatch.setattr(llm.Outage, "pause", lambda self: clock.__setitem__(0, clock[0] + 10))
    queue.extend([httpx.ConnectError("refused")] * 10)
    with pytest.raises(llm.Unreachable, match="cannot reach"):
        llm.chat([{"role": "user", "content": "hi"}])
    assert len(sent) == 4  # at 0, 10 and 20 s it tries again, at 30 s it gives up


def test_calls_beyond_every_servers_slots_wait(monkeypatch):
    import threading
    import time
    monkeypatch.setenv("LLM_PARALLEL", "1")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} slots=1")
    gate, got = llm.Gate(), []

    def call():
        with gate.slot(False) as w:
            got.append(w.url)

    with gate.slot(False) as a, gate.slot(False) as b:
        assert {a.url, b.url} == {config.LLM_BASE_URL, MAC}
        t = threading.Thread(target=call)
        t.start()
        time.sleep(0.05)
        assert got == []
    t.join(5)
    assert len(got) == 1


# --------------------------------------------------------------------------- providers
def test_a_call_goes_to_the_provider_of_its_server(monkeypatch):
    from app.core.providers import anthropic
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.anthropic.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    sent = {}

    def complete(body, w, key, stall, timeout, live=None):
        sent.update(model=body["model"], url=w.url, key=key)
        return {"choices": [{"message": {"role": "assistant", "content": "hi"}}], "usage": {}}
    monkeypatch.setattr(anthropic, "complete", complete)
    assert llm.chat([{"role": "user", "content": "x"}], model="claude-x")["content"] == "hi"
    assert sent == {"model": "claude-x", "url": "https://api.anthropic.com/v1", "key": "sk-test"}


def test_the_context_budget_fits_the_servers_window(monkeypatch):
    from app.core import workers
    monkeypatch.setenv("CONTEXT_BUDGET", "40000")
    monkeypatch.setenv("LLM_MAX_TOKENS", "4096")
    monkeypatch.setattr(workers, "windows", lambda role: [32768])
    assert llm.context_budget("builder") == 40000  # not asked: as configured
    monkeypatch.setenv("CONTEXT_FROM_SERVER", "true")
    assert llm.context_budget("builder") == int(32768 * 0.95) - 4096


# --------------------------------------------------------------------------- a run stays on one server
def _ok(text="ok"):
    return FakeResponse(sse({"choices": [{"delta": {"content": text}}]}))


def _on_the_mac(monkeypatch):
    """The default server has one slot, taken by a placed run; the Mac takes leaves."""
    monkeypatch.setenv("LLM_PARALLEL", "1")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} model=small roles=leaf")


def test_every_call_of_a_placed_run_goes_to_its_server(server, monkeypatch):
    from app.core import workers
    queue, sent = server
    _on_the_mac(monkeypatch)
    queue.extend([_ok() for _ in range(4)])
    with workers.placed("leaf:T1"), workers.placed("leaf:T2") as p:
        assert p.worker.url == MAC
        for _ in range(3):  # the default is free now (no call runs there), yet the run stays on the Mac
            llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T2"})
        llm.chat([{"role": "user", "content": "hi"}], meter={"role": "verifier"})  # another role: not placed
    assert [s["url"].split("/chat")[0] for s in sent] == [MAC, MAC, MAC, config.LLM_BASE_URL]
    assert {s["body"]["model"] for s in sent[:3]} == {"small"}


def test_a_run_whose_mac_goes_away_moves_to_the_gpu_and_takes_its_models_turn(server, monkeypatch):
    from app.core import swap, workers
    queue, sent = server
    _on_the_mac(monkeypatch)
    monkeypatch.setenv("LLM_SWAP", "true")
    monkeypatch.setenv("MODEL_LEAF", "leaf-8b")
    monkeypatch.setattr(swap, "arbiter", swap.Arbiter())
    queue.extend([_ok("one"), httpx.ConnectError("lid closed"), _ok("two"), _ok("three")])
    with workers.placed("leaf:T1"), workers.placed("leaf:T2") as p:
        assert swap.take_turn(p) == "leaf-8b" and not p.turn  # on the Mac: no turn on the GPU
        llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T2"})
        assert swap.state()["running"] == {}
        assert llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T2"})["content"] == "two"
        assert p.worker.url == config.LLM_BASE_URL and p.turn and swap.state()["running"] == {"leaf-8b": 1}
        llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T2"})
        assert {w["url"]: w["down"] for w in workers.status()["workers"]}[MAC]
    assert swap.state()["running"] == {}  # the turn ends with the run
    assert [s["url"].split("/chat")[0] for s in sent] == [MAC, MAC, config.LLM_BASE_URL, config.LLM_BASE_URL]
    assert [s["body"]["model"] for s in sent] == ["small", "small", "leaf-8b", "leaf-8b"]


def _gpu_run_elsewhere(role: str):
    """A run of `role` placed on the GPU in another thread (another lane); set the event to end it, then join."""
    from app.core import workers
    placed, done = threading.Event(), threading.Event()

    def run():
        with workers.placed(role) as p:
            assert p.worker.url == config.LLM_BASE_URL
            placed.set()
            done.wait(5)
    th = threading.Thread(target=run, daemon=True)
    th.start()
    assert placed.wait(5)
    return done, th


def test_a_run_on_the_mac_moves_to_the_gpu_when_a_slot_frees_there(server, monkeypatch):
    from app.core import workers
    queue, sent = server
    _on_the_mac(monkeypatch)
    monkeypatch.setenv("MODEL_LEAF", "leaf-8b")
    queue.extend([_ok() for _ in range(3)])
    done, th = _gpu_run_elsewhere("leaf:T1")
    with workers.placed("leaf:T2") as p:
        llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T2"})
        done.set()  # T1 ends: the GPU's slot is free
        th.join(5)
        llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T2"})
        llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T2"})
        assert p.worker.url == config.LLM_BASE_URL and p.moves == 1
    assert [s["url"].split("/chat")[0] for s in sent] == [MAC, config.LLM_BASE_URL, config.LLM_BASE_URL]
    assert [s["body"]["model"] for s in sent] == ["small", "leaf-8b", "leaf-8b"]


def test_a_run_on_the_mac_stays_while_another_model_has_the_gpus_turn(server, monkeypatch):
    from app.core import swap, workers
    queue, sent = server
    _on_the_mac(monkeypatch)
    monkeypatch.setenv("LLM_SWAP", "true")
    monkeypatch.setenv("MODEL_LEAF", "leaf-8b")
    monkeypatch.setattr(swap, "arbiter", swap.Arbiter())
    queue.extend([_ok(), _ok(), _ok()])
    done, th = _gpu_run_elsewhere("leaf:T1")
    planner_done = threading.Event()

    def planner():
        with swap.claim("architect"):  # the planner's model has the GPU's turn
            planner_done.wait(5)
    pt = threading.Thread(target=planner, daemon=True)
    pt.start()
    try:
        assert _until(lambda: swap.loaded() is not None and swap.loaded() != "leaf-8b")
        with workers.placed("leaf:T2") as p:
            llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T2"})
            done.set()  # the GPU's slot frees, but the turn is the planner's
            th.join(5)
            llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T2"})
            assert p.worker.url == MAC and not p.turn and swap.state()["waiting"] == {}
    finally:
        done.set()
        planner_done.set()
        pt.join(5)
    with workers.placed("builder:T9") as b:
        assert b.worker.url == config.LLM_BASE_URL  # the builder model never goes to the leaf-only Mac
        llm.chat([{"role": "user", "content": "hi"}], meter={"role": "builder:T9"})
    assert [s["url"].split("/chat")[0] for s in sent] == [MAC, MAC, config.LLM_BASE_URL]


def _until(cond) -> bool:
    deadline = time.time() + 5
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_a_worker_with_think_off_asks_its_model_not_to_think(server, monkeypatch):
    from app.core import workers
    queue, sent = server
    monkeypatch.setenv("LLM_PARALLEL", "1")
    monkeypatch.setenv("LLM_WORKERS", f"{MAC} model=qwen3:8b roles=leaf think=off")
    queue.extend([_ok(), _ok()])
    done, th = _gpu_run_elsewhere("leaf:T1")
    with workers.placed("leaf:T2"):
        llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T2"})
    done.set()
    th.join(5)
    llm.chat([{"role": "user", "content": "hi"}], meter={"role": "builder"})
    mac, gpu = sent
    assert mac["url"].startswith(MAC) and mac["body"]["reasoning_effort"] == "none"
    assert mac["body"]["chat_template_kwargs"] == {"enable_thinking": False}
    assert "reasoning_effort" not in gpu["body"] and "chat_template_kwargs" not in gpu["body"]


def test_a_placed_run_with_nowhere_else_to_go_raises(server, monkeypatch):
    from app.core import workers
    queue, _ = server
    monkeypatch.setenv("LLM_OUTAGE_WAIT", "0")
    queue.append(httpx.ConnectError("refused"))
    with workers.placed("leaf:T1"), pytest.raises(llm.Unreachable, match="cannot reach"):
        llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T1"})


def test_a_placed_run_with_nowhere_else_to_go_waits_out_the_outage(server, monkeypatch):
    from app.core import workers
    queue, sent = server
    monkeypatch.setattr(llm.Outage, "pause", lambda self: None)
    queue.extend([httpx.ConnectError("refused"), httpx.ConnectError("refused"), _ok()])
    with workers.placed("leaf:T1"):
        assert llm.chat([{"role": "user", "content": "hi"}], meter={"role": "leaf:T1"})["content"]
    assert len(sent) == 3
