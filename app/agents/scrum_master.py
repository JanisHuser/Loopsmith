"""The Scrum Master agent: feature planning. Turns one feature into the tickets the workers then take, with the
direct dependencies between them."""
import re

from ..core import store
from ..project import stories, tickets
from ..project.feature_plan import ARCH_ID
from ..project.stories import lines
from .base import ToolAgent
from .briefs import existing_code, existing_note, file_tree, req_brief


def _arch_label(p: dict, feature: dict) -> str:
    if feature["id"] != ARCH_ID:
        return ""
    if existing_code(p):
        return " (groundwork: only the shared preparations of the new parts, inside the existing architecture)"
    return " (architecture: the skeleton of the whole system)"


def _context(p: dict, feature: dict) -> str:
    reqs = {r["id"]: r for r in p["requirements"]}
    planned = [t for t in p["plan"]["tasks"] if t.get("feature") == feature["id"]]
    own = tickets.feature_stories(p, feature["id"])

    def serves(t: dict) -> str:
        story = tickets.story_for(p, feature["id"], t["requirements"]) if own else ""
        return f" · story {story}" if story else ""
    later = [s for s in p["plan"]["features"] if int(s["id"][1:]) > int(feature["id"][1:])]
    tree = file_tree(p["id"])
    return "\n".join([
        f"Project: {p['name']}\nStack: {p['plan']['stack']}\n\nCONTRACT:\n{p['plan']['contract']}", "",
        f"FEATURE TO PLAN: {feature['id']}: {feature['goal']}"
        + (f" (builds on {', '.join(feature['after'])})" if feature.get("after") else "")
        + _arch_label(p, feature) + existing_note(p), "",
        "USER STORIES OF THIS FEATURE:", *([stories.brief(st) for st in p.get("stories") or []
                                           if st["id"] in (feature.get("stories") or [])] or ["(none)"]), "",
        "REQUIREMENTS OF THIS FEATURE (each is verified by its own acceptance test):",
        *([req_brief(reqs[r]) for r in feature["requirements"] if r in reqs] or ["(none: technical feature)"]), "",
        "PLANNED TASKS (from the architect; refine them into tickets):",
        *[f"PLANNED TASK {t['id']}: {t['title']}: {t.get('details', '')} ({', '.join(t['requirements'])})"
          + serves(t) for t in planned], "",
        "LATER FEATURES (not now):", *([f"- {s['id']}: {s['goal']}" for s in later] or ["(none)"]), "",
        f"EXISTING TICKETS (depend on them where this feature needs their work):\n{tickets.listing(p)}", "",
        f"CURRENT FILES:\n{tree}"])


def _fallback(pid: str, feature: dict) -> list[str]:
    p = store.load(pid)
    out: list[str] = []
    for t in p["plan"]["tasks"]:
        if t.get("feature") == feature["id"]:
            kind = "task" if feature["id"] == ARCH_ID or not t["requirements"] else "story"
            out.append(tickets.add(p, feature["id"], t["title"], kind, t.get("details", ""),
                                   requirements=t["requirements"], depends_on=out[-1:], by="planner")["id"])
    store.save(p)
    return out


def _same(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def duplicate(p: dict, sid: str, title: str) -> dict | None:
    """The ticket of feature `sid` that already has `title` (case, spaces and punctuation aside). A Scrum Master
    planned a feature flat and then again as a tree under a story, and every task was built twice."""
    key = _same(title)
    return next((t for t in tickets.for_feature(p, sid) if t["type"] != "bug" and _same(t["title"]) == key), None)


class ScrumMaster(ToolAgent):
    """Writes the backlog of `feature`."""
    name = "scrum"
    skills = ("plan-feature",)
    tools = ("list_files", "read_file", "search", "create_ticket", "list_tickets", "finish")
    max_steps = 40

    def __init__(self, pid: str, feature: dict, **kw):
        super().__init__(pid, **kw)
        self.feature, self.sid = feature, feature["id"]
        self.role = f"{self.name}:{self.sid}"
        self.created: list[str] = []

    def hooks(self):
        return {"create_ticket": self.create_ticket, "list_tickets": self.list_tickets}

    def create_ticket(self, title, description="", acceptance=None, requirements=None, depends_on=None, story="",
                      parent="", **kw) -> str:
        sid = self.sid
        p = store.load(self.pid)
        if (twin := duplicate(p, sid, str(title))) is not None:
            return (f"error: {twin['id']} already is \"{twin['title']}\" in {sid}: each piece of work is one "
                    f"ticket. Name it in depends_on where another ticket needs its work, or go on with the next one")
        kind = str(kw.get("type") or "task")  # the tool argument is called `type`
        parent = str(parent or "").strip()
        if parent and parent not in self.created:
            return (f"error: parent {parent} is not a ticket you created in this feature "
                    f"({', '.join(self.created) or 'none'})")
        story = str(story or "").strip().upper()
        own = tickets.feature_stories(p, sid)
        if own and not story and parent:
            story = (tickets.get(p, parent) or {}).get("story") or ""
        if own and story not in own:
            what = f"{story} is not a user story of this feature" if story else "story is missing"
            return (f"error: {what}: every ticket belongs to the user story of {sid} it serves "
                    f"(story = one of {', '.join(own)})")
        wanted = [str(d).strip().upper() for d in stories.ids(depends_on)]
        unknown = [d for d in wanted if tickets.get(p, d) is None]
        if unknown:
            return f"error: depends_on names unknown tickets {', '.join(unknown)}: create them first"
        t = tickets.add(p, sid, str(title), kind, str(description), lines(acceptance), stories.ids(requirements),
                        wanted, story=story if own else "", parent=parent)
        store.save(p)
        self.created.append(t["id"])
        dropped = [d for d in wanted if d not in t["depends_on"]]
        return (f"created {t['id']}" + (f" under {parent}" if parent else "")
                + (f" for {t['story']}" if t["story"] else "")
                + (f", depends on {', '.join(t['depends_on'])}" if t["depends_on"] else "")
                + (f" (dropped indirect dependencies {', '.join(dropped)}: they come through the others)"
                   if dropped else ""))

    def list_tickets(self) -> str:
        return tickets.listing(store.load(self.pid), self.sid)

    def task(self) -> str:
        return _context(self.project, self.feature)

    def plan(self) -> list[str]:
        """The ids of the tickets it wrote. Falls back to one ticket per planned task, each depending on the one
        before."""
        res = self.run()
        if self.should_stop():
            return self.created
        if not self.created:
            self.created = _fallback(self.pid, self.feature)
            store.emit(self.pid, "warn", f"Scrum Master created no tickets for {self.sid} ({res['result'][:200]}); "
                                         f"using the planned tasks instead")
        store.emit(self.pid, "feature", f"Feature {self.sid} planned: {len(self.created)} tickets\n"
                                        f"{self.list_tickets()}", feature=self.sid)
        return self.created
