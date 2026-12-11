"""Tool-calling agent loop tuned for slow, small local models.

Two modes:
  task  – autonomous; runs until a terminal tool (finish / submit_verdict) is called.
  chat  – conversational; runs tools until the model answers in plain text or puts questions to the user (ask_user),
          then hands back to the user.
"""
import json
import time
import uuid

from ..core import config, llm, store, usage
from ..workspace import leases
from .tools import ToolBox

NUDGE = ("You did not call a tool. Continue working by calling a tool. "
         "When the task is fully done and verified, call `{term}`.")
MALFORMED = ("Your last reply contained a tool call the server could not parse (malformed XML). Call the tool "
             "again: write every parameter exactly once and close each one; list values are plain text, one item "
             "per line.")
MALFORMED_RETRIES = 2
WRAP_UP = ("{left} tool steps left before your step limit. Start nothing new: make what you changed work, then call "
           "`{term}` and say what is done and what is still open.")
LAST_CALL = ("Step limit reached. Call `{term}` now: report what is done, what you verified and what is still open. "
             "The next run continues from your report and your changes.")
REPEATABLE = {"read_file", "list_files", "search", "run_tests", "run_quality", "read_task", "read_comments"}
SAME = "[same output as your earlier {name} call above: nothing changed]"


def _malformed_tool_call(e: Exception) -> bool:
    """Ollama rejects a reply whose tool call it cannot parse with HTTP 500 'XML syntax error ...'."""
    return isinstance(e, llm.LLMError) and "XML syntax error" in str(e)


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


FILE_WRITES = ("write_file", "edit_file")


def _calls_by_id(messages) -> dict[str, tuple[str, dict]]:
    out = {}
    for m in messages:
        for c in m.get("tool_calls") or []:
            if c.get("id"):
                out[c["id"]] = (c["function"]["name"], _parse_args(c["function"].get("arguments")))
    return out


