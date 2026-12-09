import pytest

from app.agents import runtime, tools
from app.core import llm
from app.agents.tools import ToolBox
from app.project import stories

XML_500 = llm.LLMError('LLM HTTP 500: {"error":{"message":"XML syntax error on line 12: unexpected EOF"}}')


def scripted(monkeypatch, replies):
    """llm.chat returns (or raises) the next item; records what it was sent."""
    sent = []

    def chat(messages, tools=None, model=None, meter=None):
        sent.append([dict(m) for m in messages])
        item = replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(runtime.store, "emit", lambda *a, **k: None)
    return sent


def test_malformed_tool_call_is_retried_and_the_nudge_dropped(monkeypatch, tmp_path):
    sent = scripted(monkeypatch, [XML_500, {"role": "assistant", "content": "Here is my answer."}])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]
    res = runtime.loop("p", "chat-requirements", messages, ToolBox(tmp_path, "reviewer", ["list_files"]), mode="chat")
    assert res == {"ok": True, "tool": None, "result": "Here is my answer."}
    assert sent[1][-1]["content"] == runtime.MALFORMED  # the model was told what went wrong
    assert [m["role"] for m in messages] == ["system", "user", "assistant"]  # nudge not kept


def test_gives_up_after_the_retries(monkeypatch, tmp_path):
    scripted(monkeypatch, [XML_500] * (runtime.MALFORMED_RETRIES + 1))
    with pytest.raises(llm.LLMError, match="XML syntax error"):
        runtime.loop("p", "r", [{"role": "user", "content": "x"}], ToolBox(tmp_path, "reviewer", []), mode="chat")


def test_other_llm_errors_are_not_retried(monkeypatch, tmp_path):
    sent = scripted(monkeypatch, [llm.LLMError("LLM HTTP 404: model not found")])
    with pytest.raises(llm.LLMError, match="404"):
        runtime.loop("p", "r", [{"role": "user", "content": "x"}], ToolBox(tmp_path, "reviewer", []), mode="chat")
    assert len(sent) == 1


def test_list_parameters_are_text_and_handlers_accept_both(tmp_path):
    def arrays(schema):
        return [k for k, v in schema["function"]["parameters"]["properties"].items() if v.get("type") == "array"]
    assert {n: arrays(s) for n, s in tools.DEFS.items() if arrays(s)} == {}
    assert stories.ids("REQ-1, REQ-2\nREQ-3") == ["REQ-1", "REQ-2", "REQ-3"] == stories.ids(["REQ-1", "REQ-2",
                                                                                                "REQ-3"])
    tb = ToolBox(tmp_path, "builder", ["finish"])
    tb.t_finish("done", tests_run="pytest -q\nnode --test", known_limitations=["a"])
    assert tb.report["tests_run"] == ["pytest -q", "node --test"] and tb.report["known_limitations"] == ["a"]


def call(name, args="{}"):
    return {"role": "assistant", "content": "", "tool_calls": [{"id": name, "type": "function",
                                                               "function": {"name": name, "arguments": args}}]}


def test_a_due_reminder_is_put_to_the_agent_after_its_step(monkeypatch, tmp_path):
    sent = scripted(monkeypatch, [call("list_files"), call("finish", '{"summary": "ok"}')])
    notes = ["STATUS UPDATE DUE: write one", None]
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    res = runtime.loop("p", "builder:TKT-1", [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}],
                       tb, remind=lambda: notes.pop(0))
    assert res["ok"] and sent[1][-1] == {"role": "user", "content": "STATUS UPDATE DUE: write one"}


def test_finish_without_a_summary_takes_the_reply_text(monkeypatch, tmp_path):
    reply = call("finish") | {"content": "  Implemented the budget endpoints.  "}
    scripted(monkeypatch, [reply])
    tb = ToolBox(tmp_path, "builder", ["finish"])
    res = runtime.loop("p", "builder:TKT-4", [{"role": "user", "content": "t"}], tb)
    assert res == {"ok": True, "tool": "finish", "result": "Implemented the budget endpoints."}
    assert tb.report["summary"] == "Implemented the budget endpoints."


def test_finish_without_a_summary_or_text_is_still_refused(monkeypatch, tmp_path):
    scripted(monkeypatch, [call("finish"), call("finish", '{"summary": "done"}')])
    tb = ToolBox(tmp_path, "builder", ["finish"])
    messages = [{"role": "user", "content": "t"}]
    res = runtime.loop("p", "builder:TKT-4", messages, tb)
    assert res["result"] == "done"
    assert any(m["role"] == "tool" and "bad arguments for finish" in m["content"] for m in messages)
