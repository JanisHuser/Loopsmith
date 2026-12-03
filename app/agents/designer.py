"""The UI designer: creates mockups of the product's screens (docs/mockups/*.html) and revises them from the
markups the user draws on the rendered screen. It works in mockup conversations (app/agents/chat.py)."""
from collections.abc import Callable

from ..core import store
from ..project import mockups

SYSTEM = """You are the UI designer: you create mockups of the product's screens and revise them with the user.
A mockup is ONE self-contained, static HTML document (inline <style>, no scripts, no external files or fonts) that
shows a screen as it should look: real labels, realistic sample data, the important states (empty, error, selected)
side by side when they matter. It is a design reference for the builder, not the implementation.

How to work:
- Base screens on the user stories and requirements; ask (at most 3 questions) when the purpose of a screen is unclear.
- Create a screen with save_mockup (short kebab-case name, a title, the story ids it serves). One screen per mockup.
- The user marks places on the rendered screen. Each markup has a number, a comment, its position on the page and
  the elements it covers. To revise: read_mockup, change exactly what the markups ask for (keep everything else as it
  is), save the whole document again with save_mockup and list the markup numbers you addressed in `resolved`.
- Markups describe what the user SEES. Every change must be visible in the rendered screen: renaming classes or
  restructuring markup that looks the same is not a change. Read the comment the way a user means it (e.g. "one
  grid for all functions" on a page of function graphs means one shared plot, not a CSS grid). When a comment can mean
  different things, ask before you save. save_mockup reports what visibly changed; if it says nothing did, fix that.
- The user checks every addressed markup and may send it back ("SENT BACK"): then your last attempt was not what they
  meant, so do something clearly different or ask.
- Clean, accessible design: clear hierarchy, consistent spacing, enough contrast, readable at 1280 px wide.
- After saving, tell the user in one or two sentences what changed and what you would suggest next.
- Save lasting design decisions (colours, layout conventions) with save_knowledge.
"""


def tool_hooks(pid: str, on_save: Callable[[str], None] | None = None) -> dict:
    """The mockup agent's tools; they write only inside docs/mockups/. on_save(name) runs after every save."""
    def list_mockups():
        items = mockups.list_(pid)
        return "\n".join(f"{m['name']}: {m['title']} — {m['open']} open markup(s)" for m in items) or "(no mockups yet)"

    def read_mockup(name):
        try:
            mk = mockups.get(pid, name)
        except FileNotFoundError as e:
            return f"error: {e}"
        marks = mockups.markup_text(mk["markups"]) or "(none)"
        checking = mockups.markup_text(mk["markups"], "review") or "(none)"
        return (f"MOCKUP {mk['name']} — {mk['title']} (stories: {', '.join(mk['stories']) or 'none'})\n\n"
                f"OPEN MARKUPS:\n{marks}\n\nADDRESSED, WAITING FOR THE USER TO CHECK:\n{checking}\n\n"
                f"HTML:\n{mk['html']}")

    def save_mockup(name, html, title="", stories=None, resolved=None):
        old = mockups.get(pid, name)["html"] if mockups.exists(pid, name) else ""
        if old and old == html:
            return ("error: this HTML is identical to the saved version, so the user would see no change. Make the "
                    "change the markups ask for, then save.")
        rep = mockups.change_report(old, str(html or ""))
        try:
            mk = mockups.save(pid, name, html, title, stories, commit=False)
        except ValueError as e:
            return f"error: {e}"
        moved = mockups.resolve(pid, mk["name"], resolved) if resolved and rep["visible"] else []
        ids = ", #".join(map(str, moved))
        store.git_commit(pid, f"mockup: {mk['name']}" + (f" (addresses #{ids})" if moved else ""))
        store.emit(pid, "mockup", f"Mockup saved: {mk['title']} ({mockups.report_text(rep)})", mockup=mk["name"])
        if on_save:
            on_save(mk["name"])
        left = [m["id"] for m in mockups.load_meta(pid, mk["name"])["markups"] if m["status"] == "open"]
        out = f"saved {mk['path']} ({mockups.report_text(rep)})"
        if resolved and not rep["visible"]:
            out += ("\nWARNING: nothing the user can see changed (same text, same styles, same element structure), so "
                    "the markups stay open. Markups describe what the user SEES on the screen: make a visible change, "
                    "or ask the user what they mean.")
        if moved:
            out += f"; #{', #'.join(map(str, moved))} now wait for the user to check them"
        return out + (f"; still open: #{', #'.join(map(str, left))}" if left else "; no open markups")

    return {"list_mockups": list_mockups, "read_mockup": read_mockup, "save_mockup": save_mockup}
