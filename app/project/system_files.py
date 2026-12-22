"""System files: their format (docs/requirements/system-files.md), checked where one is saved, and the systems the
user agreed. Pure functions, no LLM.

    docs/architecture/<system>.md    title, status; one sentence: what the system is responsible for;
                                     `## Stack` (one line), `## Talks to` (`- name: how`, `- name (external): how`),
                                     `## Layers` (top to bottom, `- a` or `- a, b` for packages that import each other)

The file is named after its system. An agent writes drafts; only the user agrees a system, and the designer runs only
for an agreed one. Every refusal says what to write instead.
"""
import re
from pathlib import Path

from . import requirement_files as files

ROOT = "docs/architecture"
STATUSES = ("draft", "agreed")
SECTIONS = ("Stack", "Talks to", "Layers")
_TALKS = re.compile(r"^- ([\w-]+(?: [\w-]+)*?)( \(external\))?: \S")  # an external system may have a name of words


def _sections(body: str) -> tuple[str, dict[str, list[str]]]:
    """The text before the first section, and the non-empty lines of each `## Section`."""
    head: list[str] = []
    found: dict[str, list[str]] = {}
    at = head
    for line in body.splitlines():
        if line.startswith("#"):
            at = found.setdefault(line.lstrip("#").strip(), [])
        elif line.strip():
            at.append(line.rstrip())
    return " ".join(" ".join(head).split()), found


def content(text: str) -> dict:
    """What a system file says: title, status, its sentence, the stack, whom it talks to and its layers."""
    fields, body = files.parse(text) or ({}, "")
    sentence, found = _sections(body)
    return {"title": fields.get("title", ""), "status": fields.get("status", ""), "sentence": sentence,
            "stack": " ".join(found.get("Stack") or []),
            "talks_to": [ln[2:].strip() for ln in found.get("Talks to") or [] if ln.startswith("- ")],
            "layers": [ln[2:].strip() for ln in found.get("Layers") or [] if ln.startswith("- ")]}


def problems(rel: str, text: str, by_agent: bool = False, known: set[str] | None = None) -> list[str]:
    """What breaks the format in the system file `rel` with this text, [] when it keeps it. by_agent: an agent saves
    it, which never agrees it. known: the systems that have a file (None: references are not checked)."""
    parsed = files.parse(text)
    if parsed is None:
        return ["the file must start with its header: a line `---`, title, status, a line `---`"]
    fields, body = parsed
    name = Path(rel).stem
    out = [f"the header field `{k}` is not part of the format: a system has only `title` and `status`"
           for k in fields if k not in ("title", "status")]
    title, status = fields.get("title", ""), fields.get("status", "")
    if not title:
        out.append("the header has no `title`")
    elif files.slug(title) != name:
        out.append(f"the title \"{title}\" and the file name `{name}` are not the same name: the file of this title "
                   f"is `{files.slug(title)}`. Change the title, or save it under that name")
    if status not in STATUSES:
        out.append(f"the header needs `status: draft` (it has `status: {status}`)" if status else
                   "the header has no `status`: write `status: draft`")
    elif by_agent and status != "draft":
        out.append("`status: agreed` is not yours to write: only the user agrees a system. Write `status: draft`; a "
                   "changed system is a draft again")
    sentence, found = _sections(body)
    if not sentence:
        out.append("the system has no sentence: write one sentence below the header, what it is responsible for")
    elif files.sentences(sentence) > 1:
        out.append(f"the system is described in {files.sentences(sentence)} sentences: one sentence")
    out += [f"the section \"{h}\" is not part of the format: a system file has `## Stack`, `## Talks to` and "
            f"`## Layers`, nothing else. Signatures and classes are the designer's, in the code"
            for h in found if h not in SECTIONS]
    if len(found.get("Stack") or []) != 1:
        out.append("`## Stack` holds one line of stack, such as `Python, FastAPI, SQLite`"
                   + (f" (it has {len(found['Stack'])})" if found.get("Stack") else ": the section is missing"))
    for line in found.get("Talks to") or []:
        m = _TALKS.match(line)
        if not m:
            out.append(f"a line of `## Talks to` is `- name: how` (or `- name (external): how`); this one is not: "
                       f"\"{line.strip()[:80]}\"")
        elif known is not None and not m.group(2) and m.group(1) not in known | {name}:
            out.append(f"`Talks to` names `{m.group(1)}`, which has no system file: save "
                       f"{ROOT}/{m.group(1)}.md first, or mark a system the project does not build: "
                       f"`- {m.group(1)} (external): how`")
    if bare := [ln for ln in found.get("Layers") or [] if not ln.startswith("- ")]:
        out.append(f"a layer is one line that starts with `- `; this line is not: \"{bare[0].strip()[:80]}\"")
    return out


def names(root: Path) -> set[str]:
    return {f.stem for f in (root / ROOT).glob("*.md")}


def refusal(root: Path, rel: str, text: str) -> str:
    """Why an agent may not save the system file `rel` with this text, "" when it may."""
    found = problems(rel, text, by_agent=True, known=names(root))
    if not found:
        return ""
    return f"not saved, {rel} breaks the format: " + "; ".join(found) + ". Correct that and save it again."


def kept(root: Path, rel: str) -> str:
    """Why an agent may not delete the system file `rel`, "" when it may: a draft. An agreed system only the user
    takes away."""
    if content((root / rel).read_text(errors="replace"))["status"] == "agreed":
        return (f"not deleted: {rel} is agreed, and only the user takes away what they agreed. Leave the file, and "
                f"say in your answer that the user can delete it and why.")
    return ""


def read(root: Path) -> list[dict]:
    """The systems of a workspace by name, each with what its file says, its text and whether it keeps the format."""
    known = names(root)
    out = []
    for f in sorted((root / ROOT).glob("*.md")):
        text = f.read_text(errors="replace")
        out.append({"name": f.stem, **content(text), "text": text.strip(),
                    "sound": not problems(f"{ROOT}/{f.name}", text, known=known)})
    return out


def agreed(root: Path) -> list[dict]:
    """The systems the designer may run for."""
    return [s for s in read(root) if s["status"] == "agreed" and s["sound"]]


def agree(root: Path, name: str) -> bool:
    """The user agrees a system. False when it was agreed already; ValueError with what to fix when its file breaks
    the format, and nothing is changed."""
    file = root / ROOT / f"{name}.md"
    if not file.is_file():
        raise ValueError(f"there is no system {name!r} in {ROOT}/")
    text = file.read_text(errors="replace")
    if found := problems(f"{ROOT}/{file.name}", text, known=names(root)):
        raise ValueError(f"not agreed, {name} breaks the format: " + "; ".join(found))
    if content(text)["status"] == "agreed":
        return False
    file.write_text(files.with_status(text, "agreed"))
    return True
