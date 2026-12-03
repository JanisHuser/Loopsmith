import pytest

from app.core import livecalls


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(livecalls, "_active", {})
    monkeypatch.setattr(livecalls, "_done", livecalls.deque(maxlen=livecalls.KEEP))


MSGS = [{"role": "system", "content": "be good"}, {"role": "user", "content": "build it"}]


def test_a_call_is_active_until_it_ends():
    cid = livecalls.begin({"pid": "p", "role": "builder:T1", "iteration": 2}, "m", MSGS)
    snap = livecalls.snapshot()
    assert [c["id"] for c in snap["active"]] == [cid] and snap["recent"] == []
    a = snap["active"][0]
    assert a["role"] == "builder:T1" and a["iteration"] == 2 and a["input_preview"] == "build it"
    livecalls.end(cid, content="done", prompt=50, completion=3, estimated=False)
    snap = livecalls.snapshot()
    assert snap["active"] == []
    assert snap["recent"][0]["completion"] == 3 and snap["recent"][0]["output_preview"] == "done"


def test_streamed_text_and_tool_calls_are_visible_mid_call():
    cid = livecalls.begin({"pid": "p"}, "m", MSGS)
    calls = {0: {"function": {"name": "write_file", "arguments": '{"pa'}}}
    livecalls.stream(cid, "Writing ")
    livecalls.stream(cid, "now", calls)
    d = livecalls.detail(cid)
    assert d["output"] == "Writing now" and d["tool_calls"] == [{"name": "write_file", "arguments": '{"pa'}]
    calls[0]["function"]["arguments"] += 'th": "a"}'  # the stream reader keeps filling the same dict
    assert livecalls.detail(cid)["tool_calls"][0]["arguments"] == '{"path": "a"}'
    assert d["active"] and d["out_tokens"] > 0


def test_detail_sends_only_new_input_messages():
    cid = livecalls.begin({"pid": "p"}, "m", MSGS)
    assert len(livecalls.detail(cid)["input"]) == 2
    d = livecalls.detail(cid, since=1)
    assert d["input"] == MSGS[1:] and d["messages_total"] == 2


def test_input_is_a_copy_of_the_message_list():
    msgs = list(MSGS)
    cid = livecalls.begin({}, "m", msgs)
    msgs.append({"role": "user", "content": "later"})
    assert livecalls.detail(cid)["messages_total"] == 2


def test_restart_drops_partial_output_and_keeps_a_note():
    cid = livecalls.begin({}, "m", MSGS)
    livecalls.stream(cid, "half")
    livecalls.restart(cid, "stalled, sent again")
    d = livecalls.detail(cid)
    assert d["output"] == "" and d["note"] == "stalled, sent again"


def test_filter_by_project_and_limit_of_finished_calls():
    for i in range(livecalls.KEEP + 5):
        livecalls.end(livecalls.begin({"pid": "a" if i % 2 else "b"}, "m", MSGS))
    assert len(livecalls.snapshot()["recent"]) == livecalls.KEEP
    assert {c["pid"] for c in livecalls.snapshot("a")["recent"]} == {"a"}


def test_unknown_call_and_clear():
    with pytest.raises(FileNotFoundError):
        livecalls.detail(999)
    livecalls.end(livecalls.begin({}, "m", MSGS))
    livecalls.clear()
    assert livecalls.snapshot()["recent"] == []
