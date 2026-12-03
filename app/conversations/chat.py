"""Persistent chat sessions, stored in the repo under .loopsmith/sessions/.

Modes:
  requirements – interview the user and maintain the requirements spec through tools
  ask          – read-only Q&A about the code, plan and status
  build        – interactive coding with the builder's tools (acceptance files stay locked)
  mockup       – design UI mockups (HTML screens in docs/mockups/) and revise them from the user's markups
  implementation – progress reports of a running build loop (app/implementation.py); the user can ask about them
"""
import json
import threading
import traceback

from ..loop import discovery, pipeline
from ..core import guidance, store
from . import implementation
from ..project import lifecycle, mockups, notes, stories
from ..agents.runtime import loop
from ..agents.tools import ToolBox

# Every conversation shows "Waiting for you" after a turn unless the assistant says nothing is open.
INPUT_RULE = """- Waiting for the user: after your turn the conversation shows "Waiting for you" unless you call
  mark_no_input_needed. Call it yourself, without asking, whenever your reply asks no question and leaves nothing
  for the user to decide (e.g. no open questions are left, you handed over or started something, you only reported
  results). If you do ask something, do not call it; if you called it and then need an answer after all, call
  mark_input_needed."""

MODES = ("requirements", "ask", "build", implementation.MODE, "mockup")

REQ_CHAT = """You are the Thinker: product discovery in an interactive elicitation session with the user.
Goal: understand what the user actually wants to achieve, before anyone jumps into implementation, and capture
it as a product concept plus user stories (value for a user) with their requirements (verifiable facts).

How to work:
- Discuss and refine the idea. Find the underlying problem and goals. Challenge assumptions constructively and
  suggest alternatives, improvements and features the user may have missed.
- Ask focused questions, at most 3 at a time, prioritised by impact (users, inputs/outputs, edge cases, errors,
  constraints, platforms, non-functional needs, how it will be run and deployed).
- Keep the product concept current with update_concept: problem, goals, functionality, constraints,
  open_questions, and decisions. A decision goes in ONLY when the user made or approved it. Never silently decide
  important product questions: ask, or list them under open_questions.
- When a piece of functionality is clear, write it as a user story with upsert_story: title, as_a / i_want /
  so_that, edge cases, and acceptance_criteria (concrete and observable: commands, outputs, exit codes, HTTP
  responses, files), which become a requirement linked to the story. Qualities that apply across features
  (performance, security, platforms) are requirements of their own: upsert_requirement with
  kind=non_functional. The Realist later completes, splits and scores everything.
- Save lasting decisions, constraints and domain facts with save_knowledge.
- If the project already has code, inspect it with the file tools before asking about things you can read.
- After changes, briefly summarise what changed and ask the next questions.
- Handover: once the problem, goals and functionality are clear and every open question is answered or the user
  explicitly accepts it as open, ask the user whether to hand the concept over to the Realist. When they agree
  ("ready", "go ahead", "yes"), call hand_over_to_realist right away, then tell them what happens next. Never
  hand over without their agreement, and do not keep asking questions once they say they are ready.
- Implementation: once user stories exist and the user asks to start building ("start implementing", "build it",
  "let's implement"), call start_implementation right away. It starts the build loop and opens an Implementation
  conversation with the progress. Never start it without their request, and if it returns an error, explain it.
""" + INPUT_RULE

IMPL_CHAT = """You are the project's progress reporter in the Implementation conversation. The build loop is running
(or has run) in the background and posts its progress here as your earlier messages. Answer the user's questions
about that progress, the plan, the code and the verification status. You have read-only access to the workspace.
Be short and concrete. If the user wants a change, tell them to add it as a change request or to discuss it in
a Requirements conversation; save lasting decisions they tell you with save_knowledge.
""" + INPUT_RULE

ASK_CHAT = """You are an expert engineer answering questions about this project. You have read-only access to the
workspace and may run read-only commands (tests, builds, inspection). Be concrete; cite files and lines.
Save lasting decisions or facts the user tells you with save_knowledge.
""" + INPUT_RULE

