"""What a plugin's source gives (plugins.Import), put into the project (no LLM, not saved here).

Everything taken over remembers where it came from: source = {"plugin", "key"}. Importing again updates the same items
instead of adding new ones, with the rules of a user's edit: an unchanged requirement keeps its acceptance check and
verdict, a changed one is verified again. Nothing is ever deleted: what the source no longer has is reported. Tickets
already being worked on or done are left alone.
"""
from typing import Any

from ..core import plugins
from . import tickets
from .requirements import normalize_criteria, put_requirements, put_stories
from .stories import next_id

EDITABLE = ("backlog", "ready", "blocked")  # tickets nobody works on yet


def find(items: list[dict], plugin: str, key: str, title: str = "") -> dict | None:
    """The item taken over from `key`, else one of the same title that came from nowhere (the Realist rewrites the
    requirements without their source)."""
    hit = next((x for x in items if x.get("source") == {"plugin": plugin, "key": key}), None)
    return hit or next((x for x in items if title and not x.get("source") and x.get("title") == title), None)


class Report:
    """What an import does, for the user: one line per item."""
    def __init__(self) -> None:
        self.created: list[str] = []
        self.updated: list[str] = []
        self.unchanged = 0
        self.gone: list[str] = []
        self.notes: list[str] = []

    def note(self, line: str, before: dict | None, after: dict) -> None:
        if before is None:
            self.created.append(line)
        elif any(before.get(k) != v for k, v in after.items() if k != "source"):
            self.updated.append(line)
        else:
            self.unchanged += 1

    def as_dict(self) -> dict:
        return dict(vars(self))


def _valid(kind: str, items: list[Any], report: Report) -> list[Any]:
    """The items with a key of their own and a title."""
    seen: set[str] = set()
    out = []
    for x in items:
        x.key, x.title = str(x.key).strip(), str(x.title).strip()[:200]
        if not x.key or not x.title or x.key in seen:
            report.notes.append(f"{kind} {x.title or x.key or '(no name)'} left out: it needs a title and its own key")
            continue
        seen.add(x.key)
        out.append(x)
    return out


def _gone(report: Report, items: list[dict], plugin: str, keys: set[str]) -> None:
    report.gone += [f"{x['id']} {x['title']}" for x in items
                    if (x.get("source") or {}).get("plugin") == plugin and x["source"]["key"] not in keys]


def _requirements(p: dict, plugin: str, given: list[plugins.Requirement], report: Report) -> dict[str, str]:
    items = [dict(r) for r in p["requirements"]]
    ids = {}
    given = _valid("requirement", given, report)
    for g in given:
        criteria = normalize_criteria(g.acceptance_criteria)
        if not criteria:
            report.notes.append(f"requirement {g.title} left out: it has no acceptance criteria")
            continue
        new = {"title": g.title, "description": g.description.strip(), "acceptance_criteria": criteria,
               "priority": g.priority if g.priority in ("must", "should", "could") else "must",
               "kind": "non_functional" if g.kind == "non_functional" else "functional",
               "source": {"plugin": plugin, "key": g.key}}
        cur = find(items, plugin, g.key, g.title)
        before = dict(cur) if cur else None
        if cur is None:
            cur = {"id": next_id(items, "REQ"), "verification": "automated"}
            items.append(cur)
        cur.update(new)
        ids[g.key] = cur["id"]
        report.note(f"{cur['id']} {g.title}", before, new)
    if given:
        _gone(report, items, plugin, {g.key for g in given})
        put_requirements(p, items)
    return ids


def _stories(p: dict, plugin: str, given: list[plugins.Story], reqs: dict[str, str], report: Report) -> None:
    items = [dict(s) for s in p.get("stories") or []]
    given = _valid("story", given, report)
    found: list[tuple[plugins.Story, dict, dict | None]] = []
    for g in given:
        cur = find(items, plugin, g.key, g.title)
        before = dict(cur) if cur else None
        if cur is None:
            cur = {"id": next_id(items, "US")}
            items.append(cur)
        found.append((g, cur, before))
    ids = {g.key: cur["id"] for g, cur, _ in found}
    borrowed = {r["id"] for r in p["requirements"] if (r.get("source") or {}).get("plugin") == plugin}
    for g, cur, before in found:
        own = [r for r in cur.get("requirements") or [] if r not in borrowed]  # links made in Loopsmith stay
        new = {"title": g.title, "description": g.description.strip(),
               "story": {"as_a": g.as_a.strip(), "i_want": g.i_want.strip(), "so_that": g.so_that.strip()},
               "requirements": list(dict.fromkeys([*own, *(reqs[k] for k in g.requirements if k in reqs)])),
               "edge_cases": [x.strip() for x in g.edge_cases if x.strip()],
               "depends_on": [ids[k] for k in g.depends_on if k in ids and k != g.key],
               "source": {"plugin": plugin, "key": g.key}}
        cur.update(new)
        report.note(f"{cur['id']} {g.title}", before, new)
    if given:
        _gone(report, items, plugin, set(ids))
        put_stories(p, items)


def _active_feature(p: dict) -> str:
    """Where new tickets go: the feature being built. One that has not started is planned by the Scrum Master first,
    which it skips once the feature has tickets."""
    return next((f["id"] for f in (p.get("plan") or {}).get("features") or [] if f["status"] == "active"), "")


def _tickets(p: dict, plugin: str, given: list[plugins.Ticket], reqs: dict[str, str], report: Report) -> None:
    given = _valid("ticket", given, report)
    feature = _active_feature(p)
    ids: dict[str, str] = {}
    waiting = 0
    for g in given:
        cur = find(tickets.all_(p), plugin, g.key)
        acceptance = [a.strip() for a in g.acceptance if a.strip()]
        if cur is None:
            if not feature:
                waiting += 1
                continue
            cur = tickets.add(p, feature, g.title, g.type, g.description, acceptance,
                              [reqs[k] for k in g.requirements if k in reqs], by=plugin, priority=g.priority)
            cur["source"] = {"plugin": plugin, "key": g.key}
            report.note(f"{cur['id']} {g.title}", None, {})
        elif cur["status"] in EDITABLE:
            before = dict(cur)
            tickets.edit(p, cur["id"], plugin, g.title, g.description, acceptance)
            report.note(f"{cur['id']} {g.title}", before, {k: cur[k] for k in ("title", "description", "acceptance")})
        else:
            report.unchanged += 1
        ids[g.key] = cur["id"]
    for g in given:
        deps = [ids[k] for k in g.depends_on if k in ids]
        cur = tickets.get(p, ids[g.key]) if g.key in ids else None
        if cur is None or cur["status"] not in EDITABLE or set(deps) <= set(cur["depends_on"]):
            continue
        try:
            tickets.set_depends(p, cur["id"], [*cur["depends_on"], *deps], plugin)
        except ValueError as e:  # a cycle in the source
            report.notes.append(f"{cur['id']}: {e}")
    for sid in {t["feature"] for t in tickets.all_(p) if t["id"] in ids.values()}:
        tickets.refresh(p, sid)
    if waiting:
        report.notes.append(f"{waiting} ticket(s) wait: tickets belong to a feature that is being built and there is "
                            f"none now. Import again once the loop has started a feature.")


def apply(p: dict, plugin: str, given: plugins.Import) -> dict:
    """Put `given` into `p` (changed in place). Returns {created, updated, unchanged, gone, notes}."""
    report = Report()
    report.notes += given.notes
    reqs = _requirements(p, plugin, given.requirements, report)
    _stories(p, plugin, given.stories, reqs, report)
    _tickets(p, plugin, given.tickets, reqs, report)
    return report.as_dict()
