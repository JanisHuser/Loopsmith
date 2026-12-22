import json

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


def test_a_reply_cut_off_before_its_tool_call_is_not_asked_for_again(monkeypatch, tmp_path):
    cut = {"role": "assistant", "content": "Here is the whole file: ...", "cut_off": True}
    sent = scripted(monkeypatch, [cut, {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "finish", "arguments": '{"summary": "done"}'}}]}])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "write it"}]
    runtime.loop("p", "builder:T1", messages, ToolBox(tmp_path, "builder", ["finish"]), mode="task",
                 terminal="finish")
    assert sent[1][-1]["content"] == runtime.CUT_OFF  # not "you did not call a tool"
    assert all("cut_off" not in m for m in sent[1])  # never sent back to the server


LLAMA_CPP_500 = llm.LLMError(
    'LLM HTTP 500: {"error":{"code":500,"message":"Failed to parse tool call arguments as JSON: '
    '[json.exception.parse_error.101] parse error at line 1, column 24001: syntax error while parsing value - '
    'invalid string: missing closing quote"}}')


def test_a_tool_call_cut_off_at_the_output_limit_is_asked_again(monkeypatch, tmp_path):
    """llama.cpp's wording: a write_file whose content ran past LLM_MAX_TOKENS. The run goes on, and the model is
    told to write a long file in parts."""
    sent = scripted(monkeypatch, [LLAMA_CPP_500, {"role": "assistant", "content": "Done."}])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "write it"}]
    res = runtime.loop("p", "chat-build", messages, ToolBox(tmp_path, "reviewer", ["list_files"]), mode="chat")
    assert res["result"] == "Done."
    assert "cut off at the output limit" in sent[1][-1]["content"] and "edit_file" in sent[1][-1]["content"]


CUT_OFF = '{"path": "a.py", "old": "\\"\\"\\"\\nRecipe Service'


def strict_server(monkeypatch, replies):
    """Like llama.cpp: every request whose history holds a tool call with unreadable arguments is an HTTP 500."""
    sent = scripted(monkeypatch, replies)
    answer = llm.chat

    def chat(messages, **kw):
        for m in messages:
            for c in m.get("tool_calls") or []:
                try:
                    assert isinstance(json.loads(c["function"]["arguments"]), dict)
                except ValueError:
                    raise LLAMA_CPP_500 from None
        return answer(messages, **kw)

    monkeypatch.setattr(llm, "chat", chat)
    return sent


def test_a_cut_off_call_does_not_poison_the_rest_of_the_run(monkeypatch, tmp_path):
    sent = strict_server(monkeypatch, [call("edit_file", CUT_OFF), call("finish", '{"summary": "ok"}')])
    tb = ToolBox(tmp_path, "builder", ["edit_file", "finish"])
    res = runtime.loop("p", "builder:TKT-12", [{"role": "user", "content": "t"}], tb)
    assert res["ok"] and len(sent) == 2
    told = sent[1][-1]
    assert told["role"] == "tool" and "cut off" in told["content"] and "several small edits" in told["content"]


def test_a_stored_chat_with_a_cut_off_call_goes_on(monkeypatch, tmp_path):
    strict_server(monkeypatch, [{"role": "assistant", "content": "Hello."}])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}, call("edit_file", CUT_OFF),
                {"role": "tool", "tool_call_id": "edit_file", "content": "error"}, {"role": "user", "content": "go on"}]
    res = runtime.loop("p", "chat-build", messages, ToolBox(tmp_path, "builder", ["edit_file"]), mode="chat")
    assert res["result"] == "Hello."


def test_repair_keeps_what_was_run_and_leaves_valid_calls_alone():
    messages = [call("a", '{"x":1}'), call("b", 'sure: {"x": 2} ok'), call("c", "[1]"), call("d", "")]
    runtime._repair_calls(messages)
    assert [m["tool_calls"][0]["function"]["arguments"] for m in messages] == ['{"x":1}', '{"x": 2}', "{}", "{}"]


