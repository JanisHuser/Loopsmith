"""Agents as skillsets: the one way an agent is put together and run.

A **skill** is a capability: the tools it brings, the access they need (read, write code, write acceptance checks),
the instructions it adds to the prompt, and the handlers for tools the ToolBox does not implement itself (bound to
the run: project, role, ticket). A **skillset** is what used to be written out by hand in every agent module: its
prompt, the skills it composes, its outcome (the terminal tool and how its result is read, with the value when the
run ends without it) and its step limit.

    REVIEWER = harness.skillset(harness.Skillset(
        name="reviewer", prompt=SYSTEM, skills=("read_code", "run_commands", "run_tests", "run_app"),
        outcome=harness.verdict(fallback=...)))
    harness.run(REVIEWER, harness.Ctx(pid, f"reviewer:{req_id}"), task).value

run() builds the ToolBox from the skills (tools in skill order, then the outcome's tool; the access level is the
highest any skill needs; every tool must have a handler, else it refuses to start), runs the agent loop
(app/agents/runtime.py) and reads the outcome. Skills and skillsets are registered by name; `extend()` adds skills to
a registered skillset (the extension point for skills from outside this package).
"""
import importlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from ..core import store
from . import runtime
from .tools import ToolBox

ACCESS = ("read", "acceptance", "write")  # ToolBox modes: reviewer, verifier, builder
_MODE = {"read": "reviewer", "acceptance": "verifier", "write": "builder"}


@dataclass(frozen=True)
class Ctx:
    """What one run is bound to. `hooks`: handlers only this run has (closures over its state)."""
    pid: str
    role: str
    ticket: str = ""
    hooks: dict[str, Callable[..., str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Skill:
    name: str
    tools: tuple[str, ...]
    access: str = "read"
    instructions: str = ""
    handlers: Callable[[Ctx], dict[str, Callable[..., str]]] | None = None


@dataclass(frozen=True)
class Outcome:
    """The terminal tool, how its result is read, and the value of a run that ended without calling it (gets the
    run's last result text)."""
    tool: str
    parse: Callable[[str], Any]
    fallback: Callable[[str], Any]


@dataclass(frozen=True)
class Skillset:
    name: str
    prompt: str
    skills: tuple[str, ...]
    outcome: Outcome
    max_steps: int = 30


@dataclass(frozen=True)
class Result:
    value: Any  # the outcome (parsed, or the fallback)
    reached: bool  # the agent called the outcome's tool
    raw: dict  # runtime.loop's result


_skills: dict[str, Skill] = {}
_skillsets: dict[str, Skillset] = {}


def skill(s: Skill) -> Skill:
    """Register a skill (a later one of the same name replaces it)."""
    if s.access not in ACCESS:
        raise ValueError(f"skill {s.name}: access must be one of {', '.join(ACCESS)}")
    _skills[s.name] = s
    return s


def skillset(s: Skillset) -> Skillset:
    """Register a skillset; its skills must be registered (the built-in ones always are)."""
    importlib.import_module(".skills", __package__)  # registers the built-in skills
    unknown = [n for n in s.skills if n not in _skills]
    if unknown:
        raise ValueError(f"skillset {s.name}: unknown skills {', '.join(unknown)}")
    _skillsets[s.name] = s
    return s


def get(name: str) -> Skillset:
    """The registered skillset `name` (with the skills extend() added)."""
    return _skillsets[name]


def get_skill(name: str) -> Skill:
    return _skills[name]


def registered() -> dict[str, Skillset]:
    return dict(_skillsets)


def extend(name: str, *skills: str) -> Skillset:
    """Add skills to the registered skillset `name`; runs started afterwards have them."""
    s = _skillsets[name]
    added = tuple(k for k in skills if k not in s.skills)
    return skillset(replace(s, skills=s.skills + added))


def tools(s: Skillset) -> list[str]:
    """Its tools: every skill's in order (each once), then the outcome's tool."""
    out = list(dict.fromkeys(t for k in s.skills for t in _skills[k].tools))
    return [t for t in out if t != s.outcome.tool] + [s.outcome.tool]


def access(s: Skillset) -> str:
    """The highest access any of its skills needs. Writing code and writing acceptance checks never go together."""
    needs = {_skills[k].access for k in s.skills}
    if {"write", "acceptance"} <= needs:
        raise ValueError(f"skillset {s.name}: a skill writes code and another writes acceptance checks")
    return max(needs or {"read"}, key=ACCESS.index)


def system(s: Skillset) -> str:
    """Its system prompt: the skillset's own, then what its skills add."""
    extra = [_skills[k].instructions.strip() for k in s.skills if _skills[k].instructions.strip()]
    return "\n\n".join([s.prompt, *extra])


def toolbox(s: Skillset, ctx: Ctx) -> ToolBox:
    """The ToolBox of a run: its tools, its access, the skills' handlers and the run's own (which win)."""
    names = tools(s)
    hooks: dict[str, Callable[..., str]] = {}
    for k in s.skills:
        if h := _skills[k].handlers:
            hooks.update(h(ctx))
    hooks.update(ctx.hooks)
    missing = [n for n in names if n not in hooks and not hasattr(ToolBox, f"t_{n}")]
    if missing:
        raise ValueError(f"skillset {s.name}: no handler for {', '.join(missing)}")
    return ToolBox(store.workspace(ctx.pid), _MODE[access(s)], names, {k: v for k, v in hooks.items() if k in names})


def run(s: Skillset, ctx: Ctx, task: str, should_stop=lambda: False, meter: dict | None = None, **kw) -> Result:
    """One run of skillset `s` on `task`. Keyword arguments go to the agent loop (max_steps, remind, lean, ...)."""
    tb = toolbox(s, ctx)
    kw.setdefault("max_steps", s.max_steps)
    res = runtime.run_agent(ctx.pid, ctx.role, system(s), task, tb, should_stop=should_stop,
                            terminal=s.outcome.tool, meter=meter, **kw)
    if res.get("tool") == s.outcome.tool:
        return Result(s.outcome.parse(str(res["result"])), True, res)
    return Result(s.outcome.fallback(str(res.get("result") or "")), False, res)


# --------------------------------------------------------------------------- outcomes
def finish() -> Outcome:
    """finish: its summary."""
    return Outcome("finish", parse=lambda text: text, fallback=lambda text: text)


def json_outcome(tool: str, fallback: Callable[[str], Any]) -> Outcome:
    """A terminal tool that returns JSON (submit_verdict, submit_diagnosis)."""
    return Outcome(tool, parse=json.loads, fallback=fallback)


def verdict(who: str) -> Outcome:
    """submit_verdict; without one it is a FAIL."""
    return json_outcome("submit_verdict", lambda text: {
        "passed": False, "evidence": f"{who} did not reach a verdict: {text[:300]}", "fix_instructions": "",
        "check_is_wrong": False, "outcome": "FAIL", "missing": "", "repro_steps": []})
