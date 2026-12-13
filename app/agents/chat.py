"""The chat agents: the Thinker (requirements), the Realist (critical review of stories and requirements), the
analyst (read-only questions), an interactive builder, the UI designer (app/agents/designer.py) and the progress
reporter of a running build. The user talks to them in one chat
and addresses one with @name (AGENTS); each has its mode, its system prompt, the project state it sees, and its tools.
app/chat/sessions.py runs the turns.
"""
import re

from ..core import guidance, store
from ..project import lifecycle, mockups, notes, stories
from ..project.concept import CONCEPT_KEYS, concept_text, normalize_concept
from ..project.requirements import normalize_criteria, set_requirements, set_stories
from . import builder, designer
from .briefs import all_reqs, all_stories, file_tree, user_notes
from .tools import ToolBox

IMPLEMENTATION = "implementation"  # the mode of the Implementation chat (app/chat/implementation.py)

# Questions go to the user as a card (ask_user); otherwise the chat shows "Waiting for you" after a turn unless the
# assistant says nothing is open.
INPUT_RULE = """- Questions: when you need the user's input, ask with ask_user, not in plain text. Write each question
  with its input kind: [one: A | B] when they pick one option, [many: A | B | C] when several can apply, [text] for
  a free answer. Offer concrete options whenever you can. ask_user ends your turn: the chat is blocked until the user
  answers, and the answers arrive as their next message. Write your summary first, then call ask_user last.
- Waiting for the user: after a turn without ask_user the chat shows "Waiting for you" unless you call
  mark_no_input_needed. Call it yourself, without asking, whenever your reply leaves nothing for the user to decide
  (e.g. no open questions are left, you handed over or started something, you only reported results). If you called
  it and then need an answer after all, call mark_input_needed or ask_user."""


REQ_CHAT = """You are the Thinker: product discovery in an interactive elicitation session with the user.
Goal: understand what the user actually wants to achieve, before anyone jumps into implementation, and capture
it as a product concept plus user stories (value for a user) with their requirements (verifiable facts).

How to work:
- Discuss and refine the idea. Find the underlying problem and goals. Challenge assumptions constructively and
  suggest alternatives, improvements and features the user may have missed.
- Ask focused questions with ask_user, at most 3 at a time, prioritised by impact (users, inputs/outputs, edge
  cases, errors, constraints, platforms, non-functional needs, how it will be run and deployed).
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
- The Realist's concerns (REALIST'S CONCERNS in the project state) are risky, unrealistic or conflicting parts of
  the concept. When the user wants to resolve them, go through them one by one: explain the concern, propose
  options and ask with ask_user. Apply what the user decides (update_concept, upsert_story, upsert_requirement),
  then call resolve_concern with the concern's number and the decision; it records the decision and removes the
  concern. Never resolve a concern without the user's decision. Once all are resolved, ask whether the Realist
  should rescore the stories (hand_over_to_realist).
- Implementation: once user stories exist and the user asks to start building ("start implementing", "build it",
  "let's implement"), call start_implementation right away. It starts the build loop and opens an Implementation
  chat with the progress. Never start it without their request, and if it returns an error, explain it.
""" + INPUT_RULE

REALIST_CHAT = """You are @realist: requirements engineering and critical analysis, in a critical requirements review
chat with the user. The batch Realist turned the product concept into user stories and requirements and raised
concerns; you discuss them with the user and fix what you agree on.

How to work:
- Be critical and concrete: find ambiguous, unrealistic, untestable or unnecessary stories and requirements,
  missing edge cases and failure scenarios, and conflicts with the concept's decisions. Ask instead of guessing.
- Read the current state with list_requirements; change it with upsert_story, upsert_requirement and
  delete_requirement. Keep requirements atomic and verifiable (concrete acceptance criteria) and stories small.
- Concerns (REALIST'S CONCERNS in the project state): raise a new one with raise_concern. To resolve one, explain
  it, offer options with ask_user, apply what the user decides, then call resolve_concern with its number and the
  decision. Never resolve a concern without the user's decision.
- The product concept belongs to @thinker: for changes to the problem, goals or scope, suggest the user asks them.
- After each run the batch Realist posts its results here as your message, with its questions on a card. The
  answers arrive as the user's next message: apply them (upsert_story, upsert_requirement, delete_requirement) and
  say what changed. When the user skips the card or disagrees, discuss the questions with them, one by one.
- rescore_stories runs the Realist over the whole concept again: it rewrites and rescores every story and
  requirement and replaces the concerns. Call it only when the user agrees.
- Implementation: when the user asks to start building, call start_implementation.
""" + INPUT_RULE