def test_a_cut_off_last_call_is_refused_not_a_crash(monkeypatch, tmp_path):
    scripted(monkeypatch, [call("finish", CUT_OFF)])
    messages = [{"role": "user", "content": "t"}]
    res = runtime._last_call("p", "r", {}, messages, ToolBox(tmp_path, "builder", ["finish"]), None, {}, "finish")
    assert res is None and "cut off" in messages[-1]["content"]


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


CHECKPOINT_TEXT = {"role": "assistant", "content": "Changes made: a.py\nNext steps:\n1. test it"}


def test_a_task_checkpoints_is_told_to_wrap_up_and_reports_at_the_step_limit(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_STEP_ROUNDS", "1")
    offered = recorded(monkeypatch, [call("list_files")] * 7 + [CHECKPOINT_TEXT] + [call("list_files")] * 3
                       + [call("finish", '{"summary": "half done"}')])
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}]
    res = runtime.loop("p", "builder:TKT-1", messages, tb, max_steps=10, last_call=True)
    assert res == {"ok": True, "tool": "finish", "result": "half done", "step_limit": True,
                   "checkpoint": CHECKPOINT_TEXT["content"]}
    users = [m["content"] for m in messages if m["role"] == "user"][1:]
    # at 90% of the limit (3 steps before 10): the checkpoint first, then the wrap-up, once each
    assert users[0].startswith("CHECKPOINT (3 tool steps left") and "Next steps:" in users[0]
    assert users[1] == runtime.WRAP_UP.format(left=3, term="finish")
    assert offered[-1] == ["finish"] and offered[0] == ["list_files", "finish"]
    assert tb.report["summary"] == "half done"


def test_without_a_last_call_or_a_finish_the_step_limit_is_a_failure(monkeypatch, tmp_path):
    recorded(monkeypatch, [call("list_files")] * 5)
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    res = runtime.loop("p", "b", [{"role": "user", "content": "t"}], tb, max_steps=5)
    assert res == {"ok": False, "tool": None, "result": "step limit (5) reached", "step_limit": True}
    monkeypatch.setenv("AGENT_STEP_ROUNDS", "1")
    recorded(monkeypatch, [call("list_files")] * 2 + [CHECKPOINT_TEXT] + [call("list_files")] * 3
             + [{"role": "assistant", "content": "still working"}])
    res = runtime.loop("p", "b", [{"role": "user", "content": "t"}], tb, max_steps=5, last_call=True)
    assert not res["ok"] and res["step_limit"] and res["checkpoint"] == CHECKPOINT_TEXT["content"]


def test_at_the_step_limit_a_reporting_run_compacts_to_its_checkpoint_and_gets_another_round(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_STEP_ROUNDS", "2")
    round_cp = {"role": "assistant", "content": "Changes made: b.py\nNext steps:\n1. finish"}
    recorded(monkeypatch, [call("list_files")] * 4 + [round_cp] + [call("finish", '{"summary": "done"}')])
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}]
    res = runtime.loop("p", "builder:TKT-1", messages, tb, max_steps=4, last_call=True)
    assert res == {"ok": True, "tool": "finish", "result": "done", "checkpoint": round_cp["content"]}
    # the history of round 1 is gone: the task, the checkpoint, the note on round 2, then round 2's steps
    assert messages[:2] == [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}]
    assert messages[2]["content"] == runtime.COMPACTED.format(summary=round_cp["content"])
    assert messages[3]["content"] == runtime.NEXT_ROUND.format(n=2, rounds=2, limit=4, term="finish")
    assert [m["role"] for m in messages[4:]] == ["assistant", "tool"]


