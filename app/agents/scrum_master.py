"""The Scrum Master agent: feature planning. Turns one feature into the tickets the workers then take, with the
direct dependencies between them."""
import re
from typing import Any

from ..core import store
from ..domain import criteria, leaves
from ..project import stories, ticket_deps, tickets
from ..project.feature_plan import ARCH_ID, own_criteria
from ..project.stories import lines
from ..workspace import structure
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
    texts = criteria.of(p)
    own = own_criteria(p, feature) if feature["id"] != ARCH_ID else []
    return "\n".join([
        f"Project: {p['name']}\nStack: {p['plan']['stack']}\n\nCONTRACT:\n{p['plan']['contract']}", "",
        f"FEATURE TO PLAN: {feature['id']}: {feature['goal']}"
        + (f" (builds on {', '.join(feature['after'])})" if feature.get("after") else "")
        + _arch_label(p, feature) + existing_note(p), "",
        "USER STORIES OF THIS FEATURE:", *([stories.brief(st) for st in p.get("stories") or []
                                           if st["id"] in (feature.get("stories") or [])] or ["(none)"]), "",
        "REQUIREMENTS OF THIS FEATURE (each is verified by its own acceptance test):",
        *([req_brief(reqs[r]) for r in feature["requirements"] if r in reqs] or ["(none: technical feature)"]), "",
        "CRITERIA THIS FEATURE DELIVERS (each in exactly one leaf):",
        *([f"- {c}: {texts.get(c, '')}" for c in own] or ["(none)"]),
        f"Leaf limits: at most {leaves.MAX_CRITERIA} criteria, at most {leaves.MAX_FILES} files (tests not counted), "
        f"done_when tests named path::name", "",
        "PLANNED TASKS (from the architect; refine them into tickets):",
        *[f"PLANNED TASK {t['id']}: {t['title']}: {t.get('details', '')} ({', '.join(t['requirements'])})"
          + serves(t) for t in planned], "",
        "LATER FEATURES (not now):", *([f"- {s['id']}: {s['goal']}" for s in later] or ["(none)"]), "",
        f"EXISTING TICKETS (depend on them where this feature needs their work):\n{tickets.listing(p)}", "",
        f"CURRENT FILES:\n{tree}"])


def _fallback(pid: str, feature: dict) -> list[str]:
    def add(p: dict) -> list[str]:
        out: list[str] = []
        for t in p["plan"]["tasks"]:
            if t.get("feature") == feature["id"]:
                kind = "task" if feature["id"] == ARCH_ID or not t["requirements"] else "story"
                out.append(tickets.add(p, feature["id"], t["title"], kind, t.get("details", ""),
                                       requirements=t["requirements"], depends_on=out[-1:], by="planner")["id"])
        return out
    return store.mutate(pid, add)