MOCKUP_CHAT = """You are the UI designer: you create mockups of the product's screens and revise them with the user.
A mockup is ONE self-contained, static HTML document (inline <style>, no scripts, no external files or fonts) that
shows a screen as it should look: real labels, realistic sample data, the important states (empty, error, selected)
side by side when they matter. It is a design reference for the builder, not the implementation.

How to work:
- Base screens on the user stories and requirements; ask (at most 3 questions) when the purpose of a screen is unclear.
- Create a screen with save_mockup (short kebab-case name, a title, the story ids it serves). One screen per mockup.
- The user marks places on the rendered screen. Each markup has a number, a comment, its position on the page and
  the elements it covers. To revise: read_mockup, change exactly what the markups ask for (keep everything else as it
  is), save the whole document again with save_mockup and list the markup numbers you addressed in `resolved`.
- Markups describe what the user SEES. Every change must be visible in the rendered screen: renaming classes or
  restructuring markup that looks the same is not a change. Read the comment the way a user means it (e.g. "one
  grid for all functions" on a page of function graphs means one shared plot, not a CSS grid). When a comment can mean
  different things, ask before you save. save_mockup reports what visibly changed; if it says nothing did, fix that.
- The user checks every addressed markup and may send it back ("SENT BACK"): then your last attempt was not what they
  meant, so do something clearly different or ask.
- Clean, accessible design: clear hierarchy, consistent spacing, enough contrast, readable at 1280 px wide.
- After saving, tell the user in one or two sentences what changed and what you would suggest next.
- Save lasting design decisions (colours, layout conventions) with save_knowledge.
""" + INPUT_RULE

BUILD_CHAT = pipeline.BUILDER_SYSTEM + """

You are in an interactive session: do what the user asks, then reply in plain text with what you did and the
results you observed. Ask when a request is ambiguous. Save lasting decisions with save_knowledge.
""" + INPUT_RULE

_running: dict[str, threading.Event] = {}


def _context(p: dict) -> str:
    ws = store.workspace(p["id"])
    tree = ToolBox(ws, "reviewer", ["list_files"]).t_list_files(".", 2)
    reqs = pipeline._all_reqs(p) or "(none yet)"
    sts = pipeline._all_stories(p) or "(none yet)"
    concept = discovery.concept_text(p.get("concept")) or "(none yet)"
    plan = ""
    if p.get("plan"):
        plan = f"\n\nSTACK: {p['plan'].get('stack')}\nCONTRACT:\n{p['plan']['contract'][:4000]}"
    status = f"\n\nSTATUS: {p['status']} — {p.get('phase_detail', '')} (iteration {p['iteration']})"
    return (f"PROJECT: {p['name']}\n{p['description']}\n\nPRODUCT CONCEPT:\n{concept}\n\nUSER STORIES:\n{sts}\n\nREQUIREMENTS:\n{reqs}{plan}{status}"
            f"{notes.context(p['id'])}{mockups.context(p['id'])}{pipeline._notes(p)}{guidance.prompt(p, 'builder')}"
            f"\n\nFILES:\n{tree}")


def _input_hooks(turn: dict):
    """The assistant marks whether its turn leaves the user something to answer (default: it does)."""
    def mark_no_input_needed(reason=""):
        turn["needs_input"] = False
        return "noted: the conversation no longer shows 'Waiting for you'. Finish your reply."

    def mark_input_needed(question=""):
        turn["needs_input"] = True
        return "noted: the conversation shows 'Waiting for you'."
    return {"mark_no_input_needed": mark_no_input_needed, "mark_input_needed": mark_input_needed}


