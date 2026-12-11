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


def tool_call(name, args="{}", cid=""):
    return {"role": "assistant", "content": "", "tool_calls": [{"id": cid or f"{name}-{args}", "type": "function",
                                                               "function": {"name": name, "arguments": args}}]}


def recorded(monkeypatch, replies):
    """Like scripted, and also records the tools each call offered."""
    offered = []

    def chat(messages, tools=None, model=None, meter=None):
        offered.append([d["function"]["name"] for d in tools or []])
        return replies.pop(0)

    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(runtime.store, "emit", lambda *a, **k: None)
    return offered


def test_a_task_is_told_to_wrap_up_and_reports_at_the_step_limit(monkeypatch, tmp_path):
    offered = recorded(monkeypatch, [call("list_files")] * 10 + [call("finish", '{"summary": "half done"}')])
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}]
    res = runtime.loop("p", "builder:TKT-1", messages, tb, max_steps=10, last_call=True)
    assert res == {"ok": True, "tool": "finish", "result": "half done", "step_limit": True}
    wrap = [m["content"] for m in messages if m["role"] == "user" and "steps left" in m["content"]]
    assert wrap == [runtime.WRAP_UP.format(left=3, term="finish")]  # once, 3 steps before the limit of 10
    assert offered[-1] == ["finish"] and offered[0] == ["list_files", "finish"]
    assert tb.report["summary"] == "half done"


def test_without_a_last_call_or_a_finish_the_step_limit_is_a_failure(monkeypatch, tmp_path):
    recorded(monkeypatch, [call("list_files")] * 5)
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    res = runtime.loop("p", "b", [{"role": "user", "content": "t"}], tb, max_steps=5)
    assert res == {"ok": False, "tool": None, "result": "step limit (5) reached", "step_limit": True}
    recorded(monkeypatch, [call("list_files")] * 5 + [{"role": "assistant", "content": "still working"}])
    res = runtime.loop("p", "b", [{"role": "user", "content": "t"}], tb, max_steps=5, last_call=True)
    assert not res["ok"] and res["step_limit"]


def test_a_repeated_read_with_the_same_output_is_not_sent_again(monkeypatch, tmp_path):
    read = '{"path": "a.py"}'
    edit = '{"path": "a.py", "old": "y = 0", "new": "y = 1"}'
    recorded(monkeypatch, [tool_call("read_file", read, "r1"), tool_call("read_file", read, "r2"),
                           tool_call("edit_file", edit, "e1"),
                           tool_call("read_file", read, "r3"), call("finish", '{"summary": "ok"}')])
    (tmp_path / "a.py").write_text("x = 1\n" * 59 + "y = 0\n")
    tb = ToolBox(tmp_path, "builder", ["read_file", "edit_file", "finish"])
    messages = [{"role": "user", "content": "t"}]
    runtime.loop("p", "b", messages, tb)
    out = {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}
    assert "y = 0" in out["r1"] and out["r2"] == runtime.SAME.format(name="read_file")
    assert out["r3"].startswith("    1|")  # the file changed: the whole output again


def test_lean_keeps_the_latest_read_of_each_unchanged_file(monkeypatch):
    monkeypatch.setenv("CONTEXT_BUDGET", "5000")
    big = "\n".join(f"{i:5}| line {i}" for i in range(1, 200))
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}]
    for cid, name, args, out in [("1", "read_file", '{"path": "a.py"}', big),
                                 ("2", "read_file", '{"path": "b.py"}', big),
                                 ("3", "read_file", '{"path": "a.py"}', big),
                                 ("4", "edit_file", '{"path": "b.py", "old": "x", "new": "y"}', "edited b.py"),
                                 ("5", "run_command", '{"command": "pytest"}', "exit code: 0\n" + big)]:
        msgs += [tool_call(name, args, cid), {"role": "tool", "tool_call_id": cid, "content": out}]
    msgs += [{"role": "user", "content": "x"}] * 6
    runtime._lean(msgs)
    out = {m["tool_call_id"]: m["content"] for m in msgs if m["role"] == "tool"}
    assert out["3"] == big  # the latest read of a.py, unchanged since: kept
    assert out["1"].startswith("[earlier output")  # an older read of a.py
    assert out["2"].startswith("[earlier output")  # b.py was edited after it was read: stale
    assert out["5"].startswith("[earlier output")


def test_every_call_records_how_its_prompt_splits_and_every_tool_call_is_recorded(monkeypatch, tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n" * 50)
    meters, tools_seen = [], []

    def chat(messages, tools=None, model=None, meter=None):
        meters.append(dict(meter["context"]))
        return [tool_call("read_file", '{"path": "a.py"}', "r1"), call("finish", '{"summary": "ok"}')][len(meters) - 1]
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(runtime.store, "emit", lambda *a, **k: None)
    monkeypatch.setattr(runtime.usage, "record_tool", lambda meter, **k: tools_seen.append((meter["role"], k)))
    tb = ToolBox(tmp_path, "builder", ["read_file", "finish"])
    runtime.loop("p", "builder:TKT-1", [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}], tb)
    assert set(meters[0]) == {runtime.usage.INSTRUCTIONS}
    assert set(meters[1]) == {runtime.usage.INSTRUCTIONS, runtime.usage.REPLIES, "read_file"}
    assert meters[1]["read_file"] > meters[1][runtime.usage.INSTRUCTIONS]
    (role, first), (_, last) = tools_seen
    assert role == "builder:TKT-1" and first["tool"] == "read_file" and first["output"] > 50 and not first["error"]
    assert last["tool"] == "finish"