def test_without_a_checkpoint_the_next_round_keeps_its_history(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_STEP_ROUNDS", "2")
    # round 2 is the last: with a limit of 3 its checkpoint and wrap-up come right away
    recorded(monkeypatch, [call("list_files")] * 3 + [{"role": "assistant", "content": ""}, CHECKPOINT_TEXT]
             + [call("finish", '{"summary": "done"}')])
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    messages = [{"role": "user", "content": "t"}]
    res = runtime.loop("p", "builder:TKT-1", messages, tb, max_steps=3, last_call=True)
    assert res == {"ok": True, "tool": "finish", "result": "done", "checkpoint": CHECKPOINT_TEXT["content"]}
    assert sum(1 for m in messages if m["role"] == "tool") == 4  # round 1's outputs are still there


def test_runs_without_last_call_get_one_round_and_no_checkpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_STEP_ROUNDS", "3")
    recorded(monkeypatch, [call("list_files")] * 10)
    tb = ToolBox(tmp_path, "reviewer", ["list_files", "submit_verdict"])
    messages = [{"role": "user", "content": "t"}]
    res = runtime.loop("p", "qa:TKT-1", messages, tb, max_steps=10, terminal="submit_verdict")
    assert res == {"ok": False, "tool": None, "result": "step limit (10) reached", "step_limit": True}
    assert not any(m["role"] == "user" and m["content"].startswith("CHECKPOINT") for m in messages)


def test_at_90_percent_of_the_context_budget_a_task_compacts_to_its_checkpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTEXT_BUDGET", "2000")
    (tmp_path / "a.py").write_text("x = 1\n" * 1000)
    cp = {"role": "assistant", "content": "Key facts: a.py is long\nNext steps:\n1. finish"}
    offered = recorded(monkeypatch, [tool_call("read_file", '{"path": "a.py"}', "r1"), cp,
                                     call("finish", '{"summary": "ok"}')])
    tb = ToolBox(tmp_path, "builder", ["read_file", "finish"])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}]
    res = runtime.loop("p", "builder:TKT-1", messages, tb)
    assert res == {"ok": True, "tool": "finish", "result": "ok", "checkpoint": cp["content"]}
    assert messages[2] == {"role": "user", "content": runtime.COMPACTED.format(summary=cp["content"])}
    assert offered[1] == ["read_file", "finish"]  # the same tools offered: the prompt prefix stays the same
    assert not any(m["role"] == "tool" and "x = 1" in m["content"] for m in messages)


def test_a_loaded_skill_survives_the_compaction(tmp_path):
    from app.project.skills import Skill
    tb = ToolBox(tmp_path, "builder", ["finish"])
    tb.offer({"debugging": Skill("debugging", "when stuck", "Find the root cause.")}, set())
    tb.execute("use_skill", {"name": "debugging"})
    content = runtime._compacted("Goal: x", tb)["content"]
    assert content.startswith(runtime.COMPACTED_MARK) and "Goal: x" in content and "Find the root cause." in content


def test_a_second_compaction_replaces_the_first_checkpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTEXT_BUDGET", "2000")
    (tmp_path / "a.py").write_text("x = 1\n" * 1000)
    cp1 = {"role": "assistant", "content": "Next steps:\n1. read a.py again"}
    cp2 = {"role": "assistant", "content": "Next steps:\n1. finish"}
    recorded(monkeypatch, [tool_call("read_file", '{"path": "a.py"}', "r1"), cp1,
                           tool_call("read_file", '{"path": "a.py", "start_line": 2}', "r2"), cp2,
                           call("finish", '{"summary": "ok"}')])
    tb = ToolBox(tmp_path, "builder", ["read_file", "finish"])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}]
    runtime.loop("p", "builder:TKT-1", messages, tb)
    assert messages[:3] == [{"role": "system", "content": "s"}, {"role": "user", "content": "t"},
                            {"role": "user", "content": runtime.COMPACTED.format(summary=cp2["content"])}]
    assert not any(cp1["content"] in str(m["content"]) for m in messages)  # checkpoints never pile up


def test_no_compaction_when_the_task_itself_fills_the_context(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTEXT_BUDGET", "2000")
    offered = recorded(monkeypatch, [call("list_files"), call("finish", '{"summary": "ok"}')])
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "t" * 6000}]
    res = runtime.loop("p", "builder:TKT-1", messages, tb)
    assert res["result"] == "ok" and len(offered) == 2  # no checkpoint call in between
    assert not any(str(m["content"]).startswith("CHECKPOINT") for m in messages)


def test_a_chat_is_never_compacted_to_a_checkpoint(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTEXT_BUDGET", "100")
    recorded(monkeypatch, [{"role": "assistant", "content": "answer"}])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "q" * 400},
                {"role": "assistant", "content": "a" * 400}, {"role": "user", "content": "q2"}]
    runtime.loop("p", "chat", messages, ToolBox(tmp_path, "reviewer", []), mode="chat")
    assert [m["content"][:1] for m in messages] == ["s", "q", "a", "q", "a"]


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


