"""UI mockups: static HTML screens the mockup agent designs, plus the user's visual markups on them.

A mockup is two files in the project's code, under docs/mockups/, so it travels with the repository and the builder
can read it like any other doc:
  <name>.html   the screen (self-contained HTML + CSS; previews never run its scripts)
  <name>.json   {"title", "stories", "markups": [...]}

A markup is a box (or a pin, w = h = 0) the user drew on the preview, in fractions of the page size, with a comment
and the elements the box covers (so a text-only model knows what was marked). Its status:
  open    waiting for the designer
  review  the designer says it is addressed; the user checks it and accepts (done) or sends it back (open again,
          `returned` counts how often, so the designer knows its last attempt was not what the user meant)
  done    accepted by the user
Every save is a commit, so the versions of a screen are the git history of its HTML file.
"""
import difflib
import json
import re
from collections import Counter
from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from ..workspace import gitview
from ..core import store
from ..agents.tools import id_list

MOCKUPS_DIR = "docs/mockups"
MAX_HTML = 200_000
STATUSES = ("open", "review", "done")


def name_of(name: str) -> str:
    """A safe base name: lower-case letters, digits and dashes, no extension."""
    base = re.sub(r"\.(html?|json)$", "", str(name or "").strip(), flags=re.I)
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")[:60] or "mockup"


def folder(pid: str) -> Path:
    return store.workspace(pid) / MOCKUPS_DIR


def _html(pid: str, name: str) -> Path:
    return folder(pid) / f"{name_of(name)}.html"


def _meta_file(pid: str, name: str) -> Path:
    return folder(pid) / f"{name_of(name)}.json"


def _meta(pid: str, name: str) -> dict:
    f = _meta_file(pid, name)
    try:
        data = json.loads(f.read_text()) if f.exists() else {}
    except json.JSONDecodeError:
        data = {}
    return {"title": data.get("title") or name_of(name), "stories": list(data.get("stories") or []),
            "markups": [normalize_markup(m, i + 1) for i, m in enumerate(data.get("markups") or [])]}


def _write_meta(pid: str, name: str, meta: dict) -> None:
    f = _meta_file(pid, name)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(meta, indent=1) + "\n")


def _frac(v: Any) -> float:
    try:
        return round(min(1.0, max(0.0, float(v))), 4)
    except (TypeError, ValueError):
        return 0.0


def normalize_markup(m: dict, default_id: int) -> dict:
    """Clamp the geometry to the page, keep only known fields."""
    try:
        mid = int(m.get("id") or default_id)
    except (TypeError, ValueError):
        mid = default_id
    x, y = _frac(m.get("x")), _frac(m.get("y"))
    targets = [str(t)[:300] for t in (m.get("targets") or [])][:5]
    try:
        returned = max(0, int(m.get("returned") or 0))
    except (TypeError, ValueError):
        returned = 0
    return {"id": mid, "x": x, "y": y, "w": min(_frac(m.get("w")), 1 - x), "h": min(_frac(m.get("h")), 1 - y),
            "comment": str(m.get("comment") or "").strip()[:2000], "targets": targets,
            "status": m.get("status") if m.get("status") in STATUSES else "open", "returned": returned}


def exists(pid: str, name: str) -> bool:
    return _html(pid, name).exists()


def list_(pid: str) -> list[dict]:
    d = folder(pid)
    if not d.is_dir():
        return []
    out = []
    for f in sorted(d.glob("*.html")):
        meta = _meta(pid, f.stem)
        out.append({"name": f.stem, "title": meta["title"], "path": f"{MOCKUPS_DIR}/{f.name}",
                    "stories": meta["stories"], "open": sum(1 for m in meta["markups"] if m["status"] == "open"),
                    "review": sum(1 for m in meta["markups"] if m["status"] == "review"),
                    "updated": f.stat().st_mtime})
    return out


def get(pid: str, name: str) -> dict:
    f = _html(pid, name)
    if not f.exists():
        raise FileNotFoundError(f"no mockup {name_of(name)}")
    return {"name": name_of(name), "path": f"{MOCKUPS_DIR}/{f.name}", "html": f.read_text(errors="replace"),
            **_meta(pid, name)}


def save(pid: str, name: str, html: str, title: str = "", stories: Any = None, commit: bool = True) -> dict:
    """Create or replace a mockup's HTML. Title and stories change only when given; markups stay."""
    if not str(html or "").strip():
        raise ValueError("the mockup HTML is empty")
    if len(html) > MAX_HTML:
        raise ValueError(f"the mockup is too large ({len(html)} characters, at most {MAX_HTML})")
    n = name_of(name)
    meta = _meta(pid, n)
    if title:
        meta["title"] = str(title).strip()[:120]
    if stories is not None:
        meta["stories"] = id_list(stories)
    f = _html(pid, n)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(html)
    _write_meta(pid, n, meta)
    if commit:
        store.git_commit(pid, f"mockup: {n}")
    return get(pid, n)