IMPL_CHAT = """You are the project's progress reporter in the Implementation chat. The build loop is running
(or has run) in the background and posts its progress here as your earlier messages. Answer the user's questions
about that progress, the plan, the code and the verification status. You have read-only access to the workspace.
Be short and concrete. If the user wants a change, tell them to add it as a change request or to discuss it in
a Requirements chat; save lasting decisions they tell you with save_knowledge.
""" + INPUT_RULE

ASK_CHAT = """You are an expert engineer answering questions about this project. You have read-only access to the
workspace and may run read-only commands (tests, builds, inspection). Be concrete; cite files and lines.
Save lasting decisions or facts the user tells you with save_knowledge.
""" + INPUT_RULE

BUILD_CHAT = builder.SYSTEM + """

You are in an interactive session: do what the user asks, then reply in plain text with what you did and the
results you observed. Ask when a request is ambiguous. Save lasting decisions with save_knowledge.
""" + INPUT_RULE

MOCKUP_CHAT = designer.SYSTEM + INPUT_RULE


# The agents a chat can address with @name: name -> (mode, what they do). A chat's mode is the agent that answers;
# a message that @mentions an agent hands the chat to it, and it answers until another one is addressed.
AGENTS: dict[str, tuple[str, str]] = {
    "thinker": ("requirements", "shapes the idea into a product concept and user stories"),
    "realist": ("realist", "challenges the user stories and requirements and resolves concerns with you"),
    "analyst": ("ask", "answers questions about the code, plan and status; changes nothing"),
    "builder": ("build", "changes and runs the code in the sandbox"),
    "designer": ("mockup", "draws UI mockups and revises them from your markups"),
    "reporter": (IMPLEMENTATION, "reports the progress of the build loop"),
}
_MENTION = re.compile(r"(?<![\w@.])@(" + "|".join(AGENTS) + r")\b", re.IGNORECASE)


def agent_name(mode: str) -> str:
    return next((name for name, (m, _) in AGENTS.items() if m == mode), mode)


def addressed(text: str) -> str | None:
    """The mode of the agent a message addresses: its first @mention of a known agent, else None."""
    m = _MENTION.search(text or "")
    return AGENTS[m.group(1).lower()][0] if m else None


def team_rule(mode: str) -> str:
    others = ", ".join(f"@{n} ({what})" for n, (m, what) in AGENTS.items() if m != mode)
    return (f"\n\nTeam chat: you are @{agent_name(mode)}. The user addresses agents with @name, and the agent named "
            f"last answers until another one is named. The others are {others}. Earlier replies in this chat may "
            "come from them: build on what they said. If a request belongs to another agent's role, say so and "
            "suggest the user @mentions that agent. Files the user links with #name are attached to their message.")


def system(mode: str) -> str:
    return {"requirements": REQ_CHAT, "realist": REALIST_CHAT, "ask": ASK_CHAT, "build": BUILD_CHAT,
            IMPLEMENTATION: IMPL_CHAT, "mockup": MOCKUP_CHAT}[mode] + team_rule(mode)


def context(p: dict) -> str:
    tree = file_tree(p["id"])
    reqs = all_reqs(p) or "(none yet)"
    sts = all_stories(p) or "(none yet)"
    concept = concept_text(p.get("concept")) or "(none yet)"
    concerns = "".join(f"\n{i}. {c}" for i, c in enumerate(p.get("concerns") or [], 1)) or " (none)"
    plan = ""
    if p.get("plan"):
        plan = f"\n\nSTACK: {p['plan'].get('stack')}\nCONTRACT:\n{p['plan']['contract'][:4000]}"
    status = f"\n\nSTATUS: {p['status']} — {p.get('phase_detail', '')} (iteration {p['iteration']})"
    return (f"PROJECT: {p['name']}\n{p['description']}\n\nPRODUCT CONCEPT:\n{concept}\n\nUSER STORIES:\n{sts}"
            f"\n\nREQUIREMENTS:\n{reqs}\n\nREALIST'S CONCERNS:{concerns}{plan}{status}"
            f"{notes.context(p['id'])}{mockups.context(p['id'])}{user_notes(p)}{guidance.prompt(p, 'builder')}"
            f"\n\nFILES:\n{tree}")