def test_a_finish_refused_at_the_step_limit_ends_the_run_unfinished(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_STEP_ROUNDS", "1")
    recorded(monkeypatch, [call("list_files")] * 2 + [CHECKPOINT_TEXT] + [call("list_files")] * 3
             + [call("finish", '{"summary": "done"}')])
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    tb.finish_gate = lambda: (False, "error: finish refused: REQ-1 check: FAIL")
    res = runtime.loop("p", "builder:TKT-1", [{"role": "user", "content": "t"}], tb, max_steps=5, last_call=True)
    assert not res["ok"] and res["step_limit"] and res["checkpoint"] == CHECKPOINT_TEXT["content"]
    assert tb.report == {}  # nothing goes to QA: the ticket is retried from its checkpoint


def test_a_run_ends_as_failed_once_finish_was_refused_too_often(monkeypatch, tmp_path):
    scripted(monkeypatch, [call("finish", '{"summary": "done"}')] * 2 + [call("finish", '{"summary": "never"}')])
    tb = ToolBox(tmp_path, "builder", ["finish"])
    tb.finish_gate = lambda: (False, "error: finish refused: tests: FAIL")
    tb.max_refusals = 2
    res = runtime.loop("p", "builder:TKT-8", [{"role": "user", "content": "t"}], tb)
    assert not res["ok"] and res["result"].startswith("finish refused 2 times in this run")


PASSED = call("submit_verdict", '{"passed": true, "evidence": "it runs"}')


def judge(monkeypatch, tmp_path, replies, **kw):
    """A judge's run: its result, the tools offered on each call, and its conversation."""
    offered = recorded(monkeypatch, replies)
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}]
    res = runtime.loop("p", "qa:TKT-1", messages, ToolBox(tmp_path, "reviewer", ["read_file", "submit_verdict"]),
                       terminal="submit_verdict", verdict=True, **kw)
    return res, offered, messages


def test_a_judge_out_of_steps_gives_its_verdict(monkeypatch, tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    reads = [tool_call("read_file", '{"path": "a.py"}', f"r{i}") for i in range(4)]
    silent = {"role": "assistant", "content": "It looks fine to me."}
    res, offered, messages = judge(monkeypatch, tmp_path, [*reads, silent, PASSED], max_steps=4)
    assert res["tool"] == "submit_verdict" and '"passed": true' in res["result"] and res["step_limit"]
    assert offered[-2:] == [["submit_verdict"]] * 2  # asked again when it only talked
    assert not any("make what you changed work" in str(m["content"]) for m in messages)


def test_a_judge_whose_context_is_full_again_decides_instead_of_starting_over(monkeypatch, tmp_path):
    monkeypatch.setenv("CONTEXT_BUDGET", "2500")
    (tmp_path / "a.py").write_text("x = 1\n" * 1000)
    notes = {"role": "assistant", "content": "Question: done?\nChecked: a.py\nStill to check: nothing"}
    read = [tool_call("read_file", '{"path": "a.py"}', f"r{i}") for i in range(2)]
    res, offered, messages = judge(monkeypatch, tmp_path, [read[0], notes, read[1], notes, PASSED], max_steps=30)
    assert res["tool"] == "submit_verdict" and offered[-1] == ["submit_verdict"] and len(offered) == 5
    assert "Do not start over" in messages[2]["content"] and "you fix nothing" in messages[2]["content"]


def test_a_judge_that_never_decides_has_no_verdict(monkeypatch, tmp_path):
    silent = {"role": "assistant", "content": "hm"}
    res, offered, _ = judge(monkeypatch, tmp_path, [dict(silent) for _ in range(4 + runtime.VERDICT_CALLS)])
    assert res["tool"] is None and not res["ok"] and len(offered) == 4 + runtime.VERDICT_CALLS


def test_every_run_is_recorded(monkeypatch, tmp_path):
    from app.core import store
    from app.domain import runs
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(runs, "_counters", {})
    (tmp_path / "p" / "ws").mkdir(parents=True)
    call = {"id": "c1", "type": "function", "function": {"name": "list_files", "arguments": "{}"}}
    scripted(monkeypatch, [{"role": "assistant", "content": "", "tool_calls": [call]},
                           {"role": "assistant", "content": "Done."}])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "hi"}]
    runtime.loop("p", "chat-requirements", messages, ToolBox(tmp_path / "p" / "ws", "reviewer", ["list_files"]),
                 mode="chat", tag={"session": "s1"})
    [row] = runs.read("p")
    assert row["role"] == "chat-requirements" and row["session"] == "s1" and row["outcome"] == "finished"
    assert row["tools"] == {"list_files": 1} and row["steps"] == 1


