"""The base agent. Every role is a subclass that declares what differs: the skills it starts with, its tools, what it
may do (access, guard, grants) and its task. The prompt, the toolbox, the skills it may load on the way and the run
itself are the same for all of them.

  Agent       one run of a role for a project: its name, its skills
  ToolAgent   works in the workspace with tools until it calls its terminal tool (runtime.run_agent)
  OneShot     answers once with a JSON object, without tools: its skills alone are the prompt

Judges (reviewer, ticket QA, supervisor) share app/agents/judge.py, the chats ChatAgent in app/agents/chat.py.
"""
from collections.abc import Callable
from functools import cached_property
from pathlib import Path
from typing import Any, ClassVar

from ..core import drain, llm, store
from ..project import skills
from .runtime import run_agent
from .tools import ToolBox

BASE = """You are an agent of an autonomous software team. You work in a project's workspace, by calling tools. Your
skills below say what this run is for and how to do it.

- Look before you act: read what you change or judge. Base every claim on output you have seen.
- A result that starts with "error:" says what to do instead: do that and go on. Never repeat a call that failed
  unchanged, and never stop because one way is closed.
- When something blocks you, solve it yourself if you have a tool or a skill for it.
- End a run with the tool your skill names; in a chat, answer the user in plain text. Say plainly
  what is done, what you verified and what is still open."""


class Agent:
    """One run of a role. should_stop() ends it early; meter counts its tokens."""
    name: ClassVar[str] = ""  # its role in events, usage and comments; self.role adds what it works on
    skills: ClassVar[tuple[str, ...]] = ()  # the skills it starts with

    def __init__(self, pid: str, *, should_stop: Callable[[], bool] = lambda: False, meter: dict | None = None):
        self.pid = pid
        self.role = self.name
        self.should_stop = should_stop
        self.meter = meter

    @cached_property
    def project(self) -> dict:
        """The project as it was when the run first looked. Tools that change it load it again."""
        return store.load(self.pid)

    def skill_values(self) -> dict[str, str]:
        """What replaces the {{placeholders}} in its skills."""
        return {}

    def skill_text(self, name: str) -> str:
        return skills.text(name, self.pid, **self.skill_values())


class OneShot(Agent):
    def ask(self, user: str, check: Callable[[Any], None], *names: str) -> dict:
        """One structured answer that passes `check`, prompted by the skills `names` (default: its own)."""
        system = "\n\n".join(self.skill_text(n) for n in names or self.skills)
        return llm.ask_json(system, user, check, meter={"pid": self.pid, "role": self.role})


class ToolAgent(Agent):
    tools: ClassVar[tuple[str, ...]] = ()  # the last one ends the run
    access: ClassVar[str] = "reviewer"  # what it may write (ToolBox mode): reviewer is read-only
    guard: ClassVar[bool] = False  # what its shell commands change is checked and undone (ToolBox)
    job: ClassVar[str] = ""  # it may load more skills, those made for this job (skills.JOBS); "": none
    terminal: ClassVar[str] = "finish"
    max_steps: int | None = None  # None: the configured limit; an instance may set its own (a worker on a stub)
    waits_for_restart: ClassVar[bool] = True  # its run does not start while a restart is announced (core/drain.py)
    options: ClassVar[dict[str, Any]] = {}  # further options of runtime.loop

    # ---- what a role fills in
    def task(self) -> str:
        """What this run is to do: the user message it starts with."""
        raise NotImplementedError

    def hooks(self) -> dict[str, Callable[..., str]]:
        """The implementations of its tools that ToolBox does not have itself."""
        return {}

    def grants(self) -> dict[str, Callable[..., str]]:
        """The tools skills may bring along. Permission comes from here, never from a skill: one that needs any
        other tool is not offered."""
        return {}

    def first_skills(self) -> list[str]:
        return list(self.skills)

    def tool_names(self) -> list[str]:
        return list(self.tools)

    def workspace(self) -> Path:
        return store.workspace(self.pid)

    def make_toolbox(self, **limits: Any) -> ToolBox:
        """limits: ToolBox's path_check or writable."""
        grants = self.grants()
        tb = ToolBox(self.workspace(), self.access, self.tool_names(), {**self.hooks(), **grants}, guard=self.guard,
                     **limits)
        if self.job:
            allowed = set(grants) | set(tb.names)
            tb.offer({n: s for n, s in skills.load(self.pid).items()
                      if self.job in s.jobs and set(s.tools) <= allowed}, allowed)
        return tb

    # ---- what they share
    @cached_property
    def toolbox(self) -> ToolBox:
        return self.make_toolbox()

    def system(self) -> str:
        """The system prompt: how every agent works, the skills this run starts with, the ones it may load."""
        first = self.first_skills()
        parts = [BASE] + [f"=== SKILL: {n} ===\n{self.skill_text(n)}" for n in first]
        more = [s for n, s in sorted(self.toolbox.offered.items()) if n not in first]
        if more:
            parts.append("MORE SKILLS. Load one with use_skill(name) as soon as its description fits your "
                         "situation:\n" + "\n".join(f"- {s.name}: {s.description}" for s in more))
        return "\n\n".join(parts)

    def run(self) -> dict:
        """Work until the terminal tool, a stop or the step limit: {"ok", "tool", "result", ...}. A run does not
        start while the engine is about to be restarted (core/drain.py)."""
        with drain.run(self.pid, self.role, self.should_stop, hold=self.waits_for_restart, on_hold=self.held):
            self.toolbox.start_with(self.first_skills())
            return run_agent(self.pid, self.role, self.system(), self.task(), self.toolbox,
                             should_stop=self.should_stop, meter=self.meter, terminal=self.terminal,
                             max_steps=self.max_steps, remind=self.toolbox.remind, **self.options)

    def held(self) -> None:
        store.emit(self.pid, "info", "waits to start: Loopsmith is about to restart for an update, and starts no "
                                     "run that the restart would interrupt", role=self.role)
