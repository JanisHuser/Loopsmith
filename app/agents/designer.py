"""The UI designer: creates mockups of the product's screens (docs/mockups/*.html) and revises them from the
markups the user draws on the rendered screen. It works in mockup chats (app/agents/chat.py)."""
from collections.abc import Callable

from ..core import store
from ..project import mockups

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