# ---- no progress ends a worker's run (docs/build-loop-redesign.md §7)
def test_two_refused_finishes_for_the_same_reason_end_the_run_as_no_progress(monkeypatch, tmp_path):
    scripted(monkeypatch, [call("finish", '{"summary": "done"}'), call("list_files"),
                           call("finish", '{"summary": "done now"}'), call("finish", '{"summary": "never"}')])
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    tb.finish_gate = lambda: (False, "error: finish refused:\nFAILED tests/test_a.py::test_x - assert 1 == 2")
    res = runtime.loop("p", "leaf:TKT-3", [{"role": "user", "content": "t"}], tb)
    assert res["no_progress"] and not res["ok"] and res["tool"] is None
    assert res["result"].startswith("no progress: finish was refused twice in a row for the same reason "
                                    "(tests/test_a.py::test_x)")
    assert "assert 1 == 2" in res["result"]  # what it found, for the next step of the ladder


def test_refused_finishes_for_other_reasons_are_progress(monkeypatch, tmp_path):
    scripted(monkeypatch, [call("finish", '{"summary": "a"}'), call("finish", '{"summary": "b"}'),
                           call("finish", '{"summary": "c"}')])
    refusals = ["error: finish refused:\nFAILED tests/test_a.py::test_x",
                "error: finish refused:\nFAILED tests/test_a.py::test_y"]
    tb = ToolBox(tmp_path, "builder", ["finish"])
    tb.finish_gate = lambda: (False, refusals.pop(0)) if refusals else (True, "all checks pass")
    res = runtime.loop("p", "builder:TKT-3", [{"role": "user", "content": "t"}], tb)
    assert res["ok"] and res["result"] == "c"


def test_fifteen_steps_without_a_change_or_a_new_test_result_end_the_run(monkeypatch, tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    write = call("write_file", json.dumps({"path": "b.py", "content": "y = 2\n"}))
    reads = [tool_call("read_file", '{"path": "a.py"}', f"r{i}") for i in range(30)]
    scripted(monkeypatch, [*reads[:10], write, *reads[10:]])
    tb = ToolBox(tmp_path, "builder", ["read_file", "write_file", "finish"])
    res = runtime.loop("p", "builder:TKT-3", [{"role": "user", "content": "t"}], tb, max_steps=40)
    assert res["no_progress"] and res["result"].startswith(
        f"no progress: {runtime.IDLE_STEPS} tool steps without a file change, a new test result or anything new read")
    assert "No tests were run" in res["result"]
    assert tb.changes == 1  # the write in between counted: 10 + 1 + 15 steps


def test_a_new_test_result_is_progress_the_same_one_is_not(tmp_path):
    tb = ToolBox(tmp_path, "builder", ["run_tests", "finish"])
    watch = runtime.Progress()
    assert not watch.after("run_tests", "tests: FAIL 3", tb) and watch.idle == 0
    for _ in range(runtime.IDLE_STEPS - 1):
        assert not watch.after("run_tests", "tests: FAIL 3", tb)
    why = watch.after("run_tests", "tests: FAIL 3", tb)
    assert why and "Latest test result:\nrun_tests: tests: FAIL 3" in why
    watch.idle = 0
    assert not watch.after("run_tests", "tests: FAIL 2", tb) and watch.idle == 0


def test_after_a_compaction_reading_the_code_again_is_no_idling(monkeypatch, tmp_path):
    """The recipe manager's TKT-137: compacted to its checkpoint, the run read the files it had worked on again and
    was ended as idle 80 seconds later, 15 tool steps without a change. What it read before is gone with the
    history, so the count starts again and a file it had read is new once more; a test result is not."""
    tb = ToolBox(tmp_path, "builder", ["read_file", "run_tests", "finish"])
    watch = runtime.Progress()
    assert not watch.after("read_file", "1| x = 1", tb) and not watch.after("run_tests", "tests: FAIL 3", tb)
    for _ in range(runtime.IDLE_STEPS - 1):
        assert not watch.after("read_file", "1| x = 1", tb)
    watch.forgot()
    assert watch.idle == 0 and not watch.read
    assert not watch.after("read_file", "1| x = 1", tb) and watch.idle == 0  # new to the run again
    assert not watch.after("run_tests", "tests: FAIL 3", tb) and watch.idle == 1  # said before, and in the checkpoint
    # in a run: the compaction at 90 % of the context resets the count
    monkeypatch.setenv("CONTEXT_BUDGET", "2000")
    (tmp_path / "a.py").write_text("x = 1\n" * 1000)
    seen = []
    forgot = runtime.Progress.forgot
    monkeypatch.setattr(runtime.Progress, "forgot", lambda self: (seen.append(len(self.read)), forgot(self))[1])
    scripted(monkeypatch, [tool_call("read_file", '{"path": "a.py"}', "r1"),
                           {"role": "assistant", "content": "Key facts: a.py is long"},
                           call("finish", '{"summary": "ok"}')])
    messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "t"}]
    assert runtime.loop("p", "builder:TKT-1", messages, tb)["ok"] and seen == [1]


