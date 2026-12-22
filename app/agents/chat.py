"""The chat agents: the Thinker (requirements), the Realist (critical review of stories and requirements), the
analyst (read-only questions), an interactive builder, the UI designer (app/agents/ui_designer.py), the honeypot's
setup (app/agents/honeypot.py) and the progress reporter of a running build. The user talks to them in one chat
and addresses one with @name; each is a ChatAgent class with its mode, skills and tools (CHATS).
app/chat/sessions.py runs the turns.
"""
import re
from collections.abc import Callable
from typing import ClassVar

from ..core import guidance, store
from ..project import lifecycle, mockups, notes, stories
from ..project.concept import CONCEPT_KEYS, concept_text, normalize_concept
from ..project.requirements import normalize_criteria, set_requirements, set_stories
from . import builder, honeypot, ui_designer
from .base import ToolAgent
from .briefs import all_reqs, all_stories, file_tree, user_notes
from .tools import ToolBox

IMPLEMENTATION = "implementation"  # the mode of the Implementation chat (app/chat/implementation.py)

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


class ChatAgent(ToolAgent):
    """An agent the user talks to. The user addresses it as @handle; a chat's mode is the agent that answers. turn: what
    this turn tells the chat (needs_input, question, mockup). app/chat/sessions.py runs it.
    Every chat follows the skill `chat-rules`: questions go to the user as a card (ask_user); otherwise the chat shows
    "Waiting for you" after a turn unless the agent says nothing is open."""
    handle: ClassVar[str] = ""
    does: ClassVar[str] = ""  # for the user and the other agents
    waits_for_restart = False  # the user is waiting for the answer; a turn in flight is still waited for
    mode: ClassVar[str] = ""
    job = "chat"

    def __init__(self, pid: str, turn: dict | None = None, **kw):
        super().__init__(pid, **kw)
        self.role = f"chat-{self.mode}"
        self.turn = {"needs_input": True} if turn is None else turn

    def first_skills(self) -> list[str]:
        return [*self.skills, "chat-rules"]

    def tool_names(self) -> list[str]:
        return [*self.tools, "save_knowledge", "list_files", "read_file", "search", "ask_user", "mark_no_input_needed",
                "mark_input_needed"]

    def hooks(self) -> dict[str, Callable[..., str]]:
        return {"save_knowledge": self.save_knowledge, **input_hooks(self.turn)}

    def save_knowledge(self, name, content) -> str:
        return f"saved {notes.NOTES_DIR}/{notes.write(self.pid, name, content, commit=False)}"

    def team_rule(self) -> str:
        others = ", ".join(f"@{a.handle} ({a.does})" for a in CHATS.values() if a.mode != self.mode)
        return (f"Team chat: you are @{self.handle}. The user addresses agents with @name, and the agent named last "
                f"answers until another one is named. The others are {others}. Earlier replies in this chat may come "
                "from them: build on what they said. If a request belongs to another agent's role, say so and suggest "
                "the user @mentions that agent. Files the user links with #name are attached to their message.")

    def system(self) -> str:
        return f"{super().system()}\n\n{self.team_rule()}"

    def task(self) -> str:
        return context(self.project)


class ThinkerChat(ChatAgent):
    handle, mode = "thinker", "requirements"
    does = "shapes the idea into a product concept and user stories"
    skills = ("chat-discovery",)
    tools = ("update_concept", "resolve_concern", "hand_over_to_realist", "start_implementation", "list_requirements",
             "upsert_story", "upsert_requirement", "delete_requirement")

    def hooks(self) -> dict[str, Callable[..., str]]:
        return {**super().hooks(), **req_hooks(self.pid, self.turn, by=self.handle)}


class RealistChat(ThinkerChat):
    handle, mode = "realist", "realist"
    does = "challenges the user stories and requirements and resolves concerns with you"
    skills = ("chat-critique",)
    tools = ("list_requirements", "upsert_story", "upsert_requirement", "delete_requirement", "raise_concern",
             "resolve_concern", "rescore_stories", "start_implementation")


class AnalystChat(ChatAgent):
    handle, mode = "analyst", "ask"
    does = "answers questions about the code, plan and status; changes nothing"
    skills = ("chat-questions",)
    tools = ("run_command",)


class BuilderChat(ChatAgent):
    """It also loads the skills of the workers, except those about a ticket."""
    handle, mode = "builder", "build"
    does = "changes and runs the code in the sandbox"
    skills = ("implement", "chat-build")
    tools = ("write_file", "edit_file", "run_command", "run_tests", "run_app", "allow_rewrite")
    access, job = "builder", "work"

    def hooks(self) -> dict[str, Callable[..., str]]:
        return {**super().hooks(), **builder.phase_tool_hooks(self.pid)}

    def grants(self) -> dict[str, Callable[..., str]]:
        return builder.skill_tools(self.pid, self.role)

    def make_toolbox(self, **limits) -> ToolBox:
        return super().make_toolbox(path_check=builder.path_checker(self.pid), **limits)


class DesignerChat(ChatAgent):
    handle, mode = "designer", "mockup"
    does = "draws UI mockups and revises them from your markups"
    skills = ("mockups",)
    tools = ("list_mockups", "read_mockup", "save_mockup", "list_requirements")

    def hooks(self) -> dict[str, Callable[..., str]]:
        def bind(name: str) -> None:  # a new mockup chat belongs to the first mockup it saves (sessions._turn)
            self.turn.setdefault("mockup", name)
        return {**super().hooks(), **ui_designer.tool_hooks(self.pid, on_save=bind),
                "list_requirements": _story_hooks(self.pid)["list_requirements"]}


class HoneypotChat(ChatAgent):
    """Commands only: what runs in the honeypot is installed by setup, never written into the project's code."""
    handle, mode = "honeypot", "honeypot"
    does = "sets up the honeypot the exploiter attacks: what is installed and started in its sandbox"
    skills = ("honeypot",)
    tools = ("show_honeypot", "try_honeypot", "save_honeypot", "run_command")

    def hooks(self) -> dict[str, Callable[..., str]]:
        return {**super().hooks(), **honeypot.tool_hooks(self.pid)}


class ReporterChat(ChatAgent):
    """The loop may be running: read-only, no commands."""
    handle, mode = "reporter", IMPLEMENTATION
    does = "reports the progress of the build loop"
    skills = ("chat-progress",)


CHATS: dict[str, type[ChatAgent]] = {a.mode: a for a in (
    ThinkerChat, RealistChat, AnalystChat, BuilderChat, DesignerChat, HoneypotChat, ReporterChat)}


def offer(*agents: type[ChatAgent]) -> None:
    """Add chat agents of another module to the ones a chat can address (agents/authors.py offers its own)."""
    CHATS.update({a.mode: a for a in agents})


def addressed(text: str) -> str | None:
    """The mode of the agent a message addresses: its first @mention of a known agent, else None. That agent answers
    until another one is addressed."""
    handles = "|".join(sorted((a.handle for a in CHATS.values()), key=len, reverse=True))
    m = re.search(r"(?<![\w@.])@(" + handles + r")\b", text or "", re.IGNORECASE)
    return next(a.mode for a in CHATS.values() if a.handle == m.group(1).lower()) if m else None
