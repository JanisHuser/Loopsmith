"""Ticket dependencies (`depends_on`): pure graph rules over the ticket list, no I/O.

A ticket lists only its DIRECT prerequisites: when TKT-10 needs TKT-9 and TKT-9 needs TKT-8, TKT-10 depends on
TKT-9 only. Indirect ones are dropped (`direct`), cycles are refused (`would_cycle`). A dependency is met once the
ticket it names is DONE (it passed QA and is merged into its feature); a worker never starts a ticket before that.
A dependency on a ticket that does not exist (any more) is dropped when the project loads (app/project/tickets.py).
Cycles in data written before these rules or by hand are found by `on_cycle`: those tickets can never start.

A ticket never depends on its own parent, grandparent or sub-task (`family`): a parent is DONE when its sub-tasks
are, so the two would wait for each other. The recipe manager's planner gave three sub-tasks their parent as a
dependency; they never started, and their feature went through its QA rounds without five of its criteria built.

That is one case of a circle. What a ticket really waits for (`waits`) is more than its own depends_on: a sub-task
waits for what its ancestors depend on, and a parent waits for its sub-tasks. `on_cycle`, `cycle_path`, `closes` and
`cut` look at all of it, so a circle through a parent (TKT-5 depends on TKT-7, which depends on TKT-5's parent) is
found like one through depends_on alone: refused where a dependency or a parent is set (`closes`), and opened in
data that has one (`cut`: one dependency of the circle is dropped when the project loads).
"""
import re
from itertools import pairwise

MET = ("done",)
BROKEN = ("failed", "cancelled")  # a dependency in one of these is never met
GONE = ("cancelled",)  # such a ticket waits for nothing, and its parent does not wait for it
_NUMBER = re.compile(r"\d+")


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


def waits(tickets: list[dict]) -> dict[str, list[tuple[str, str]]]:
    """What every ticket waits for before it is DONE, as (the ticket, whose depends_on names it): its dependencies,
    those of its ancestors (a sub-task waits for what its parent waits for) and its sub-tasks, those with "" as the
    owner (a parent is DONE when they are). Cancelled tickets are left out."""
    live = {t["id"]: t for t in tickets if t.get("status") not in GONE}
    out: dict[str, list[tuple[str, str]]] = {i: [] for i in live}
    for i, t in live.items():
        up, seen = i, set[str]()
        while up in live and up not in seen:  # its own, then its ancestors'
            seen.add(up)
            out[i] += [(d, up) for d in live[up].get("depends_on") or [] if d in live]
            up = live[up].get("parent") or ""
        parent = t.get("parent") or ""
        if parent in live and parent != i:
            out[parent].append((i, ""))
    return out


def _graph(tickets: list[dict]) -> dict[str, list[str]]:
    return {i: list(dict.fromkeys(d for d, _ in out)) for i, out in waits(tickets).items()}


def _never(graph: dict[str, list[str]]) -> set[str]:
    """The tickets that are on a circle or wait for one: what is left once every ticket that waits for nothing (any
    more) is taken away, again and again."""
    need = {i: len(out) for i, out in graph.items()}
    waited: dict[str, list[str]] = {i: [] for i in graph}
    for i, out in graph.items():
        for d in out:
            waited[d].append(i)
    free = [i for i, n in need.items() if not n]
    while free:
        for i in waited[free.pop()]:
            need[i] -= 1
            if not need[i]:
                free.append(i)
    return {i for i, n in need.items() if n}


def _path(graph: dict[str, list[str]], tid: str) -> list[str]:
    """The shortest circle through `tid`, starting and ending with it ([] when there is none)."""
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


def _circles(graph: dict[str, list[str]]) -> set[str]:
    return {i for i in _never(graph) if _path(graph, i)}


def on_cycle(tickets: list[dict]) -> set[str]:
    """Tickets that wait for themselves, directly or not (`waits`): they can never start."""
    return _circles(_graph(tickets))


def cycle_path(tickets: list[dict], tid: str) -> list[str]:
    """One circle of waiting through `tid`, starting and ending with it ([] when there is none)."""
    return _path(_graph(tickets), tid)


def _number(tid: str) -> int:
    found = _NUMBER.search(tid)
    return int(found.group()) if found else 0


def closes(tickets: list[dict], tid: str, deps: list[str] | None = None, parent: str | None = None) -> list[str]:
    """The circle that these dependencies (and this parent) of `tid` close: tickets that would wait for each other,
    the first one again at the end; [] when they close none. `tid` may be a ticket that is not in the list yet. A
    circle the data has already is not counted: it is not this change that makes it."""
    now = next((t for t in tickets if t["id"] == tid), {"id": tid, "status": "backlog"})
    changed = {**now, **({} if deps is None else {"depends_on": list(deps)}),
               **({} if parent is None else {"parent": parent})}
    graph = _graph([*(t for t in tickets if t["id"] != tid), changed])
    new = _circles(graph) - on_cycle(tickets)
    if not new:
        return []
    return _path(graph, tid if tid in new else min(new, key=_number))


def would_cycle(tickets: list[dict], tid: str, deps: list[str]) -> bool:
    """Whether `tid` depending on `deps` closes a circle."""
    return bool(closes(tickets, tid, deps=deps))


def cut(tickets: list[dict]) -> tuple[str, str, list[str]] | None:
    """The dependency to drop so that one circle opens: (the ticket whose depends_on names it, the dependency, the
    circle). Of a circle's dependencies it is the one on the ticket created last, seen from the ticket that names
    it: tickets are created in the order they are needed, so that one was added afterwards. None when there is no
    circle, or none that a dependency keeps closed (tickets that are each other's parent)."""
    edges = waits(tickets)
    graph = {i: list(dict.fromkeys(d for d, _ in out)) for i, out in edges.items()}
    for tid in sorted(_circles(graph), key=_number):
        path = _path(graph, tid)
        named = [(owner, b) for a, b in pairwise(path) for d, owner in edges[a] if d == b and owner]
        if named:
            owner, dep = max(named, key=lambda e: _number(e[1]) - _number(e[0]))
            return owner, dep, path
    return None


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