def test_a_failing_test_result_seen_before_says_so(monkeypatch, tmp_path):
    """Of 335 test runs of the recipe manager's 8B leaf runs 206 returned a result the run already had: one run
    edited the same string 14 times and got the same SyntaxError of its test file each time."""
    watch = runtime.Progress()
    fail = "tests: FAIL (`pytest tests/t.py` exit 4)\nE   SyntaxError: unterminated string\n=== 1 error in {}s ==="
    assert watch.same_result("run_tests", fail.format("0.05")) == ""
    again = watch.same_result("run_tests", fail.format("0.07"))  # another duration is the same result
    assert "THE SAME FAILURE AS BEFORE (2. time in this run" in again and "start_line, end_line" in again
    assert "(3. time" in watch.same_result("run_tests", fail.format("0.04"))
    assert watch.same_result("run_tests", fail.format("0.05").replace("unterminated", "another")) == ""
    assert watch.same_result("run_tests", "tests: PASS (`pytest` exit 0)") == ""
    assert watch.same_result("run_tests", "tests: PASS (`pytest` exit 0)") == ""  # passing twice is no failure
    assert watch.same_result("read_file", fail) == "" and watch.same_result("read_file", fail) == ""
    # in a run: the second identical result carries the note, the first does not
    (tmp_path / "a.py").write_text("x = 1\n")
    sent = scripted(monkeypatch, [call("run_tests"), call("run_tests"), call("finish", '{"summary": "s"}')])
    tb = ToolBox(tmp_path, "builder", ["run_tests", "finish"])
    monkeypatch.setattr(tb, "t_run_tests", lambda target="": fail.format("0.01"), raising=False)
    runtime.loop("p", "builder:TKT-3", [{"role": "user", "content": "t"}], tb, max_steps=5)
    results = [m["content"] for m in sent[-1] if m["role"] == "tool"]
    assert "THE SAME FAILURE" not in results[0] and "THE SAME FAILURE AS BEFORE (2. time" in results[1]


def test_the_same_test_result_with_another_duration_or_one_seen_before_is_no_progress(tmp_path):
    """TKT-11's leaf ran the same failing test 35 times in 35 seconds: each "in 0.1Xs" looked like a new result."""
    tb = ToolBox(tmp_path, "builder", ["run_tests", "finish"])
    watch = runtime.Progress()
    out = "ERROR: not found: tests/t.py::test_x\n=== 1 warning in {}s === (0:00:0{}) at 11:19:{}"
    assert not watch.after("run_tests", out.format("0.11", 1, 10), tb) and watch.idle == 0
    for i in range(runtime.IDLE_STEPS - 1):
        assert not watch.after("run_tests", out.format(f"0.{12 + i}", i % 10, 20 + i), tb)
    assert "steps without" in watch.after("run_tests", out.format("0.9", 9, 59), tb)
    watch = runtime.Progress()
    for text in ("tests: FAIL 3", "tests: FAIL 2"):
        assert not watch.after("run_tests", text, tb) and watch.idle == 0
    assert not watch.after("run_tests", "tests: FAIL 3", tb) and watch.idle == 1  # flipped back: nothing new
    assert not watch.after("run_checks", "tests: FAIL 3", tb) and watch.idle == 0  # another tool's result is