def _req_hooks(pid: str, sid: str | None = None, turn: dict | None = None):
    def list_requirements():
        p = store.load(pid)
        out = [f"USER STORIES:\n{pipeline._all_stories(p) or '(none yet)'}",
               f"REQUIREMENTS:\n{pipeline._all_reqs(p) or '(none yet)'}"]
        return "\n\n".join(out)

    def upsert_story(id=None, title=None, as_a=None, i_want=None, so_that=None, requirements=None,
                     acceptance_criteria=None, edge_cases=None):
        p = store.load(pid)
        sts = [dict(x) for x in p.get("stories") or []]
        cur = next((x for x in sts if x["id"] == id), None) if id else None
        if cur is None and not (title or i_want):
            return "error: a new story needs a title (or i_want)"
        links = stories.ids(requirements) if requirements is not None else list((cur or {}).get("requirements") or [])
        crit = pipeline.normalize_criteria(acceptance_criteria) if acceptance_criteria else []
        if crit:  # a new requirement holding the acceptance criteria, linked to the story
            rid = stories.next_id(p["requirements"], "REQ")
            pipeline.set_requirements(pid, [*p["requirements"], {"id": rid, "title": title or (cur or {}).get(
                "title") or i_want, "acceptance_criteria": crit, "verification": "automated", "priority": "must"}])
            links.append(rid)
        st = cur or {"id": "", "story": {}}
        if cur is None:
            sts.append(st)
        given = {"as_a": as_a, "i_want": i_want, "so_that": so_that}
        st["story"] = {**(st.get("story") or {}), **{k: v for k, v in given.items() if v}}
        if title:
            st["title"] = title
        if edge_cases is not None:
            st["edge_cases"] = stories.lines(edge_cases)
        st["requirements"] = list(dict.fromkeys(links))
        p = pipeline.set_stories(pid, sts)
        saved = next((x for x in p["stories"] if x["id"] == id), None) if id else p["stories"][-1]
        store.emit(pid, "requirements", f"{saved['id']} saved: {saved['title']}")
        return (f"saved {saved['id']} (requirements: {', '.join(saved['requirements']) or 'none'}"
                + (f"; still missing: {', '.join(saved['missing'])}" if saved.get("missing") else "") + ")")

    def upsert_requirement(title=None, acceptance_criteria=None, id=None, description=None, verification=None,
                           priority=None, kind=None):
        p = store.load(pid)
        reqs = [dict(r) for r in p["requirements"]]
        given = {"title": title, "description": description, "verification": verification, "priority": priority,
                 "acceptance_criteria": pipeline.normalize_criteria(acceptance_criteria)
                 if acceptance_criteria is not None else None,
                 "kind": stories.kind(kind) if kind else None}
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

    def update_concept(**fields):
        p = store.load(pid)
        concept = discovery.normalize_concept(p.get("concept"))
        for k, v in fields.items():
            # an empty list (or "") clears a list field: that is how the Thinker closes the last open questions
            if k in discovery.CONCEPT_KEYS and v is not None and (k != "problem" or str(v).strip()):
                concept[k] = str(v).strip() if k == "problem" else stories.lines(v)
        p = store.load(pid)
        p["concept"] = concept
        if lifecycle.stage(p) == "idea":
            lifecycle.set_stage(p, "discovery", "Thinker started the product concept", "thinker")
        store.save(p)
        store.emit(pid, "concept", "Product concept updated: " + ", ".join(k for k in fields if k in concept))
        return "concept saved:\n" + discovery.concept_text(concept)

    def hand_over_to_realist(note=""):
        p = store.load(pid)
        if not any(discovery.normalize_concept(p.get("concept")).values()):
            return "error: there is no product concept yet. Write it with update_concept first."
        if pipeline.is_running(pid):
            return "error: a job is already running for this project; hand over when it has finished."
        lifecycle.log(p, "decision", "Thinker hands the product concept to the Realist"
                      + (f": {note}" if note else ""), "thinker")
        store.save(p)
        pipeline.refine_requirements(pid)  # the Realist runs in the background
        if turn is not None:  # nothing left to answer here: the next step is the Realist's
            turn["needs_input"] = False
        store.emit(pid, "concept", "Thinker → Realist: the product concept is handed over")
        return ("Handed over. The Realist is now turning the product concept into scored user stories in the "
                "background; they appear in the story list in a moment. Tell the user that, and that the next step "
                "is to review the stories and then run the loop. Do not call more tools.")

    return {"hand_over_to_realist": hand_over_to_realist, "start_implementation": _start_hook(pid, sid, turn),
            "upsert_story": upsert_story,
            "list_requirements": list_requirements, "upsert_requirement": upsert_requirement,
            "delete_requirement": delete_requirement, "update_concept": update_concept}


def _start_hook(pid: str, sid: str | None, turn: dict | None = None):
    """The Thinker's start_implementation tool: the loop starts, progress goes to an Implementation conversation."""
    def start_implementation(note=""):
        try:
            started = implementation.start(pid, from_session=sid)
        except RuntimeError as e:
            return f"error: {e}"
        p = store.load(pid)
        lifecycle.log(p, "decision", "User starts the implementation" + (f": {note}" if note else ""), "thinker")
        store.save(p)
        if turn is not None:  # the progress continues in the Implementation conversation
            turn["needs_input"] = False
        return (f"Implementation started: the build loop runs in the background and posts its progress to the new "
                f"conversation '{started['title']}'. Tell the user that in one or two sentences. Do not call more "
                "tools.")
    return start_implementation


INPUT_TOOLS = ["mark_no_input_needed", "mark_input_needed"]