def set_markups(pid: str, name: str, markups: list[dict]) -> dict:
    """Replace the markups of a mockup (the UI sends the whole list). Ids are kept; missing ids are numbered on."""
    if not exists(pid, name):
        raise FileNotFoundError(f"no mockup {name_of(name)}")
    meta = _meta(pid, name)
    out: list[dict] = []
    for m in markups:
        nm = normalize_markup(m, max((x["id"] for x in out), default=0) + 1)
        if any(x["id"] == nm["id"] for x in out):
            nm["id"] = max(x["id"] for x in out) + 1
        out.append(nm)
    meta["markups"] = out
    _write_meta(pid, name, meta)
    store.git_commit(pid, f"mockup: {name_of(name)} markups ({sum(1 for m in out if m['status'] == 'open')} open)")
    return get(pid, name)


def resolve(pid: str, name: str, ids: Any) -> list[int]:
    """The designer addressed these markups: open → review (the user checks them). Returns the ids moved."""
    wanted = {int(i.lstrip("#")) for i in id_list(ids) if i.lstrip("#").isdigit()}
    meta = _meta(pid, name)
    moved = []
    for m in meta["markups"]:
        if m["id"] in wanted and m["status"] == "open":
            m["status"] = "review"
            moved.append(m["id"])
    if moved:
        _write_meta(pid, name, meta)
    return moved


# ---------------------------------------------------------------- what a new version changes for the viewer
class _Visible(HTMLParser):
    """What a viewer sees, roughly: element structure, visible text and CSS declarations (selectors left out, so
    renaming a class everywhere counts as no visible change)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[str] = []
        self.text: list[str] = []
        self.css: Counter[str] = Counter()
        self._in: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        if tag in ("style", "script"):
            self._in = tag
        for k, v in attrs:
            if k == "style" and v:
                self.css.update(_declarations(v))
            elif k in ("src", "href", "type", "value", "placeholder", "alt", "colspan", "rowspan") and v:
                self.text.append(f"{k}={v}")

    def handle_endtag(self, tag: str) -> None:
        if tag == self._in:
            self._in = None

    def handle_data(self, data: str) -> None:
        if self._in == "style":
            for block in re.findall(r"\{([^{}]*)\}", data):
                self.css.update(_declarations(block))
        elif self._in is None and data.strip():
            self.text.append(" ".join(data.split()))


def _declarations(block: str) -> list[str]:
    return [re.sub(r"\s+", "", d).lower() for d in block.split(";") if ":" in d]


def _visible(html: str) -> _Visible:
    v = _Visible()
    v.feed(html)
    v.close()
    return v


def change_report(old: str, new: str) -> dict:
    """How a new version differs from the old one: changed lines, and whether text, styles or structure changed."""
    if not old:
        return {"lines": len(new.splitlines()), "text": True, "styles": True, "structure": True, "visible": True}
    a, b = _visible(old), _visible(new)
    diff = difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
    lines = sum(1 for d in diff if d[:1] in "+-" and not d.startswith(("+++", "---")))
    rep = {"lines": lines, "text": a.text != b.text, "styles": a.css != b.css, "structure": a.tags != b.tags}
    rep["visible"] = rep["text"] or rep["styles"] or rep["structure"]
    return rep


def _report_text(rep: dict) -> str:
    what = [k for k in ("text", "styles", "structure") if rep[k]]
    return f"{rep['lines']} line(s) changed; visible changes: {', '.join(what) or 'none'}"


# ---------------------------------------------------------------- versions (the git history of the HTML file)
def versions(pid: str, name: str, n: int = 30) -> list[dict]:
    """Saved versions of a mockup, newest first: {ref, when, subject}."""
    path = f"{MOCKUPS_DIR}/{name_of(name)}.html"
    try:
        rows = gitview.log(store.workspace(pid), "HEAD", n, path)
    except ValueError:
        return []
    return [{"ref": r["short"], "when": r["when"], "subject": r["subject"]} for r in rows]


def version_html(pid: str, name: str, ref: str) -> str:
    """The mockup's HTML as it was in commit `ref`."""
    return gitview.file_at(store.workspace(pid), ref, f"{MOCKUPS_DIR}/{name_of(name)}.html")


def delete(pid: str, name: str) -> None:
    _html(pid, name).unlink(missing_ok=True)
    _meta_file(pid, name).unlink(missing_ok=True)
    store.git_commit(pid, f"mockup: remove {name_of(name)}")


def _pct(v: float) -> str:
    return f"{round(v * 100)}%"


def _where(m: dict) -> str:
    pct = _pct
    if not m["w"] and not m["h"]:
        return f"pin at {pct(m['x'])} from the left, {pct(m['y'])} from the top"
    return (f"box from {pct(m['x'])},{pct(m['y'])} to {pct(m['x'] + m['w'])},{pct(m['y'] + m['h'])} "
            "(left,top → right,bottom of the page)")


