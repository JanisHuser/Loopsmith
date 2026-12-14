"""Who takes a role: the built-in agent, or the one a plugin of the project lends (app/core/plugins.py).

A lent agent is a subclass of the built-in one: it may have other skills, tools, context or a task of its own, but it
is built and answers the same way, so the loop does not know the difference. The loop asks here whenever it needs an
agent: `roles.pick(pid, "reviewer", Reviewer)(pid, req, ...)`.
"""
from typing import TypeVar

from ..core import plugins, store

ROLES = ("thinker", "realist", "architect", "verifier", "builder", "reviewer", "qa", "scrum", "supervisor", "analyst")
A = TypeVar("A")


def pick(pid: str, role: str, built_in: type[A]) -> type[A]:
    for x in plugins.active(pid):
        assert x.plugin is not None
        none: dict[str, type] = {}
        lent = plugins.attempt(pid, x.name, "agents", x.plugin.agents, none).get(role)
        if lent is None:
            continue
        if isinstance(lent, type) and issubclass(lent, built_in):
            return lent
        store.emit(pid, "warn", f"Plugin {x.name}: its {role} is not a {built_in.__name__}; using the built-in one")
    return built_in