def test_the_same_failure_with_an_object_at_another_address_is_no_new_result(tmp_path):
    """TKT-59's leaf ran one failing test 20 times to the step limit: 19 of the results counted as new."""
    tb = ToolBox(tmp_path, "builder", ["run_tests", "finish"])
    watch = runtime.Progress()
    out = "tests: FAIL\nself = <src.app.utils.conversion.UnitConverter object at 0x{}>\nE   assert 236.588 == 240"
    assert not watch.after("run_tests", out.format("73674f4e4860"), tb) and watch.idle == 0
    assert not watch.after("run_tests", out.format("7f1c2a9be510"), tb) and watch.idle == 1
    assert "THE SAME FAILURE AS BEFORE" not in watch.same_result("run_tests", out.format("73674f4e4860"))
    assert "THE SAME FAILURE AS BEFORE (2. time" in watch.same_result("run_tests", out.format("7f1c2a9be510"))
    assert not watch.after("run_tests", out.format("7f1c2a9be510").replace("236.588", "0x10"), tb) and watch.idle == 0


def test_the_same_failure_with_a_mock_of_another_id_is_no_new_result(tmp_path):
    """The 30B ran TKT-23's failing test for an hour: each result named a Mock with a new id."""
    watch = runtime.Progress()
    out = ("tests: FAIL\nresult = <Mock name='mock.query().filter().all()' id='{}'>\n"
           "E   TypeError: object of type 'Mock' has no len()")
    assert watch.same_result("run_tests", out.format("138462931")) == ""
    assert "THE SAME FAILURE AS BEFORE (2. time" in watch.same_result("run_tests", out.format("130534983"))


def test_a_test_run_through_the_shell_is_held_to_the_same_rule(tmp_path):
    """89 test runs of the 30B's runs that ended at the step limit went through run_command."""
    watch = runtime.Progress()
    failed = "exit code: 1\nFAILED tests/test_a.py::test_x - assert 500 == 200\n1 failed, 3 passed in 0.31s"
    assert watch.same_result("run_command", failed) == ""
    assert "THE SAME FAILURE AS BEFORE (2. time" in watch.same_result("run_command", failed.replace("0.31s", "0.29s"))
    passed = "exit code: 0\n4 passed in 0.30s"
    assert watch.same_result("run_command", passed) == watch.same_result("run_command", passed) == ""
    other = "exit code: 1\nls: cannot access 'x': No such file or directory"
    assert watch.same_result("run_command", other) == watch.same_result("run_command", other) == ""


def test_only_workers_runs_are_held_to_the_no_progress_rule():
    assert runtime.watches_progress("leaf:TKT-1", "task", "finish")
    assert runtime.watches_progress("builder:TKT-1", "task", "finish")
    assert runtime.watches_progress("fixer:REQ-1", "task", "finish")
    assert not runtime.watches_progress("qa:TKT-1", "task", "submit_verdict")
    assert not runtime.watches_progress("chat-build", "chat", "finish")


def test_a_run_without_progress_is_recorded_as_such():
    from app.domain import runs
    assert runs.outcome({"ok": False, "tool": None, "result": "no progress: x", "no_progress": True},
                        "finish") == "no_progress"
    assert "no_progress" in runs.OUTCOMES


