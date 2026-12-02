"""Persistent chat sessions, stored in the repo under .loopsmith/sessions/.

Modes:
  requirements – interview the user and maintain the requirements spec through tools
  ask          – read-only Q&A about the code, plan and status
  build        – interactive coding with the builder's tools (acceptance files stay locked)
"""
import json
import threading
import traceback

from . import config, guidance, pipeline, store
from .agent import loop
from .tools import ToolBox

MODES = ("requirements", "ask", "build")

REQ_CHAT = """You are a senior requirements engineer running an interactive elicitation session with the user.
Goal: a complete, unambiguous, testable requirements specification for the project.

How to work:
- Ask focused questions, at most 3 at a time, prioritised by impact (users, inputs/outputs, edge cases, errors,
  constraints, platforms, non-functional needs, how it will be run and deployed).
- As soon as something is clear, write it with upsert_requirement. Keep requirements atomic; acceptance
  criteria must be concrete and observable (commands, outputs, exit codes, HTTP responses, files).
- verification = automated whenever a script can check it; review only for judgement calls.
- Point out contradictions, gaps and risky assumptions. Suggest requirements the user may have missed.
- Save lasting decisions, constraints and domain facts with save_knowledge.
- If the project already has code, inspect it with the file tools before asking about things you can read.
- After changing requirements, briefly summarise what changed (ids) and ask the next questions."""

ASK_CHAT = """You are an expert engineer answering questions about this project. You have read-only access to the
workspace and may run read-only commands (tests, builds, inspection). Be concrete; cite files and lines.
Save lasting decisions or facts the user tells you with save_knowledge."""

BUILD_CHAT = pipeline.BUILDER_SYSTEM + """

You are in an interactive session: do what the user asks, then reply in plain text with what you did and the
results you observed. Ask when a request is ambiguous. Save lasting decisions with save_knowledge."""

_running: dict[str, threading.Event] = {}


def _context(p: dict) -> str:
    ws = store.workspace(p["id"])
    tree = ToolBox(ws, "reviewer", ["list_files"]).t_list_files(".", 2)
    reqs = pipeline._all_reqs(p) or "(none yet)"
    plan = ""
    if p.get("plan"):
        plan = f"\n\nSTACK: {p['plan'].get('stack')}\nCONTRACT:\n{p['plan']['contract'][:4000]}"
    status = f"\n\nSTATUS: {p['status']} — {p.get('phase_detail', '')} (iteration {p['iteration']})"
    return (f"PROJECT: {p['name']}\n{p['description']}\n\nREQUIREMENTS:\n{reqs}{plan}{status}"
            f"{store.knowledge_context(p['id'])}{pipeline._notes(p)}{guidance.prompt(p, 'builder')}\n\nFILES:\n{tree}")


def _req_hooks(pid: str):
    def list_requirements():
        return pipeline._all_reqs(store.load(pid)) or "(no requirements yet)"

    def upsert_requirement(title=None, acceptance_criteria=None, id=None, description=None, verification=None,
                           priority=None):
        p = store.load(pid)
        reqs = [dict(r) for r in p["requirements"]]
        given = {"title": title, "description": description, "verification": verification, "priority": priority,
                 "acceptance_criteria": pipeline.normalize_criteria(acceptance_criteria)
                 if acceptance_criteria is not None else None}
        given = {k: v for k, v in given.items() if v not in (None, "", [])}
        if verification is not None and verification not in ("automated", "review"):
            return "error: verification must be 'automated' or 'review'"
        if id and any(r["id"] == id for r in reqs):
            # Partial update: fields the model leaves out keep their current value.
            reqs = [{**r, **given} if r["id"] == id else r for r in reqs]
            new = {"id": id, "title": given.get("title") or next(r["title"] for r in reqs if r["id"] == id)}
        else:
            if not given.get("title") or not given.get("acceptance_criteria"):
                return "error: a new requirement needs title and acceptance_criteria"
            nums = [int(r["id"].split("-")[1]) for r in reqs if r["id"].startswith("REQ-") and r["id"][4:].isdigit()]
            new = {"id": f"REQ-{max(nums, default=0) + 1}", "description": "", "verification": "automated",
                   "priority": "must", **given}
            reqs.append(new)
        pipeline.set_requirements(pid, reqs)
        store.emit(pid, "requirements", f"{new['id']} saved: {new['title']}")
        saved = next(r for r in store.load(pid)["requirements"] if r["id"] == new["id"])
        return (f"saved {new['id']} ({saved['verification']}, {saved['priority']}, "
                f"{len(saved['acceptance_criteria'])} acceptance criteria)")

    def delete_requirement(id):
        p = store.load(pid)
        reqs = [r for r in p["requirements"] if r["id"] != id]
        if len(reqs) == len(p["requirements"]):
            return f"error: no requirement {id}"
        pipeline.set_requirements(pid, reqs)
        return f"deleted {id}"

    return {"list_requirements": list_requirements, "upsert_requirement": upsert_requirement,
            "delete_requirement": delete_requirement}


