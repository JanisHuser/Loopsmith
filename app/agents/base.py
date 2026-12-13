"""The base agent: one system prompt for every agent run. What a run is for comes from its skills
(app/project/skills.py), what it may do from its ToolBox (mode, tools, grants).

  system(pid, skills, tb)   the prompt: how every agent works, the skills this run starts with, the ones it may load
  equip(tb, pid, job)       the skills this run may load while it works, and the tools they may bring along
"""
from collections.abc import Iterable

from ..project import skills
from .tools import ToolBox

BASE = """You are an agent of an autonomous software team. You work in a project's workspace, by calling tools. Your
skills below say what this run is for and how to do it.

- Look before you act: read what you change or judge. Base every claim on output you have seen.
- A result that starts with "error:" says what to do instead: do that and go on. Never repeat a call that failed
  unchanged, and never stop because one way is closed.
- When something blocks you, solve it yourself if you have a tool or a skill for it.
- End a run with the tool your skill names; in a chat, answer the user in plain text. Say plainly
  what is done, what you verified and what is still open."""


def system(pid: str, names: str | Iterable[str], tb: ToolBox | None = None, **values: str) -> str:
    """The system prompt of a run that starts with the skills `names`."""
    names = [names] if isinstance(names, str) else list(names)
    parts = [BASE] + [f"=== SKILL: {n} ===\n{skills.text(n, pid, **values)}" for n in names]
    more = [s for n, s in sorted(tb.offered.items()) if n not in names] if tb is not None else []
    if more:
        parts.append("MORE SKILLS. Load one with use_skill(name) as soon as its description fits your situation:\n"
                     + "\n".join(f"- {s.name}: {s.description}" for s in more))
    return "\n\n".join(parts)


def equip(tb: ToolBox, pid: str, job: str, grants: Iterable[str] = ()) -> ToolBox:
    """Let the run load the skills made for `job`. grants: the tools a skill may bring along (tb has hooks for
    them); a skill that needs any other tool is not offered."""
    allowed = set(grants) | set(tb.names)
    tb.offer({n: s for n, s in skills.load(pid).items() if job in s.jobs and set(s.tools) <= allowed}, allowed)
    return tb