def _same(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def duplicate(p: dict, sid: str, title: str) -> dict | None:
    """The ticket of feature `sid` that already has `title` (case, spaces and punctuation aside). A Scrum Master
    planned a feature flat and then again as a tree under a story, and every task was built twice."""
    key = _same(title)
    return next((t for t in tickets.for_feature(p, sid) if t["type"] != "bug" and _same(t["title"]) == key), None)


def _followup(gaps: dict) -> str:
    """The second run's correction: what the coverage check found and how to fix it."""
    out = [f"COVERAGE CHECK: no leaf delivers {', '.join(gaps['missing'])}. Create the missing leaves now "
           f"(create_ticket with criteria, files, interface and done_when), each criterion in exactly one leaf; "
           f"the tickets you created are kept (list_tickets shows them)."]
    out += [f"{c} is delivered by {', '.join(ts)}: {ts[0]} keeps it; give it to no other leaf."
            for c, ts in gaps["twice"].items()]
    return "\n".join(out) + "\n\n"


FINDING = ("REVIEW FINDING ON {parent} ({title}): its sub-tasks are built, but its review found:\n{finding}\n\n"
           "Create exactly ONE new leaf under {parent} (parent={parent}) that fixes this: its files, interface and "
           "done_when tests as for any leaf (criteria only if it delivers one). Then finish. Do not create anything "
           "else.\n\n")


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
        self.followup = ""  # the coverage check's correction, before the context of the second run
        self.twins_told: set[str] = set()  # files refused once for the name of an existing module

    def hooks(self):
        return {"create_ticket": self.create_ticket, "list_tickets": self.list_tickets}

    def create_ticket(self, title, description="", acceptance=None, requirements=None, depends_on=None, story="",
                      parent="", criteria=None, files=None, interface="", done_when=None, **kw) -> str:
        # Features are planned side by side: the ticket's number comes from the project as it is loaded, so nobody
        # adds one or changes a ticket between that load and the save (two lanes made the same TKT-n, and the later
        # save took the other lane's ticket and its transitions away).
        with store.repo_lock:
            return self._create(title, description, acceptance, requirements, depends_on, story, parent, criteria,
                                files, interface, done_when, **kw)

    def _create(self, title, description, acceptance, requirements, depends_on, story, parent, criteria, files,
                interface, done_when, **kw) -> str:
        sid = self.sid
        p = store.load(self.pid)
        spec: dict[str, Any] = {"title": str(title), "criteria": [c.upper() for c in stories.ids(criteria)],
                                "files": stories.ids(files), "done_when": lines(done_when)}
        if (twin := duplicate(p, sid, str(title))) is not None:
            return (f"error: {twin['id']} already is \"{twin['title']}\" in {sid}: each piece of work is one "
                    f"ticket. Name it in depends_on where another ticket needs its work, or go on with the next one")
        kind = str(kw.get("type") or "task")  # the tool argument is called `type`
        parent = str(parent or "").strip()
        if parent and parent not in self.created:
            return (f"error: parent {parent} is not a ticket you created in this feature "
                    f"({', '.join(self.created) or 'none'})")
        if refused := self._refuse_spec(p, spec, parent):
            return refused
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
                        wanted, story=story if own else "", parent=parent, criteria=spec["criteria"],
                        files=spec["files"], interface=str(interface or ""), done_when=spec["done_when"])
        store.save(p)
        self.created.append(t["id"])
        above = {a["id"] for a in tickets.ancestors(p, t["id"])}
        own = [d for d in wanted if d in above]
        circle = {d: " → ".join(path) for d in wanted if d not in t["depends_on"] and d not in own
                  and (path := ticket_deps.closes(tickets.all_(p), t["id"], deps=[*t["depends_on"], d]))}
        dropped = [d for d in wanted if d not in t["depends_on"] and d not in own and d not in circle]
        return (f"created {t['id']}" + (f" under {parent}" if parent else "")
                + (f" for {t['story']}" if t["story"] else "")
                + (f", depends on {', '.join(t['depends_on'])}" if t["depends_on"] else "")
                + (f" (dropped indirect dependencies {', '.join(dropped)}: they come through the others)"
                   if dropped else "")
                + (f" (not on {', '.join(own)}: a sub-task never waits for its parent, which is done when its "
                   f"sub-tasks are; it waits for what the parent depends on)" if own else "")
                + "".join(f" (not on {d}: {path} would wait for each other and never start)"
                          for d, path in circle.items()))

    def _refuse_spec(self, p: dict, spec: dict, parent: str) -> str:
        """Why the ticket cannot be created as it is ('' when it can): criteria not of this feature, a parent that is
        a leaf, criteria without files, or a leaf that is too big or underspecified (domain/leaves.py)."""
        valid = own_criteria(p, self.feature) if self.sid != ARCH_ID else []
        if unknown := [c for c in spec["criteria"] if c not in valid]:
            return (f"error: {', '.join(unknown)} {'is' if len(unknown) == 1 else 'are'} not a criterion of "
                    f"{self.sid}: criteria are ids of this feature's criteria ({', '.join(valid) or 'none'})")
        if parent and leaves.is_spec(tickets.get(p, parent) or {}):
            return (f"error: {parent} is a leaf (it names files): only a ticket without files gets sub-tasks. "
                    f"Create a parent without files, or make this work part of {parent}'s own leaves")
        if spec["criteria"] and not spec["files"]:
            return ("error: criteria belong to a leaf: name its files and done_when too (a leaf), or leave criteria "
                    "off a parent (its sub-tasks deliver them)")
        if spec["files"] and (found := leaves.problems(spec)):
            return (f"error: \"{spec['title']}\" is not a valid leaf:\n" + "\n".join(f"- {x}" for x in found)
                    + "\nSplit it into sub-tasks (create a parent without files, then leaves with parent=<its id>), "
                      "or fix the field")
        return self._twins(p, spec)

    def _twins(self, p: dict, spec: dict) -> str:
        """A leaf that would create a module with the name of one that exists (or that another ticket of the feature
        creates), or code in a top-level directory the project has none in, is refused once (structure.misplaced):
        the recipe manager's TKT-23 was given src/app/models/recipe.py and src/app/repositories/recipe_repository.py
        beside src/models/recipe.py and src/repositories/, and 25 leaves of F6 recipes/, sync/, db/ and auth/."""
        have = structure.list_files(store.workspace(self.pid))
        planned = [f for t in tickets.for_feature(p, self.sid) for f in t.get("files") or []]
        for f in spec["files"]:
            if f in have or f in self.twins_told:
                continue
            found = structure.twins([*have, *planned], f)  # also what another ticket of the feature creates
            why = (structure.TWIN.format(path=f, twins=", ".join(dict.fromkeys(found[:4])))
                   + " Name that file in `files` instead." if found else structure.misplaced(have, f))
            if why:
                self.twins_told.add(f)
                return f"error: {why} If {f} is really meant, create the ticket again as it is: it is then created."
        return ""

    def list_tickets(self) -> str:
        return tickets.listing(store.load(self.pid), self.sid)

    def task(self) -> str:
        return self.followup + _context(self.project, self.feature)

    def coverage(self) -> dict | None:
        """leaves.coverage of this feature's criteria over its spec'd leaves; None when it is not checked: the
        architecture, a feature without criteria, a plan without spec'd leaves (old-style)."""
        p = store.load(self.pid)
        wanted = own_criteria(p, self.feature) if self.sid != ARCH_ID else []
        built = [t for t in tickets.for_feature(p, self.sid)
                 if t["status"] != "cancelled" and leaves.is_spec(t) and tickets.is_leaf(p, t)]
        if not wanted or not built:
            return None
        cov = leaves.coverage(wanted, built)
        return cov if cov["missing"] or cov["twice"] else None

    def _warn_coverage(self) -> None:
        p = store.load(self.pid)
        if self.sid != ARCH_ID and own_criteria(p, self.feature) and not any(
                leaves.is_spec(t) for t in tickets.for_feature(p, self.sid)):
            store.emit(self.pid, "warn", f"{self.sid} was planned without spec'd leaves (no ticket names its files): "
                                         f"which ticket delivers which criterion is not checked", feature=self.sid)
            return
        gaps = self.coverage()
        if not gaps:
            return
        if gaps["missing"]:
            store.emit(self.pid, "warn", f"No leaf of {self.sid} delivers {', '.join(gaps['missing'])}",
                       feature=self.sid)
        for c, ts in gaps["twice"].items():
            store.emit(self.pid, "warn", f"{c} is delivered by {', '.join(ts)} in {self.sid}: {ts[0]} keeps it",
                       feature=self.sid)

    def specify(self, finding: str, parent: dict) -> str | None:
        """A new leaf under `parent` for a finding of its review that none of its leaves owns (loop/parent_review.py):
        its id, None when the Scrum Master created none."""
        self.created = [parent["id"]]  # the one parent it may create under
        self.followup = FINDING.format(parent=parent["id"], title=parent["title"], finding=finding.strip()[:3000])
        self.run()
        new = [x for x in self.created if x != parent["id"]]
        return new[0] if new else None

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
        elif (gaps := self.coverage()) and gaps["missing"]:
            self.followup = _followup(gaps)
            self.__dict__.pop("project", None)  # the second run sees the tickets of the first
            self.run()  # one more run: it creates the missing leaves
            if self.should_stop():
                return self.created
        self._warn_coverage()
        store.emit(self.pid, "feature", f"Feature {self.sid} planned: {len(self.created)} tickets\n"
                                        f"{self.list_tickets()}", feature=self.sid)
        return self.created
