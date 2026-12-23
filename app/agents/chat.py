"""The agents a user talks to: @requirements (requirement files), @architect (system files), @analyst (read-only
questions), @builder (an interactive builder), @designer (screens, app/agents/ui_designer.py), @honeypot
(app/agents/honeypot.py) and @reporter (the progress of a running build). One chat reaches them all; each is a ChatAgent
class with its mode, skills and tools (CHATS). app/chat/sessions.py runs the turns.
"""
import re
from collections.abc import Callable
from typing import ClassVar

from ..core import guidance, store
from ..project import decisions, mockups, notes, requirement_files
from . import access, builder, honeypot, ui_designer
from .base import ToolAgent
from .briefs import all_reqs, all_stories, docs, file_tree, user_notes
from .tools import ToolBox

IMPLEMENTATION = "implementation"  # the mode of the Implementation chat (app/chat/implementation.py)

def context(p: dict) -> str:
    plan = f"\n\nSTACK: {p['plan'].get('stack')}\nCONTRACT:\n{p['plan']['contract'][:4000]}" if p.get("plan") else ""
    return (f"PROJECT: {p['name']}\n{p['description']}\n\nSTORIES BEING BUILT:\n{all_stories(p) or '(none yet)'}"
            f"\n\nTHEIR REQUIREMENTS:\n{all_reqs(p) or '(none yet)'}{plan}"
            f"\n\nSTATUS: {p['status']} — {p.get('phase_detail', '')} (iteration {p['iteration']})"
            f"{notes.context(p['id'])}{mockups.context(p['id'])}{user_notes(p)}{guidance.prompt(p, 'builder')}"
            f"\n\nFILES:\n{file_tree(p['id'])}")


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


def start_hook(pid: str, turn: dict | None = None):
    """The start_implementation tool: the loop starts, progress goes to an Implementation chat."""
    def start_implementation(note=""):
        try:
            from ..chat import implementation
            started = implementation.start(pid)
        except RuntimeError as e:
            return f"error: {e}"
        p = store.load(pid)
        decisions.log(p, "decision", "User starts the implementation" + (f": {note}" if note else ""), "requirements")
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


class RequirementsChat(ChatAgent):
    """It writes requirement and story files, always as drafts: the user agrees them."""
    handle, mode = "requirements", "requirements"
    does = "writes and challenges the requirements with you, one short file each"
    skills = ("requirement-files",)
    tools = ("write_file", "edit_file", "delete_file", "start_implementation")
    access = "requirements"

    def hooks(self) -> dict[str, Callable[..., str]]:
        return {**super().hooks(), "start_implementation": start_hook(self.pid, self.turn)}

    def task(self) -> str:
        files = requirement_files.listing(store.main_workspace(self.pid))
        return f"{super().task()}\n\nREQUIREMENT FILES ({access.REQUIREMENTS}/):\n{files}"


class ArchitectChat(ChatAgent):
    """It writes system files, always as drafts: the user agrees them."""
    handle, mode = "architect", "systems"
    does = "describes the systems of the project with you: stack, layers, who talks to whom"
    skills = ("systems",)
    tools = ("write_file", "edit_file", "delete_file")
    access = "architect"

    def task(self) -> str:
        return f"{super().task()}\n\nSYSTEM FILES:\n{docs(store.main_workspace(self.pid), access.ARCHITECTURE)}"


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
    tools = ("list_mockups", "read_mockup", "save_mockup")

    def hooks(self) -> dict[str, Callable[..., str]]:
        def bind(name: str) -> None:  # a new mockup chat belongs to the first mockup it saves (sessions._turn)
            self.turn.setdefault("mockup", name)
        return {**super().hooks(), **ui_designer.tool_hooks(self.pid, on_save=bind)}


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
    RequirementsChat, ArchitectChat, AnalystChat, BuilderChat, DesignerChat, HoneypotChat, ReporterChat)}


def addressed(text: str) -> str | None:
    """The mode of the agent a message addresses: its first @mention of a known agent, else None. That agent answers
    until another one is addressed."""
    handles = "|".join(sorted((a.handle for a in CHATS.values()), key=len, reverse=True))
    m = re.search(r"(?<![\w@.])@(" + handles + r")\b", text or "", re.IGNORECASE)
    return next(a.mode for a in CHATS.values() if a.handle == m.group(1).lower()) if m else None