def _norm(path) -> str:
    p = str(path or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def _current_reads(messages) -> set[int]:
    """Indexes of the tool messages that hold the latest read of a file (per line range) which the agent has not
    written or edited since: what it would otherwise read again."""
    calls = _calls_by_id(messages)
    latest: dict[tuple, int] = {}
    for i, m in enumerate(messages):
        if m["role"] != "tool" or m["content"].startswith("["):
            continue
        name, args = calls.get(m.get("tool_call_id", ""), ("", {}))
        path = _norm(args.get("path"))
        if name == "read_file" and not m["content"].startswith("error"):
            latest[(path, args.get("start_line"), args.get("end_line"))] = i
        elif name in FILE_WRITES and not m["content"].startswith("error"):
            for key in [k for k in latest if k[0] == path]:
                del latest[key]
    return set(latest.values())


def context_split(messages) -> dict[str, int]:
    """How the prompt splits (estimated tokens): task and instructions, the agent's own replies and tool arguments,
    and each tool's outputs (app/core/usage.py)."""
    calls = _calls_by_id(messages)
    out: dict[str, int] = {}
    for m in messages:
        if m["role"] == "tool":
            key = calls.get(m.get("tool_call_id", ""), ("tool", {}))[0]
        elif m["role"] == "assistant":
            key = usage.REPLIES
        else:
            key = usage.INSTRUCTIONS
        out[key] = out.get(key, 0) + len(json.dumps(m)) // 3
    return out


def _elide_output(m: dict) -> None:
    first = m["content"].splitlines()[0][:160] if m["content"] else ""
    m["content"] = f"[earlier output, {len(m['content'])} chars, elided to save tokens; re-run if needed] {first}"


def _elide_payloads(m: dict) -> None:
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


def _lean(messages, keep_tail: int = 6):
    """Token saver for the BUILDER only (never test-writers or reviewers).

    Every step re-sends the whole conversation, and old file contents dominate it: files the agent wrote (they sit
    in its own tool-call arguments), files it read, long command outputs. Once the history passes a soft threshold,
    shrink everything older than the last few messages to one-line summaries in ONE pass, except the latest read of
    each file the agent has not changed since (eliding those only made it read them again, and edit from memory).
    Those go too, oldest first, only while the history stays above the threshold. Doing it rarely and in bulk keeps
    the conversation prefix identical between passes, so the model server can reuse its prompt cache.
    """
    soft = int(config.CONTEXT_BUDGET * 0.5)
    if _estimate_tokens(messages) < soft:
        return
    keep = _current_reads(messages)
    old = range(2, max(2, len(messages) - keep_tail))
    for i in old:
        m = messages[i]
        if m["role"] == "tool" and i not in keep and not m["content"].startswith("[") and len(m["content"]) > 400:
            _elide_output(m)
        elif m["role"] == "assistant":
            _elide_payloads(m)
    for i in sorted(keep):
        if _estimate_tokens(messages) < soft * 0.7:
            return
        if i in old and len(messages[i]["content"]) > 400:
            _elide_output(messages[i])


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


def _chat(pid, role, tag, messages, tools: ToolBox, model, meter, only: str = "") -> dict:
    """One model call (only: offer just that tool). A reply with a malformed tool call is asked for again
    (MALFORMED_RETRIES times); the nudge is removed again afterwards so it never shows up in a stored chat."""
    schemas = [d for d in tools.schemas if d["function"]["name"] == only] if only else tools.schemas
    meter["context"] = context_split(messages)
    for attempt in range(MALFORMED_RETRIES + 1):
        try:
            reply = llm.chat(messages, tools=schemas, model=model, meter=meter)
        except llm.LLMError as e:
            if not _malformed_tool_call(e) or attempt == MALFORMED_RETRIES:
                raise
            store.emit(pid, "warn", f"malformed tool call, asking the model again ({attempt + 1}/{MALFORMED_RETRIES})",
                       role=role, **tag)
            messages.append({"role": "user", "content": MALFORMED})
            continue
        if attempt:
            messages[:] = [m for m in messages if m.get("content") != MALFORMED]
        return reply
    raise AssertionError("unreachable")


def loop(pid: str, role: str, messages: list[dict], tools: ToolBox, *, mode: str = "task",
         model: str | None = None, max_steps: int | None = None, should_stop=lambda: False,
         terminal: str = "finish", meter: dict | None = None, on_step=None, tag: dict | None = None,
         lean: bool = False, remind=None, last_call: bool = False) -> dict:
    """Mutates `messages` in place. Returns {'ok', 'tool', 'result'} (and 'step_limit' when the run got there).
    remind(): called after every step; text it returns is put to the agent as a user message (e.g. a status update
    that is due). A task is told when its last steps begin (WRAP_UP); last_call: at the step limit it gets one more
    call that offers only the terminal tool, so the work so far is reported (and checked) instead of thrown away.
    The run is a sandbox holder: its first command requests the sandbox of its workspace, which it keeps until the
    run ends (app/workspace/leases.py)."""
    with leases.acting_as(pid, role, should_stop):
        return _loop(pid, role, messages, tools, mode=mode, model=model, max_steps=max_steps, should_stop=should_stop,
                     terminal=terminal, meter=meter, on_step=on_step, tag=tag, lean=lean, remind=remind,
                     last_call=last_call)


def wrap_up_at(limit: int) -> int:
    """How many steps before the limit a task is told to wrap up."""
    return max(3, limit // 10)


def _repeat(seen: dict, name: str, args: dict, out: str, message: dict) -> str:
    """The output to send back: a short pointer when a read-only call returns exactly what an earlier one did and
    that output is still in the conversation (not elided)."""
    if name not in REPEATABLE:
        return out
    key = f"{name}:{json.dumps(args, sort_keys=True, default=str)}"
    prev = seen.get(key)
    if prev is not None and prev["content"] == out and len(out) > 200:
        return SAME.format(name=name)
    seen[key] = message
    return out


def _loop(pid: str, role: str, messages: list[dict], tools: ToolBox, *, mode: str, model: str | None,
          max_steps: int | None, should_stop, terminal: str, meter: dict | None, on_step, tag: dict | None,
          lean: bool, remind, last_call: bool) -> dict:
    tag = tag or {}
    meter = {"pid": pid, "role": role, **(meter or {})}
    nudges = 0
    limit = max_steps or config.MAX_AGENT_STEPS
    seen: dict[str, dict] = {}
    for step in range(limit):
        if should_stop():
            return {"ok": False, "tool": None, "result": "stopped by user"}
        if mode == "task" and limit - step == wrap_up_at(limit) and terminal in tools.names:
            messages.append({"role": "user", "content": WRAP_UP.format(left=limit - step, term=terminal)})
        if lean:
            _lean(messages)
        _compact(messages)
        reply = _chat(pid, role, tag, messages, tools, model, meter)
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
        done = _run_calls(pid, role, tag, reply, calls, tools, messages, seen, on_step, meter)
        if done is not None:  # task: finish / submit_verdict; chat: ask_user ends the turn
            return done
        note = remind() if remind else None
        if note:
            messages.append({"role": "user", "content": note})
    if last_call and mode == "task" and terminal in tools.names and not should_stop():
        final = _last_call(pid, role, tag, messages, tools, model, meter, terminal)
        if final is not None:
            return {**final, "step_limit": True}
    return {"ok": False, "tool": None, "result": f"step limit ({limit}) reached", "step_limit": True}


def _run_calls(pid: str, role: str, tag: dict, reply: dict, calls: list[dict], tools: ToolBox, messages: list[dict],
               seen: dict, on_step, meter: dict) -> dict | None:
    """Run the reply's tool calls in order; the result once a terminal tool succeeded, else None."""
    for call in calls:
        call.setdefault("id", uuid.uuid4().hex[:12])
        call.setdefault("type", "function")
        name = call["function"]["name"]
        args = _parse_args(call["function"].get("arguments"))
        if name == "finish" and not args.get("summary") and (reply["content"] or "").strip():
            # Some models write the report as text and call finish({}); take the text instead of looping forever.
            args = {k: v for k, v in args.items() if k != "__invalid__"} | {"summary": reply["content"].strip()}
        shown = {k: (v[:300] + "…" if isinstance(v, str) and len(v) > 300 else v) for k, v in args.items()}
        store.emit(pid, "tool", f"{name}({json.dumps(shown)})", role=role, tool=name, **tag)
        t0 = time.time()
        if "__invalid__" in args:
            out, done = "error: arguments were not valid JSON. Try again.", False
        else:
            out, done = tools.execute(name, args)
        ms = int((time.time() - t0) * 1000)
        store.emit(pid, "tool_result", out[:2000], role=role, tool=name, **tag)
        message = {"role": "tool", "tool_call_id": call["id"], "content": out}
        message["content"] = _repeat(seen, name, args, out, message)
        messages.append(message)
        usage.record_tool(meter, tool=name, ms=ms, output=len(message["content"]) // 3, error=out.startswith("error"))
        if on_step:
            on_step()
        if done:
            return {"ok": True, "tool": name, "result": out}
    return None


def _last_call(pid: str, role: str, tag: dict, messages: list[dict], tools: ToolBox, model: str | None,
               meter: dict, terminal: str) -> dict | None:
    """The step limit is reached: one call offering only the terminal tool. Its result, or None when the model
    did not call it."""
    messages.append({"role": "user", "content": LAST_CALL.format(term=terminal)})
    reply = _chat(pid, role, tag, messages, tools, model, meter, only=terminal)
    messages.append(reply)
    call = next((c for c in reply.get("tool_calls") or [] if c["function"]["name"] == terminal), None)
    if call is None:
        return None
    call.setdefault("id", uuid.uuid4().hex[:12])
    call.setdefault("type", "function")
    args = _parse_args(call["function"].get("arguments"))
    if not args.get("summary") and (reply["content"] or "").strip():
        args = {k: v for k, v in args.items() if k != "__invalid__"} | {"summary": reply["content"].strip()}
    out, done = tools.execute(terminal, args)
    store.emit(pid, "tool", f"{terminal}(…) at the step limit", role=role, tool=terminal, **tag)
    messages.append({"role": "tool", "tool_call_id": call["id"], "content": out})
    return {"ok": True, "tool": terminal, "result": out} if done else None


def run_agent(pid: str, role: str, system: str, task: str, tools: ToolBox, **kw) -> dict:
    messages = [{"role": "system", "content": system}, {"role": "user", "content": task}]
    return loop(pid, role, messages, tools, mode="task", **kw)