# ---- a run stays on one model server (core/workers.py, core/swap.py)
def test_a_run_is_placed_for_all_its_calls_and_on_the_mac_takes_no_gpu_turn(monkeypatch, tmp_path):
    from app.core import config, swap, workers
    mac = "http://mac.local:11434/v1"
    config.update({"LLM_SWAP": True, "LLM_PARALLEL": 1, "LLM_WORKERS": f"{mac} model=small roles=leaf"})
    monkeypatch.setattr(swap, "arbiter", swap.Arbiter())
    seen = []

    def chat(messages, tools=None, model=None, meter=None):
        seen.append((workers.placement_for(meter["role"]).worker.url, dict(swap.state()["running"])))
        return call("list_files") if len(seen) < 3 else call("finish", '{"summary": "ok"}')
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(runtime.store, "emit", lambda *a, **k: None)
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    with workers.placed("leaf:T0"):  # the GPU's one slot is taken
        assert runtime.loop("p", "leaf:T1", [{"role": "user", "content": "t"}], tb)["ok"]
    assert seen == [(mac, {})] * 3
    seen.clear()
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    with workers.only_default():  # the loop keeps this one off the slow worker
        assert runtime.loop("p", "leaf:T2", [{"role": "user", "content": "t"}], tb)["ok"]
    assert seen == [(config.LLM_BASE_URL, {config.model_for("leaf:T2"): 1})] * 3


def test_reading_what_the_run_has_not_seen_is_progress_up_to_a_limit(tmp_path):
    """TKT-15's last rung read twelve files it had not opened and was ended as idle after 26 seconds."""
    tb = ToolBox(tmp_path, "builder", ["read_file", "finish"])
    watch = runtime.Progress()
    for i in range(runtime.IDLE_STEPS + 3):
        assert not watch.after("read_file", f"1| module {i}", tb) and watch.idle == 0
    assert not watch.after("read_file", "1| module 0", tb) and watch.idle == 1  # a re-read is not
    assert not watch.after("read_file", "already in your context (TKT-15 bundle): a.py", tb) and watch.idle == 2
    for i in range(100, 100 + runtime.NEW_READS):
        watch.after("read_file", f"1| module {i}", tb)
    assert watch.idle > 0 and len(watch.read) == runtime.NEW_READS  # reading for ever still ends the run


def test_a_call_repeated_word_for_word_is_told_so_the_third_time(monkeypatch, tmp_path):
    ls = '{"path": "."}'
    recorded(monkeypatch, [tool_call("list_files", ls, "l1"), tool_call("list_files", ls, "l2"),
                           tool_call("list_files", ls, "l3"), tool_call("list_files", '{"path": "db"}', "l4"),
                           tool_call("list_files", ls, "l5"), call("finish", '{"summary": "ok"}')])
    (tmp_path / "db").mkdir()
    (tmp_path / "db" / "a.py").write_text("x = 1\n")
    tb = ToolBox(tmp_path, "builder", ["list_files", "finish"])
    messages = [{"role": "user", "content": "t"}]
    runtime.loop("p", "b", messages, tb)
    out = {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}
    assert "REPEATING YOURSELF" not in out["l1"] + out["l2"]
    assert "same list_files call for the 3. time" in out["l3"] and "write_file" in out["l3"]
    assert "REPEATING YOURSELF" not in out["l4"] + out["l5"]  # another call in between: counted from one again


def test_the_same_refused_edit_between_other_calls_is_told_so_the_third_time(monkeypatch, tmp_path):
    edit = '{"path": "a.txt", "old": "nothing like it", "new": "x"}'
    read = '{"path": "a.txt"}'
    recorded(monkeypatch, [tool_call("edit_file", edit, "e1"), tool_call("read_file", read, "r1"),
                           tool_call("edit_file", edit, "e2"), tool_call("read_file", read, "r2"),
                           tool_call("edit_file", edit, "e3"), call("finish", '{"summary": "ok"}')])
    (tmp_path / "a.txt").write_text("fastapi==0.115.0\n")
    tb = ToolBox(tmp_path, "builder", ["read_file", "edit_file", "finish"])
    messages = [{"role": "user", "content": "t"}]
    runtime.loop("p", "b", messages, tb)
    out = {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}
    assert out["e1"].startswith("error") and "REPEATING YOURSELF" not in out["e1"] + out["e2"] + out["r2"]
    assert "same edit_file call for the 3. time" in out["e3"] and "copy one whole line" in out["e3"]
