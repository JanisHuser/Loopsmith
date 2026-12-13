import json

import httpx
import pytest

from app.core.providers import anthropic
from app.core.providers.base import LLMError, Unreachable


class W:
    url = anthropic.DEFAULT_URL
    key = ""


BODY = {
    "model": "claude-x", "temperature": 0.3, "max_tokens": 1000,
    "messages": [
        {"role": "system", "content": "You are a builder."},
        {"role": "system", "content": "Guidance: keep it small."},
        {"role": "user", "content": "Fix calc.py"},
        {"role": "assistant", "content": "Reading it.", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "calc.py"}'}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "def add(a, b): return a - b"},
        {"role": "user", "content": "Status update due."},
    ],
    "tools": [{"type": "function", "function": {"name": "read_file", "description": "Read a file",
                                                "parameters": {"type": "object", "properties": {"path": {}}}}}],
}


def test_a_call_becomes_a_messages_request():
    req = anthropic.to_request(BODY)
    assert req["system"][0]["text"] == "You are a builder.\n\nGuidance: keep it small."
    assert [t["role"] for t in req["messages"]] == ["user", "assistant", "user"]  # alternating
    assistant = req["messages"][1]["content"]
    assert assistant[0] == {"type": "text", "text": "Reading it."}
    assert assistant[1] == {"type": "tool_use", "id": "c1", "name": "read_file", "input": {"path": "calc.py"}}
    result, update = req["messages"][2]["content"]  # the tool result and the next user message share one turn
    assert result == {"type": "tool_result", "tool_use_id": "c1", "content": "def add(a, b): return a - b"}
    assert update["text"] == "Status update due."
    assert req["tools"] == [{"name": "read_file", "description": "Read a file", "cache_control": {"type": "ephemeral"},
                             "input_schema": {"type": "object", "properties": {"path": {}}}}]
    assert req["tool_choice"] == {"type": "auto"} and req["max_tokens"] == 1000


def test_system_tools_and_the_conversation_so_far_are_cached():
    req = anthropic.to_request(BODY)
    assert req["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert req["messages"][-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in req["messages"][-1]["content"][0]  # one breakpoint per request part


def test_images_are_passed_on():
    body = {"model": "m", "messages": [{"role": "user", "content": [
        {"type": "text", "text": "this mockup"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]}]}
    blocks = anthropic.to_request(body)["messages"][0]["content"]
    assert blocks[1]["source"] == {"type": "base64", "media_type": "image/png", "data": "AAAA"}


def test_a_reply_becomes_an_assistant_message_with_usage():
    out = anthropic.from_response({
        "content": [{"type": "text", "text": "Fixing."},
                    {"type": "tool_use", "id": "t1", "name": "edit_file", "input": {"path": "calc.py"}}],
        "stop_reason": "tool_use",
        "usage": {"input_tokens": 10, "cache_read_input_tokens": 900, "output_tokens": 20}})
    msg = out["choices"][0]["message"]
    assert msg["content"] == "Fixing." and msg["tool_calls"][0]["id"] == "t1"
    assert json.loads(msg["tool_calls"][0]["function"]["arguments"]) == {"path": "calc.py"}
    assert out["usage"] == {"prompt_tokens": 910, "completion_tokens": 20}


def test_complete_posts_to_the_messages_api(monkeypatch):
    sent = {}

    def post(url, json=None, headers=None, timeout=None):
        sent.update(url=url, body=json, headers=headers)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "ok"}], "usage": {}},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(anthropic.httpx, "post", post)
    out = anthropic.complete(BODY, W(), "sk-test", 180, 900)
    assert out["choices"][0]["message"]["content"] == "ok"
    assert sent["url"] == "https://api.anthropic.com/v1/messages"
    assert sent["headers"]["x-api-key"] == "sk-test" and sent["headers"]["anthropic-version"] == anthropic.VERSION


def test_errors(monkeypatch):
    monkeypatch.setattr(anthropic.httpx, "post", lambda url, **kw: httpx.Response(
        429, text="rate limited", request=httpx.Request("POST", url)))
    with pytest.raises(LLMError, match="429"):
        anthropic.complete(BODY, W(), "k", 0, 10)

    def down(url, **kw):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(anthropic.httpx, "post", down)
    with pytest.raises(Unreachable):
        anthropic.complete(BODY, W(), "k", 0, 10)
