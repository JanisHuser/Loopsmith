"""The Scrum Master agent: sprint planning. Turns one sprint into the tickets the builder agents then take."""
from ..core import store
from ..project import stories, tickets
from ..project.stories import lines
from .briefs import existing_code, existing_note, file_tree, req_brief
from .runtime import run_agent
from .tools import ToolBox

SYSTEM = """You are the Scrum Master and technical project manager of an autonomous software team. At sprint
planning you turn ONE sprint into a sprint backlog: tickets that builder agents take one at a time.

- Read the current code first (list_files / read_file / search) and plan against what exists.
- Each ticket fits one focused builder session: one component, one behaviour or one piece of wiring.
  Types: story = user-visible behaviour (name its user story and requirement ids), task = technical work,
  chore = setup/docs/config.
- Write a precise description (files, functions, which part of the contract) and acceptance notes ("Done when").
- Big work becomes a tree: create the parent first, then its sub-tasks with parent=<its id>, as deep as it needs.
  Any type can be a parent. Only the leaves are built; a parent is done when all its sub-tasks are. Split only
  until each leaf fits one builder session; a ticket that already fits gets no sub-tasks.
- Use depends_on only for real ordering constraints, with ticket ids create_ticket returned.
- Cover every requirement and planned task of THIS sprint. Never plan work that belongs to a later sprint.
- When the backlog is complete, call finish with the sprint goal in one or two sentences."""


def _arch_label(p: dict, sprint: dict) -> str:
    if sprint["id"] != "S0":
        return ""
    if existing_code(p):
        return " (architecture sprint: only the skeleton of the new parts, added to the existing code)"
    return " (architecture sprint: the skeleton of the whole system)"


def _context(p: dict, sprint: dict) -> str:
    reqs = {r["id"]: r for r in p["requirements"]}
    planned = [t for t in p["plan"]["tasks"] if t.get("sprint") == sprint["id"]]
    later = [s for s in p["plan"]["sprints"] if int(s["id"][1:]) > int(sprint["id"][1:])]
    tree = file_tree(p["id"])
    return "\n".join([
        f"Project: {p['name']}\nStack: {p['plan']['stack']}\n\nCONTRACT:\n{p['plan']['contract']}", "",
        f"SPRINT TO PLAN: {sprint['id']}: {sprint['goal']}"
        + _arch_label(p, sprint) + existing_note(p), "",
        "USER STORIES OF THIS SPRINT:", *([stories.brief(st) for st in p.get("stories") or []
                                           if st["id"] in (sprint.get("stories") or [])] or ["(none)"]), "",
        "REQUIREMENTS OF THIS SPRINT (each is verified by its own acceptance test):",
        *([req_brief(reqs[r]) for r in sprint["requirements"] if r in reqs] or ["(none: technical sprint)"]), "",
        "PLANNED TASKS (from the architect; refine them into tickets):",
        *[f"PLANNED TASK {t['id']}: {t['title']}: {t.get('details', '')} ({', '.join(t['requirements'])})"
          for t in planned], "",
        "LATER SPRINTS (not now):", *([f"- {s['id']}: {s['goal']}" for s in later] or ["(none)"]), "",
        f"EXISTING TICKETS:\n{tickets.listing(p)}", "", f"CURRENT FILES:\n{tree}"])


def plan_sprint(pid: str, stop_ev, sprint: dict, meter: dict) -> list[str]:
    """Let the Scrum Master write the sprint backlog. Falls back to one ticket per planned task."""
    sid = sprint["id"]
    created: list[str] = []

    def create_ticket(title, description="", acceptance=None, requirements=None, depends_on=None, story="",
                      parent="", **kw):
        p = store.load(pid)
        kind = str(kw.get("type") or "task")  # the tool argument is called `type`
        parent = str(parent or "").strip()
        if parent and parent not in created:
            return f"error: parent {parent} is not a ticket you created in this sprint ({', '.join(created) or 'none'})"
        t = tickets.add(p, sid, str(title), kind, str(description), lines(acceptance), stories.ids(requirements),
                        stories.ids(depends_on), story=str(story or "").strip(), parent=parent)
        store.save(p)
        created.append(t["id"])
        return f"created {t['id']}" + (f" under {parent}" if parent else "")

    def list_tickets():
        return tickets.listing(store.load(pid), sid)

    tb = ToolBox(store.workspace(pid), "reviewer",
                 ["list_files", "read_file", "search", "create_ticket", "list_tickets", "finish"],
                 hooks={"create_ticket": create_ticket, "list_tickets": list_tickets})
    res = run_agent(pid, f"scrum:{sid}", SYSTEM, _context(store.load(pid), sprint), tb, should_stop=stop_ev.is_set,
                    meter=meter, max_steps=40)
    if stop_ev.is_set():
        return created
    if not created:
        created = _fallback(pid, sprint)
        store.emit(pid, "warn", f"Scrum Master created no tickets for {sid} ({res['result'][:200]}); "
                                f"using the planned tasks instead")
    store.emit(pid, "sprint", f"Sprint {sid} planned: {len(created)} tickets\n"
                              f"{tickets.listing(store.load(pid), sid)}", sprint=sid)
    return created


def _fallback(pid: str, sprint: dict) -> list[str]:
    p = store.load(pid)
    out = []
    for t in p["plan"]["tasks"]:
        if t.get("sprint") == sprint["id"]:
            kind = "task" if sprint["id"] == "S0" or not t["requirements"] else "story"
            out.append(tickets.add(p, sprint["id"], t["title"], kind, t.get("details", ""),
                                   requirements=t["requirements"], by="planner")["id"])
    store.save(p)
    return out