def _toolbox(pid: str, mode: str) -> ToolBox:
    hooks = {"save_knowledge": lambda name, content: f"saved knowledge/{store.write_knowledge(pid, name, content, commit=False)}"}
    ws = store.workspace(pid)
    if mode == "requirements":
        hooks.update(_req_hooks(pid))
        return ToolBox(ws, "reviewer", ["list_requirements", "upsert_requirement", "delete_requirement",
                                        "save_knowledge", "list_files", "read_file", "search"], hooks)
    if mode == "ask":
        return ToolBox(ws, "reviewer", ["list_files", "read_file", "search", "run_command", "save_knowledge"], hooks)
    hooks.update(pipeline.phase_tool_hooks(pid))
    return ToolBox(ws, "builder", ["list_files", "read_file", "write_file", "edit_file", "search", "run_command",
                                   "run_tests", "run_app", "run_quality", "save_knowledge"], hooks,
                   path_check=pipeline.path_checker(pid))


def send(pid: str, sid: str, text: str) -> None:
    if pipeline.is_running(pid):
        raise RuntimeError("the build loop is running; stop it or wait before chatting")
    if sid in _running:
        raise RuntimeError("this session is still answering")
    s = store.load_session(pid, sid)
    s["messages"].append({"role": "user", "content": text})
    s["busy"] = True
    s["closed"] = False  # writing to a finished chat reopens it
    store.save_session(pid, s)
    ev = threading.Event()
    _running[sid] = ev
    threading.Thread(target=_turn, args=(pid, sid, ev), daemon=True).start()


def stop(sid: str):
    if sid in _running:
        _running[sid].set()


def _turn(pid: str, sid: str, ev: threading.Event):
    s = store.load_session(pid, sid)
    try:
        p = store.load(pid)
        system = {"requirements": REQ_CHAT, "ask": ASK_CHAT, "build": BUILD_CHAT}[s["mode"]]
        messages = [{"role": "system", "content": f"{system}\n\n=== CURRENT PROJECT STATE ===\n{_context(p)}"}]
        messages += s["messages"]

        def persist():
            s["messages"] = messages[1:]
            store.save_session(pid, s)

        res = loop(pid, f"chat-{s['mode']}", messages, _toolbox(pid, s["mode"]), mode="chat",
                   max_steps=40, should_stop=ev.is_set, meter={"session": sid}, on_step=persist,
                   tag={"session": sid})
        if not res["ok"]:
            messages.append({"role": "assistant", "content": f"_(stopped: {res['result']})_"})
        s["messages"] = messages[1:]
        if s["title"].endswith(" chat") and s["messages"]:
            first = next((m["content"] for m in s["messages"] if m["role"] == "user"), "")
            s["title"] = first[:60] or s["title"]
    except Exception as e:  # noqa: BLE001
        s["messages"].append({"role": "assistant", "content": f"**Error:** {e}"})
        store.emit(pid, "error", f"chat: {e}\n{traceback.format_exc()[-1500:]}", session=sid)
    finally:
        s["busy"] = False
        store.save_session(pid, s)
        _running.pop(sid, None)
        store.git_commit(pid, f"session {s['mode']}: {s['title'][:50]}")
        store.emit(pid, "chat_done", "", session=sid)
