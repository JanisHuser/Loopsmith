"""Tool-calling agent loop tuned for slow, small local models.

Two modes:
  task  – autonomous; runs until a terminal tool (finish / submit_verdict) is called.
  chat  – conversational; runs tools until the model answers in plain text, then hands back to the user.
"""
import json
import uuid

from . import config, llm, store
from .tools import ToolBox

NUDGE = ("You did not call a tool. Continue working by calling a tool. "
         "When the task is fully done and verified, call `{term}`.")


def _estimate_tokens(messages) -> int:
    return sum(len(json.dumps(m)) for m in messages) // 3


def _compact(messages):
    """Hard limit for every agent: elide old tool outputs when the conversation outgrows the context budget."""
    if _estimate_tokens(messages) < config.CONTEXT_BUDGET:
        return
    for m in messages[2:-8]:
        if m["role"] == "tool" and not m["content"].startswith("[elided"):
            m["content"] = "[elided to save context; re-run the tool if you need it again]"
            if _estimate_tokens(messages) < config.CONTEXT_BUDGET * 0.7:
                return


BULKY_ARGS = ("content", "new", "old")  # write_file / edit_file payloads


def _lean(messages, keep_tail: int = 6):
    """Token saver for the BUILDER only (never test-writers or reviewers).

    Every step re-sends the whole conversation, and old file contents dominate it: files the agent wrote (they sit
    in its own tool-call arguments), files it read, long command outputs. Once the history passes a soft threshold,
    shrink everything older than the last few messages to one-line summaries in ONE pass. Doing it rarely and in
    bulk keeps the conversation prefix identical between passes, so the model server can reuse its prompt cache.
    The agent can always re-read a file it still needs.
    """
    soft = int(config.CONTEXT_BUDGET * 0.5)
    if _estimate_tokens(messages) < soft:
        return
    for m in messages[2:-keep_tail]:
        if m["role"] == "tool" and not m["content"].startswith("[") and len(m["content"]) > 400:
            first = m["content"].splitlines()[0][:160] if m["content"] else ""
            m["content"] = f"[earlier output, {len(m['content'])} chars, elided to save tokens; re-run if needed] {first}"
        elif m["role"] == "assistant":
            for c in m.get("tool_calls") or []:
                try:
                    args = json.loads(c["function"].get("arguments") or "{}")
                except (json.JSONDecodeError, TypeError):
                    continue
                changed = False
                for k in BULKY_ARGS:
                    v = args.get(k)
                    if isinstance(v, str) and len(v) > 300:
                        args[k] = f"[{len(v.splitlines())} lines elided]"
                        changed = True
                if changed:
                    c["function"]["arguments"] = json.dumps(args)


def _parse_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        try:
            return llm.extract_json(raw)
        except ValueError:
            return {"__invalid__": raw}


def loop(pid: str, role: str, messages: list[dict], tools: ToolBox, *, mode: str = "task",
         model: str | None = None, max_steps: int | None = None, should_stop=lambda: False,
         terminal: str = "finish", meter: dict | None = None, on_step=None, tag: dict | None = None,
         lean: bool = False) -> dict:
    """Mutates `messages` in place. Returns {'ok', 'tool', 'result'}."""
    tag = tag or {}
    meter = {"pid": pid, "role": role, **(meter or {})}
    nudges = 0
    for _ in range(max_steps or config.MAX_AGENT_STEPS):
        if should_stop():
            return {"ok": False, "tool": None, "result": "stopped by user"}
        if lean:
            _lean(messages)
        _compact(messages)
        reply = llm.chat(messages, tools=tools.schemas, model=model, meter=meter)
        calls = reply.get("tool_calls") or []
        if reply["content"]:
            store.emit(pid, "agent", reply["content"], role=role, **tag)
        messages.append(reply)
        if on_step:
            on_step()
        if not calls:
            if mode == "chat":
                return {"ok": True, "tool": None, "result": reply["content"]}
            nudges += 1
            if nudges > 3:
                return {"ok": False, "tool": None, "result": reply["content"] or "agent stopped calling tools"}
            messages.append({"role": "user", "content": NUDGE.format(term=terminal)})
            continue
        nudges = 0
        for call in calls:
            call.setdefault("id", uuid.uuid4().hex[:12])
            call.setdefault("type", "function")
            name = call["function"]["name"]
            args = _parse_args(call["function"].get("arguments"))
            shown = {k: (v[:300] + "…" if isinstance(v, str) and len(v) > 300 else v) for k, v in args.items()}
            store.emit(pid, "tool", f"{name}({json.dumps(shown)})", role=role, tool=name, **tag)
            if "__invalid__" in args:
                out, done = "error: arguments were not valid JSON. Try again.", False
            else:
                out, done = tools.execute(name, args)
            store.emit(pid, "tool_result", out[:2000], role=role, tool=name, **tag)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": out})
            if on_step:
                on_step()
            if done and mode == "task":
                return {"ok": True, "tool": name, "result": out}
    return {"ok": False, "tool": None, "result": f"step limit ({max_steps or config.MAX_AGENT_STEPS}) reached"}


def run_agent(pid: str, role: str, system: str, task: str, tools: ToolBox, **kw) -> dict:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": task}]
    return loop(pid, role, messages, tools, mode="task", **kw)
