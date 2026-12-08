"""Live view of model calls for the Debug page: what each worker sends to the model and what streams back.

In memory only (a restart clears it). `llm.chat` opens a record per call, the stream reader feeds it the output as it
arrives, and the call closes it with its token counts. The last KEEP finished calls stay visible.
"""
import itertools
import threading
import time
from collections import deque

KEEP = 40
PREVIEW = 240  # characters of input/output shown in the call list

_lock = threading.Lock()
_ids = itertools.count(1)
_active: dict[int, dict] = {}
_done: deque[dict] = deque(maxlen=KEEP)


def begin(meter: dict | None, model: str, messages: list[dict], tools: int = 0) -> int:
    m = meter or {}
    cid = next(_ids)
    rec: dict = {"id": cid, "pid": m.get("pid") or "", "role": m.get("role") or "",
                 "session": m.get("session") or "", "iteration": m.get("iteration"), "model": model, "tools": tools,
                 "started": time.time(), "ended": None,
                 "messages": list(messages), "output": [], "calls": {}, "first_token": None, "error": "",
                 "note": "", "prompt": 0, "completion": 0, "estimated": True}
    with _lock:
        _active[cid] = rec
    return cid


def stream(cid: int, text: str = "", calls: dict | None = None) -> None:
    """Called by the stream reader for every chunk; `calls` is the reader's live tool-call dict (kept by reference)."""
    rec = _active.get(cid)
    if rec is None:
        return
    if (text or calls) and rec["first_token"] is None:
        rec["first_token"] = time.time()
    if text:
        rec["output"].append(text)
    if calls is not None:
        rec["calls"] = calls


def restart(cid: int, note: str) -> None:
    """The call is sent again (after a stall): drop the partial output, keep a note why."""
    rec = _active.get(cid)
    if rec is not None:
        rec.update(output=[], calls={}, first_token=None, note=note)


def end(cid: int, *, content: str | None = None, tool_calls: list | None = None, prompt: int = 0,
        completion: int = 0, estimated: bool = True, error: str = "") -> None:
    with _lock:
        rec = _active.pop(cid, None)
        if rec is None:
            return
        if content is not None:
            rec["output"] = [content]
        if tool_calls is not None:
            rec["calls"] = dict(enumerate(tool_calls))
        rec.update(ended=time.time(), prompt=prompt, completion=completion, estimated=estimated, error=error)
        _done.appendleft(rec)


def _text(rec: dict) -> str:
    return "".join(rec["output"])


def _calls(rec: dict) -> list[dict]:
    try:
        items = sorted(dict(rec["calls"]).items())
    except RuntimeError:  # the stream reader added a call while we copied; take it next poll
        return []
    return [{"name": c.get("function", {}).get("name", ""), "arguments": c.get("function", {}).get("arguments", "")}
            for _, c in items]


def _out_tokens(rec: dict) -> int:
    if rec["completion"]:
        return rec["completion"]
    return (len(_text(rec)) + sum(len(c["arguments"]) for c in _calls(rec))) // 4  # rough while streaming


def _last_input(rec: dict) -> str:
    for m in reversed(rec["messages"]):
        if m.get("role") in ("user", "tool") and isinstance(m.get("content"), str):
            return m["content"]
    return ""


def _summary(rec: dict, now: float) -> dict:
    end_t = rec["ended"] or now
    gen_s = end_t - (rec["first_token"] or rec["started"])  # a non-streamed reply: the whole call
    out_toks = _out_tokens(rec)
    out = _text(rec)
    return {"id": rec["id"], "pid": rec["pid"], "role": rec["role"], "session": rec["session"],
            "iteration": rec["iteration"], "model": rec["model"], "started": rec["started"], "ended": rec["ended"],
            "active": rec["ended"] is None, "elapsed_s": round(end_t - rec["started"], 1),
            "wait_s": round((rec["first_token"] or end_t) - rec["started"], 1),
            "messages": len(rec["messages"]), "prompt": rec["prompt"], "completion": rec["completion"],
            "out_tokens": out_toks, "tok_per_s": round(out_toks / gen_s, 1) if gen_s > 0.2 else 0,
            "error": rec["error"], "note": rec["note"], "input_preview": _last_input(rec)[-PREVIEW:],
            "output_preview": out[-PREVIEW:], "tool_names": [c["name"] for c in _calls(rec)]}


def snapshot(pid: str | None = None) -> dict:
    now = time.time()
    with _lock:
        active = list(_active.values())
        done = list(_done)
    keep = (lambda r: r["pid"] == pid) if pid else (lambda r: True)
    return {"active": [_summary(r, now) for r in sorted(active, key=lambda r: r["started"]) if keep(r)],
            "recent": [_summary(r, now) for r in done if keep(r)]}


def detail(cid: int, since: int = 0) -> dict:
    """Full input and the output so far. `since` = number of input messages the caller already has."""
    with _lock:
        rec = _active.get(cid) or next((r for r in _done if r["id"] == cid), None)
    if rec is None:
        raise FileNotFoundError(cid)
    out = _summary(rec, time.time())
    out.update(messages_total=len(rec["messages"]), input=rec["messages"][since:], output=_text(rec),
               tool_calls=_calls(rec))
    return out


def clear() -> None:
    with _lock:
        _done.clear()


def forget_session(sid: str) -> None:
    """Drop the finished calls of a deleted chat (their messages hold the chat's content)."""
    with _lock:
        keep = [r for r in _done if r["session"] != sid]
        _done.clear()
        _done.extend(keep)