def markup_text(markups: list[dict], status: str = "open") -> str:
    """The markups with this status as a numbered list an agent can act on."""
    rows = []
    for m in markups:
        if m["status"] != status:
            continue
        back = (f"\n   SENT BACK {m['returned']}x: the user checked your last change and it did not do what they "
                "meant. Read the comment again and make a clearly different, visible change, or ask what they mean."
                if m["returned"] else "")
        rows.append(f"#{m['id']} {m['comment'] or '(no comment)'}\n   where: {_where(m)}" +
                    "".join(f"\n   covers: {t}" for t in m["targets"]) + back)
    return "\n".join(rows)


def revision_request(pid: str, name: str, extra: str = "") -> str:
    """The message that asks the mockup agent to work in the open markups."""
    mk = get(pid, name)
    marks = markup_text(mk["markups"])
    if not marks and not extra.strip():
        raise ValueError("there are no open markups and no message to send")
    parts = [f"Please revise the mockup \"{mk['title']}\" ({mk['path']})."]
    if marks:
        parts.append(f"I marked these places on the screen:\n{marks}")
    checking = markup_text(mk["markups"], "review")
    if checking and not marks:  # a message without new markups is usually about the last revision
        parts.append(f"Markups you addressed last time (I have not accepted them yet):\n{checking}")
    if extra.strip():
        parts.append(extra.strip())
    parts.append("Read the mockup, change what each markup asks for, save it with save_mockup and pass the numbers "
                 "you addressed in `resolved`.")
    return "\n\n".join(parts)


def build_request(pid: str, name: str) -> str:
    """Change-request text that asks the build loop to implement the UI as in the mockup."""
    mk = get(pid, name)
    stories = f" (user stories {', '.join(mk['stories'])})" if mk["stories"] else ""
    return (f"Implement the UI screen '{mk['title']}'{stories} as designed in the mockup {mk['path']}: same layout, "
            "elements, labels and states. The mockup is a static design reference; build it with the project's "
            "own stack.")


def context(pid: str) -> str:
    """Mockups for agent prompts: paths and titles only (the agent reads the file it needs)."""
    items = list_(pid)
    if not items:
        return ""
    rows = [f"- {m['path']}: {m['title']}" + (f" ({', '.join(m['stories'])})" if m["stories"] else "") for m in items]
    return ("\n\nUI MOCKUPS (the agreed screen designs; match them when you build UI — read_file the one you need):\n"
            + "\n".join(rows))


def tool_hooks(pid: str, on_save: Callable[[str], None] | None = None) -> dict:
    """The mockup agent's tools; they write only inside docs/mockups/. on_save(name) runs after every save."""
    def list_mockups():
        items = list_(pid)
        return "\n".join(f"{m['name']}: {m['title']} — {m['open']} open markup(s)" for m in items) or "(no mockups yet)"

    def read_mockup(name):
        try:
            mk = get(pid, name)
        except FileNotFoundError as e:
            return f"error: {e}"
        marks = markup_text(mk["markups"]) or "(none)"
        checking = markup_text(mk["markups"], "review") or "(none)"
        return (f"MOCKUP {mk['name']} — {mk['title']} (stories: {', '.join(mk['stories']) or 'none'})\n\n"
                f"OPEN MARKUPS:\n{marks}\n\nADDRESSED, WAITING FOR THE USER TO CHECK:\n{checking}\n\n"
                f"HTML:\n{mk['html']}")

    def save_mockup(name, html, title="", stories=None, resolved=None):
        old = get(pid, name)["html"] if exists(pid, name) else ""
        if old and old == html:
            return ("error: this HTML is identical to the saved version, so the user would see no change. Make the "
                    "change the markups ask for, then save.")
        rep = change_report(old, str(html or ""))
        try:
            mk = save(pid, name, html, title, stories, commit=False)
        except ValueError as e:
            return f"error: {e}"
        moved = resolve(pid, mk["name"], resolved) if resolved and rep["visible"] else []
        ids = ", #".join(map(str, moved))
        store.git_commit(pid, f"mockup: {mk['name']}" + (f" (addresses #{ids})" if moved else ""))
        store.emit(pid, "mockup", f"Mockup saved: {mk['title']} ({_report_text(rep)})", mockup=mk["name"])
        if on_save:
            on_save(mk["name"])
        left = [m["id"] for m in _meta(pid, mk["name"])["markups"] if m["status"] == "open"]
        out = f"saved {mk['path']} ({_report_text(rep)})"
        if resolved and not rep["visible"]:
            out += ("\nWARNING: nothing the user can see changed (same text, same styles, same element structure), so "
                    "the markups stay open. Markups describe what the user SEES on the screen: make a visible change, "
                    "or ask the user what they mean.")
        if moved:
            out += f"; #{', #'.join(map(str, moved))} now wait for the user to check them"
        return out + (f"; still open: #{', #'.join(map(str, left))}" if left else "; no open markups")

    return {"list_mockups": list_mockups, "read_mockup": read_mockup, "save_mockup": save_mockup}