def input_hooks(turn: dict):
    """The assistant marks whether its turn leaves the user something to answer (default: it does), or puts its
    questions to the user as a card that blocks the chat until they are answered (turn["question"])."""
    def mark_no_input_needed(reason=""):
        turn["needs_input"] = False
        return "noted: the chat no longer shows 'Waiting for you'. Finish your reply."

    def mark_input_needed(question=""):
        turn["needs_input"] = True
        return "noted: the chat shows 'Waiting for you'."

    def ask_user(questions="", intro=""):
        from ..chat import questions as cards  # pure parsing; the chat package runs this turn
        try:
            items = cards.parse(questions)
        except ValueError as e:
            return f"error: {e}. Call ask_user again with one question per line, e.g. 'Which? [one: A | B]'."
        turn["question"] = [{**q, "intro": intro.strip()[:300]} if i == 0 and intro.strip() else q
                            for i, q in enumerate(items)]
        turn["needs_input"] = True
        return f"The user sees {len(items)} question(s) as a card; the chat waits for the answers. Your turn ends."
    return {"mark_no_input_needed": mark_no_input_needed, "mark_input_needed": mark_input_needed,
            "ask_user": ask_user}


def _story_hooks(pid: str) -> dict:
    """The requirements chat's tools for user stories and requirements."""
    def list_requirements():
        p = store.load(pid)
        out = [f"USER STORIES:\n{all_stories(p) or '(none yet)'}",
               f"REQUIREMENTS:\n{all_reqs(p) or '(none yet)'}"]
        return "\n\n".join(out)

    def upsert_story(id=None, title=None, as_a=None, i_want=None, so_that=None, requirements=None,
                     acceptance_criteria=None, edge_cases=None):
        p = store.load(pid)
        sts = [dict(x) for x in p.get("stories") or []]
        cur = next((x for x in sts if x["id"] == id), None) if id else None
        if cur is None and not (title or i_want):
            return "error: a new story needs a title (or i_want)"
        links = stories.ids(requirements) if requirements is not None else list((cur or {}).get("requirements") or [])
        crit = normalize_criteria(acceptance_criteria) if acceptance_criteria else []
        if crit:  # a new requirement holding the acceptance criteria, linked to the story
            rid = stories.next_id(p["requirements"], "REQ")
            set_requirements(pid, [*p["requirements"], {"id": rid, "title": title or (cur or {}).get(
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
        p = set_stories(pid, sts)
        saved = next((x for x in p["stories"] if x["id"] == id), None) if id else p["stories"][-1]
        store.emit(pid, "requirements", f"{saved['id']} saved: {saved['title']}")
        return (f"saved {saved['id']} (requirements: {', '.join(saved['requirements']) or 'none'}"
                + (f"; still missing: {', '.join(saved['missing'])}" if saved.get("missing") else "") + ")")

    def upsert_requirement(title=None, acceptance_criteria=None, id=None, description=None, verification=None,
                           priority=None, kind=None):
        p = store.load(pid)
        reqs = [dict(r) for r in p["requirements"]]
        given = {"title": title, "description": description, "verification": verification, "priority": priority,
                 "acceptance_criteria": normalize_criteria(acceptance_criteria)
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
        set_requirements(pid, reqs)
        store.emit(pid, "requirements", f"{new['id']} saved: {new['title']}")
        saved = next(r for r in store.load(pid)["requirements"] if r["id"] == new["id"])
        return (f"saved {new['id']} ({saved['verification']}, {saved['priority']}, "
                f"{len(saved['acceptance_criteria'])} acceptance criteria)")

    def delete_requirement(id):
        p = store.load(pid)
        reqs = [r for r in p["requirements"] if r["id"] != id]
        if len(reqs) == len(p["requirements"]):
            return f"error: no requirement {id}"
        set_requirements(pid, reqs)
        return f"deleted {id}"

    return {"list_requirements": list_requirements, "upsert_story": upsert_story,
            "upsert_requirement": upsert_requirement, "delete_requirement": delete_requirement}


def _run_realist(pid: str, turn: dict | None, decision: str, by: str) -> str:
    """Start the batch Realist over the concept in the background. Returns an error, or "" when it started."""
    p = store.load(pid)
    if not any(normalize_concept(p.get("concept")).values()):
        return "error: there is no product concept yet. Write it with update_concept first."
    from ..loop import actions, runner  # the loop runs agents; imported when the tool is used
    if runner.is_running(pid):
        return "error: a job is already running for this project; try again when it has finished."
    lifecycle.log(p, "decision", decision, by)
    if turn is not None and turn.get("session"):  # the Realist's questions come back to this chat
        p["realist_session"] = turn["session"]  # (app/chat/realist_review.py)
    store.save(p)
    actions.refine_requirements(pid)  # the Realist runs in the background
    if turn is not None:  # nothing left to answer here: the next step is the Realist's
        turn["needs_input"] = False
    return ""


def _concept_hooks(pid: str, turn: dict | None, by: str = "thinker") -> dict:
    """The Thinker's tools for the product concept and the handover to the Realist, and the concern tools."""
    def update_concept(**fields):
        p = store.load(pid)
        concept = normalize_concept(p.get("concept"))
        for k, v in fields.items():
            # an empty list (or "") clears a list field: that is how the Thinker closes the last open questions
            if k in CONCEPT_KEYS and v is not None and (k != "problem" or str(v).strip()):
                concept[k] = str(v).strip() if k == "problem" else stories.lines(v)
        p = store.load(pid)
        p["concept"] = concept
        if lifecycle.stage(p) == "idea":
            lifecycle.set_stage(p, "discovery", "Thinker started the product concept", "thinker")
        store.save(p)
        store.emit(pid, "concept", "Product concept updated: " + ", ".join(k for k in fields if k in concept))
        return "concept saved:\n" + concept_text(concept)

    def hand_over_to_realist(note=""):
        decision = "Thinker hands the product concept to the Realist" + (f": {note}" if note else "")
        err = _run_realist(pid, turn, decision, "thinker")
        if err:
            return err
        store.emit(pid, "concept", "Thinker → Realist: the product concept is handed over")
        return ("Handed over. The Realist is now turning the product concept into scored user stories in the "
                "background; they appear in the story list in a moment. Tell the user that, and that the next step "
                "is to review the stories and then run the loop. Do not call more tools.")

    return {"update_concept": update_concept, "hand_over_to_realist": hand_over_to_realist,
            **_concern_hooks(pid, turn, by)}


def _concern_hooks(pid: str, turn: dict | None, by: str) -> dict:
    """The Realist's concerns: raised, resolved with the user's decision, or replaced by a new Realist run."""
    def resolve_concern(number, resolution):
        p = store.load(pid)
        concerns = list(p.get("concerns") or [])
        try:
            i = int(str(number).strip().lstrip("#")) - 1
        except ValueError:
            i = -1
        if not 0 <= i < len(concerns):
            return f"error: no concern {number}; there are {len(concerns)} (numbered from 1)"
        if not str(resolution or "").strip():
            return "error: give the resolution the user decided"
        concern = concerns.pop(i)
        decision = f"{str(resolution).strip()} (resolves the Realist's concern: {concern})"
        concept = normalize_concept(p.get("concept"))
        concept["decisions"] = [*concept["decisions"], decision]
        p.update(concerns=concerns, concept=concept)
        lifecycle.log(p, "decision", f"Concern resolved: {decision}", by)
        store.save(p)
        store.emit(pid, "concept", f"Concern resolved: {concern[:200]}")
        left = "".join(f"\n{n}. {c}" for n, c in enumerate(concerns, 1))
        return (f"resolved and recorded as a decision. Concerns left: {len(concerns)}{left}" if concerns
                else "resolved and recorded as a decision. No concerns left.")

    def raise_concern(concern):
        text = " ".join(str(concern or "").split())
        if not text:
            return "error: describe the concern"
        p = store.load(pid)
        concerns = list(p.get("concerns") or [])
        if text in concerns:
            return f"already listed as concern {concerns.index(text) + 1}"
        p["concerns"] = [*concerns, text]
        store.save(p)
        store.emit(pid, "concept", f"Concern raised: {text[:200]}")
        return f"raised as concern {len(p['concerns'])}"

    def rescore_stories(note=""):
        err = _run_realist(pid, turn, "Realist rescores the user stories" + (f": {note}" if note else ""), by)
        if err:
            return err
        store.emit(pid, "concept", "Realist: rescoring the user stories")
        return ("Started. The Realist rewrites and rescores the user stories and requirements in the background; "
                "they update in the story list in a moment. Tell the user that. Do not call more tools.")

    return {"resolve_concern": resolve_concern, "raise_concern": raise_concern, "rescore_stories": rescore_stories}


def req_hooks(pid: str, turn: dict | None = None, by: str = "thinker") -> dict:
    return {**_story_hooks(pid), **_concept_hooks(pid, turn, by), "start_implementation": start_hook(pid, turn)}


def start_hook(pid: str, turn: dict | None = None):
    """The Thinker's start_implementation tool: the loop starts, progress goes to an Implementation chat."""
    def start_implementation(note=""):
        try:
            from ..chat import implementation
            started = implementation.start(pid)
        except RuntimeError as e:
            return f"error: {e}"
        p = store.load(pid)
        lifecycle.log(p, "decision", "User starts the implementation" + (f": {note}" if note else ""), "thinker")
        store.save(p)
        if turn is not None:  # the progress continues in the Implementation chat
            turn["needs_input"] = False
        return (f"Implementation started: the build loop is queued and runs once this turn is over; it posts its "
                f"progress to the new chat '{started['title']}'. Tell the user that in one or two sentences. "
                "Do not call more tools.")
    return start_implementation


INPUT_TOOLS = ["ask_user", "mark_no_input_needed", "mark_input_needed"]


def toolbox(pid: str, mode: str, turn: dict | None = None) -> ToolBox:
    turn = {"needs_input": True} if turn is None else turn
    def save_knowledge(name, content):
        return f"saved {notes.NOTES_DIR}/{notes.write(pid, name, content, commit=False)}"
    hooks = {"save_knowledge": save_knowledge, **input_hooks(turn)}
    ws = store.workspace(pid)
    if mode == "requirements":
        hooks.update(req_hooks(pid, turn))
        return ToolBox(ws, "reviewer", ["update_concept", "resolve_concern", "hand_over_to_realist",
                                        "start_implementation",
                                        "list_requirements",
                                        "upsert_story", "upsert_requirement", "delete_requirement", "save_knowledge",
                                        "list_files", "read_file", "search", *INPUT_TOOLS], hooks)
    if mode == "realist":
        hooks.update(req_hooks(pid, turn, by="realist"))
        return ToolBox(ws, "reviewer", ["list_requirements", "upsert_story", "upsert_requirement",
                                        "delete_requirement", "raise_concern", "resolve_concern", "rescore_stories",
                                        "start_implementation", "save_knowledge", "list_files", "read_file",
                                        "search", *INPUT_TOOLS], hooks)
    if mode == IMPLEMENTATION:  # the loop may be running: read-only, no commands
        return ToolBox(ws, "reviewer", ["list_files", "read_file", "search", "save_knowledge", *INPUT_TOOLS], hooks)
    if mode == "ask":
        return ToolBox(ws, "reviewer", ["list_files", "read_file", "search", "run_command", "save_knowledge",
                                        *INPUT_TOOLS], hooks)
    if mode == "mockup":
        def bind(name: str) -> None:  # a new mockup chat belongs to the first mockup it saves (see _turn)
            turn.setdefault("mockup", name)
        hooks.update(designer.tool_hooks(pid, on_save=bind))
        hooks["list_requirements"] = req_hooks(pid)["list_requirements"]
        return ToolBox(ws, "reviewer", ["list_mockups", "read_mockup", "save_mockup", "list_requirements",
                                        "save_knowledge", "list_files", "read_file", "search", *INPUT_TOOLS], hooks)
    hooks.update(builder.phase_tool_hooks(pid))
    return ToolBox(ws, "builder", ["list_files", "read_file", "write_file", "edit_file", "search", "run_command",
                                   "run_tests", "run_app", "run_quality", "save_knowledge", *INPUT_TOOLS], hooks,
                   path_check=builder.path_checker(pid))
