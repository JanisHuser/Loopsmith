"""Ticket dependencies (`depends_on`): pure graph rules over the ticket list, no I/O.

A ticket lists only its DIRECT prerequisites: when TKT-10 needs TKT-9 and TKT-9 needs TKT-8, TKT-10 depends on
TKT-9 only. Indirect ones are dropped (`direct`), cycles are refused (`would_cycle`). A dependency is met once the
ticket it names is DONE (it passed QA and is merged into its feature); a worker never starts a ticket before that.
A dependency on a ticket that does not exist (any more) is dropped when the project loads (app/project/tickets.py).
Cycles in data written before these rules or by hand are found by `on_cycle`: those tickets can never start.

A ticket never depends on its own parent, grandparent or sub-task (`family`): a parent is DONE when its sub-tasks
are, so the two would wait for each other. The recipe manager's planner gave three sub-tasks their parent as a
dependency; they never started, and their feature went through its QA rounds without five of its criteria built.
"""

MET = ("done",)
BROKEN = ("failed", "cancelled")  # a dependency in one of these is never met


def _deps(tickets: list[dict]) -> dict[str, list[str]]:
    return {t["id"]: list(t.get("depends_on") or []) for t in tickets}


def reachable(tickets: list[dict], start: list[str]) -> set[str]:
    """Every ticket `start` depends on, directly or not (the start tickets themselves not included unless a cycle
    leads back to them)."""
    graph = _deps(tickets)
    seen: set[str] = set()
    todo = [d for s in start for d in graph.get(s, [])]
    while todo:
        d = todo.pop()
        if d not in seen:
            seen.add(d)
            todo += graph.get(d, [])
    return seen


def direct(tickets: list[dict], deps: list[str]) -> list[str]:
    """`deps` without duplicates and without the ones another dep already depends on (indirect dependencies)."""
    deps = list(dict.fromkeys(deps))
    return [d for d in deps if not any(d in reachable(tickets, [o]) for o in deps if o != d)]


def family(tickets: list[dict], tid: str, parent: str | None = None) -> set[str]:
    """The ticket's ancestors and descendants by `parent`: tickets it can never wait for. parent: its parent, for a
    ticket that is not in the list yet."""
    parents = {t["id"]: t.get("parent") or "" for t in tickets}
    if parent is not None:
        parents[tid] = parent
    out: set[str] = set()
    up = parents.get(tid, "")
    while up and up not in out and up != tid:
        out.add(up)
        up = parents.get(up, "")
    todo = [tid]
    while todo:
        cur = todo.pop()
        for child in (i for i, par in parents.items() if par == cur and i not in out and i != tid):
            out.add(child)
            todo.append(child)
    return out


def would_cycle(tickets: list[dict], tid: str, deps: list[str]) -> bool:
    """Whether `tid` depending on `deps` closes a cycle."""
    return tid in deps or tid in reachable(tickets, deps)


def on_cycle(tickets: list[dict]) -> set[str]:
    """Tickets that depend on themselves, directly or not."""
    return {t["id"] for t in tickets if t["id"] in reachable(tickets, [t["id"]])}


def cycle_path(tickets: list[dict], tid: str) -> list[str]:
    """One dependency cycle through `tid`, starting and ending with it ([] when there is none)."""
    graph = _deps(tickets)
    todo = [[tid, d] for d in graph.get(tid, [])]
    seen: set[str] = set()
    while todo:
        path = todo.pop(0)
        if path[-1] == tid:
            return path
        if path[-1] not in seen:
            seen.add(path[-1])
            todo += [[*path, d] for d in graph.get(path[-1], [])]
    return []


def unmet(tickets: list[dict], t: dict) -> list[str]:
    """The ticket's dependencies that are not DONE yet (unknown ids count as met: the ticket was deleted)."""
    status = {x["id"]: x["status"] for x in tickets}
    return [d for d in t.get("depends_on") or [] if d in status and status[d] not in MET]


def broken(tickets: list[dict], t: dict) -> list[str]:
    """Dependencies that can never be met: failed or cancelled."""
    status = {x["id"]: x["status"] for x in tickets}
    return [d for d in t.get("depends_on") or [] if status.get(d) in BROKEN]


def dependents(tickets: list[dict], tid: str) -> list[str]:
    """Tickets that depend directly on `tid`."""
    return [t["id"] for t in tickets if tid in (t.get("depends_on") or [])]