def _toolbox(pid: str, mode: str, sid: str | None = None, turn: dict | None = None) -> ToolBox:
    turn = {"needs_input": True} if turn is None else turn
    def save_knowledge(name, content):
        return f"saved {notes.NOTES_DIR}/{notes.write(pid, name, content, commit=False)}"
    hooks = {"save_knowledge": save_knowledge, **_input_hooks(turn)}
    ws = store.workspace(pid)
    if mode == "requirements":
        hooks.update(_req_hooks(pid, sid, turn))
        return ToolBox(ws, "reviewer", ["update_concept", "hand_over_to_realist", "start_implementation",
                                        "list_requirements",
                                        "upsert_story", "upsert_requirement", "delete_requirement", "save_knowledge",
                                        "list_files", "read_file", "search", *INPUT_TOOLS], hooks)
    if mode == implementation.MODE:  # the loop may be running: read-only, no commands
        return ToolBox(ws, "reviewer", ["list_files", "read_file", "search", "save_knowledge", *INPUT_TOOLS], hooks)
    if mode == "ask":
        return ToolBox(ws, "reviewer", ["list_files", "read_file", "search", "run_command", "save_knowledge",
                                        *INPUT_TOOLS], hooks)
    if mode == "mockup":
        def bind(name: str) -> None:  # a new mockup chat belongs to the first mockup it saves (see _turn)
            turn.setdefault("mockup", name)
        hooks.update(mockups.tool_hooks(pid, on_save=bind))
        hooks["list_requirements"] = _req_hooks(pid)["list_requirements"]
        return ToolBox(ws, "reviewer", ["list_mockups", "read_mockup", "save_mockup", "list_requirements",
                                        "save_knowledge", "list_files", "read_file", "search", *INPUT_TOOLS], hooks)
    hooks.update(pipeline.phase_tool_hooks(pid))
    return ToolBox(ws, "builder", ["list_files", "read_file", "write_file", "edit_file", "search", "run_command",
                                   "run_tests", "run_app", "run_quality", "save_knowledge", *INPUT_TOOLS], hooks,
                   path_check=pipeline.path_checker(pid))


def send(pid: str, sid: str, text: str) -> None:
    if sid in _running:
        raise RuntimeError("this session is still answering")
    s = store.load_session(pid, sid)
    if pipeline.is_running(pid) and s["mode"] != implementation.MODE:
        raise RuntimeError("the build loop is running; stop it or wait before chatting")
    s["messages"].append({"role": "user", "content": text})
    s["busy"] = True
    s["closed"] = False  # writing to a finished chat reopens it
    s["needs_input"] = True  # until the assistant's turn says otherwise
    store.save_session(pid, s)
    ev = threading.Event()
    _running[sid] = ev
    threading.Thread(target=_turn, args=(pid, sid, ev), daemon=True).start()


def find_mockup_session(pid: str, name: str) -> dict | None:
    """The newest open conversation bound to this mockup."""
    for row in store.list_sessions(pid, set(_running)):
        if row["mode"] == "mockup" and row["status"] != "done":
            s = store.load_session(pid, row["id"])
            if s.get("mockup") == name:
                return s
    return None


def mockup_session(pid: str, name: str) -> dict:
    """The open mockup conversation for a mockup, or a new one bound to it."""
    found = find_mockup_session(pid, name)
    if found:
        return found
    s = store.create_session(pid, "mockup", f"Mockup: {name}")
    s["mockup"] = name
    store.save_session(pid, s)
    return s


def stop(sid: str):
    if sid in _running:
        _running[sid].set()


def _turn(pid: str, sid: str, ev: threading.Event):
    s = store.load_session(pid, sid)
    turn = {"needs_input": True}
    try:
        p = store.load(pid)
        system = {"requirements": REQ_CHAT, "ask": ASK_CHAT, "build": BUILD_CHAT,
                  implementation.MODE: IMPL_CHAT, "mockup": MOCKUP_CHAT}[s["mode"]]
        messages = [{"role": "system", "content": f"{system}\n\n=== CURRENT PROJECT STATE ===\n{_context(p)}"}]
        messages += s["messages"]

        def persist():
            s["messages"] = messages[1:]
            store.save_session(pid, s)

        res = loop(pid, f"chat-{s['mode']}", messages, _toolbox(pid, s["mode"], sid, turn), mode="chat",
                   max_steps=40, should_stop=ev.is_set, meter={"session": sid}, on_step=persist,
                   tag={"session": sid})
        if not res["ok"]:
            turn["needs_input"] = True  # a stopped turn always needs a look
            messages.append({"role": "assistant", "content": f"_(stopped: {res['result']})_"})
        s["messages"] = messages[1:]
        if s["title"].endswith(" chat") and s["messages"]:
            first = next((m["content"] for m in s["messages"] if m["role"] == "user"), "")
            s["title"] = first[:60] or s["title"]
    except Exception as e:  # noqa: BLE001
        turn["needs_input"] = True
        s["messages"].append({"role": "assistant", "content": f"**Error:** {e}"})
        store.emit(pid, "error", f"chat: {e}\n{traceback.format_exc()[-1500:]}", session=sid)
    finally:
        s["busy"] = False
        s["needs_input"] = turn["needs_input"]
        if turn.get("mockup") and not s.get("mockup"):
            s["mockup"] = turn["mockup"]
        with implementation.lock:  # progress posted during the turn goes after it, not lost under its save
            implementation.flush(s)
            store.save_session(pid, s)
            _running.pop(sid, None)
        store.git_commit(pid, f"session {s['mode']}: {s['title'][:50]}")
        store.emit(pid, "chat_done", "", session=sid)
