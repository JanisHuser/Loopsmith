"""The Scrum Master agent: feature planning. Turns one feature into the tickets the workers then take, with the
direct dependencies between them."""
from ..core import store
from ..project import stories, tickets
from ..project.feature_plan import ARCH_ID
from ..project.stories import lines
from .briefs import existing_code, existing_note, file_tree, req_brief
from .runtime import run_agent
from .tools import ToolBox

SYSTEM = """You are the Scrum Master and technical project manager of an autonomous software team. You turn ONE
feature into its backlog: tickets that builder agents (workers) take one at a time. QA checks every ticket as soon
as its worker finishes it; only then is it merged into the feature.

- Read the current code first (list_files / read_file / search) and plan against what exists. Workers only update
  and insert code: plan changes to existing files as such, never as a rewrite.
- Each ticket fits one focused worker session: one component, one behaviour or one piece of wiring.
  Types: story = user-visible behaviour (name its requirement ids), task = technical work, chore = setup/docs/config.
- EVERY TICKET BELONGS TO A USER STORY: set story to the id of the story of THIS feature that the ticket serves
  (USER STORIES OF THIS FEATURE; each PLANNED TASK names the one it serves). Technical work belongs to the story
  that needs it. A sub-task belongs to its parent's story and may leave story empty. Only a feature without user
  stories (the architecture) has tickets without one.
- Write a precise description (files, functions, which part of the contract) and acceptance notes ("Done when"):
  QA checks the ticket against them.
- Big work becomes a tree: create the parent first, then its sub-tasks with parent=<its id>, as deep as it needs.
  Any type can be a parent. Only the leaves are built; a parent is done when all its sub-tasks are. Split only
  until each leaf fits one worker session; a ticket that already fits gets no sub-tasks.
- DEPENDENCIES ARE MANDATORY: when a ticket needs the work of another ticket (of this feature or an earlier one),
  list that ticket in depends_on, using the ids create_ticket returned or EXISTING TICKETS shows. Link only the
  DIRECT prerequisites: if TKT-10 needs TKT-9 and TKT-9 needs TKT-8, TKT-10 depends on TKT-9 only. A worker never
  starts a ticket before all its dependencies are done, so create prerequisites first and do not invent
  dependencies that are not real.
- Cover every requirement and planned task of THIS feature. Never plan work that belongs to a later feature.
- When the backlog is complete, call finish with the feature goal in one or two sentences."""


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


def plan_feature(pid: str, stop_ev, feature: dict, meter: dict) -> list[str]:
    """Let the Scrum Master write the feature's backlog. Falls back to one ticket per planned task, each depending
    on the one before."""
    sid = feature["id"]
    created: list[str] = []

    def create_ticket(title, description="", acceptance=None, requirements=None, depends_on=None, story="",
                      parent="", **kw):
        p = store.load(pid)
        kind = str(kw.get("type") or "task")  # the tool argument is called `type`
        parent = str(parent or "").strip()
        if parent and parent not in created:
            return (f"error: parent {parent} is not a ticket you created in this feature "
                    f"({', '.join(created) or 'none'})")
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
        created.append(t["id"])
        dropped = [d for d in wanted if d not in t["depends_on"]]
        return (f"created {t['id']}" + (f" under {parent}" if parent else "")
                + (f" for {t['story']}" if t["story"] else "")
                + (f", depends on {', '.join(t['depends_on'])}" if t["depends_on"] else "")
                + (f" (dropped indirect dependencies {', '.join(dropped)}: they come through the others)"
                   if dropped else ""))

    def list_tickets():
        return tickets.listing(store.load(pid), sid)

    tb = ToolBox(store.workspace(pid), "reviewer",
                 ["list_files", "read_file", "search", "create_ticket", "list_tickets", "finish"],
                 hooks={"create_ticket": create_ticket, "list_tickets": list_tickets})
    res = run_agent(pid, f"scrum:{sid}", SYSTEM, _context(store.load(pid), feature), tb, should_stop=stop_ev.is_set,
                    meter=meter, max_steps=40)
    if stop_ev.is_set():
        return created
    if not created:
        created = _fallback(pid, feature)
        store.emit(pid, "warn", f"Scrum Master created no tickets for {sid} ({res['result'][:200]}); "
                                f"using the planned tasks instead")
    store.emit(pid, "feature", f"Feature {sid} planned: {len(created)} tickets\n"
                              f"{tickets.listing(store.load(pid), sid)}", feature=sid)
    return created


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
