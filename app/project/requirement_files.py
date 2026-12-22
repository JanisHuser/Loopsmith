"""Requirement and story files: their format (docs/requirements/README.md), checked where
one is saved. Pure functions, no LLM.

    docs/requirements/<story>/story.md     title; one sentence: who wants what, and why
    docs/requirements/<story>/<name>.md    title, status; one sentence; `## Examples`, one to five `- given → result`

The path is the identity: the folder is the title of its story, the file name the title of its requirement. Every
refusal says what to write instead.
"""
import re
from pathlib import Path

ROOT = "docs/requirements"
STORY = "story.md"
STATUSES = ("draft", "agreed", "done")
MAX_EXAMPLES = 5
ARROW = "→"
CODE = (".py", ".js", ".mjs", ".jsx", ".ts", ".tsx")  # files that may hold contract lines
_HEADER = re.compile(r"\A---\n(.*?)\n---\n?(.*)\Z", re.S)
_SENTENCE_END = re.compile(r"[.!?][\"'`)]?\s+(?=[A-Z\"'`(])")


def slug(title: str) -> str:
    """The name a title has as a file or folder: lower case, words joined by hyphens."""
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def is_story(rel: str) -> bool:
    return Path(rel).name == STORY


def parse(text: str) -> tuple[dict[str, str], str] | None:
    """The header's fields and the body, None when the file does not start with a `---` header."""
    m = _HEADER.match(text.replace("\r\n", "\n"))
    if not m:
        return None
    fields = {}
    for line in m.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip():
            fields[key.strip()] = value.strip().strip("\"'")
    return fields, m.group(2).strip()


def sentences(text: str) -> int:
    return len([s for s in _SENTENCE_END.split(" ".join(text.split())) if s.strip()])


def _header(rel: str, fields: dict[str, str], allowed: tuple[str, ...]) -> list[str]:
    out = [f"the header field `{k}` is not part of the format: a {'story' if is_story(rel) else 'requirement'} has "
           f"only {' and '.join(f'`{a}`' for a in allowed)}" for k in fields if k not in allowed]
    title = fields.get("title", "")
    name = Path(rel).parent.name if is_story(rel) else Path(rel).stem
    if not title:
        out.append("the header has no `title`")
    elif slug(title) != name:
        what = "folder" if is_story(rel) else "file"
        out.append(f"the title \"{title}\" and the {what} name `{name}` are not the same name: the {what} of this "
                   f"title is `{slug(title)}`. Change the title, or save it under that name")
    return out


def _statement(text: str, what: str) -> list[str]:
    if not text.strip():
        return [f"the {what} has no sentence: write one sentence below the header"]
    if text.lstrip().startswith("- "):
        return [f"the {what} starts with a list: write its one sentence first"]
    if sentences(text) > 1:
        return [f"the {what} is {sentences(text)} sentences: one sentence. "
                + ("A second behaviour is a second requirement, in its own file" if what == "requirement" else
                   "Say who wants what, and why; what is checked goes into the requirements")]
    return []


def _examples(lines: list[str]) -> list[str]:
    rows = [ln for ln in lines if ln.strip()]
    out = []
    if not rows:
        return ["there is no example: at least one example, a line `- given → result` under `## Examples`"]
    if spans := [ln for ln in rows if not ln.startswith("- ")]:
        out.append(f"an example is one line that starts with `- `; this line is not: \"{spans[0].strip()[:80]}\"")
    examples = [ln for ln in rows if ln.startswith("- ")]
    if len(examples) > MAX_EXAMPLES:
        out.append(f"{len(examples)} examples: at most {MAX_EXAMPLES}. Split the requirement: a second file for the "
                   f"behaviour the other examples state")
    if bare := [ln for ln in examples if ARROW not in ln]:
        out.append(f"an example states `given {ARROW} result`, with the arrow {ARROW}; this one has none: "
                   f"\"{bare[0][:80]}\"")
    return out


def _requirement(rel: str, fields: dict[str, str], body: str, by_agent: bool) -> list[str]:
    out = _header(rel, fields, ("title", "status"))
    status = fields.get("status", "")
    if status not in STATUSES:
        out.append(f"the header needs `status: draft` (it has `status: {status}`)" if status else
                   "the header has no `status`: write `status: draft`")
    elif by_agent and status != "draft":
        out.append(f"`status: {status}` is not yours to write: only the user agrees a requirement. Write "
                   f"`status: draft`; a changed requirement is a draft again")
    lines = body.splitlines()
    heads = [i for i, ln in enumerate(lines) if ln.startswith("#")]
    extra = [lines[i].strip() for i in heads if lines[i].strip() != "## Examples"]
    out += [f"the section \"{h}\" is not part of the format: a requirement is one sentence and `## Examples`, "
            f"nothing else" for h in extra]
    at = next((i for i in heads if lines[i].strip() == "## Examples"), None)
    out += _statement("\n".join(lines[:at if at is not None else (heads[0] if heads else len(lines))]), "requirement")
    if at is None:
        out.append("there is no `## Examples` section: at least one example, a line `- given → result`")
    else:
        end = next((i for i in heads if i > at), len(lines))
        out += _examples(lines[at + 1:end])
    return out


def _story(rel: str, fields: dict[str, str], body: str) -> list[str]:
    lines = body.splitlines()
    cut = next((i for i, ln in enumerate(lines) if ln.startswith(("#", "- "))), len(lines))
    out = _header(rel, fields, ("title",))
    if cut < len(lines):
        out.append("a story has no sections and no examples: what is checked goes into its requirements")
    return out + _statement("\n".join(lines[:cut]), "story")


def problems(rel: str, text: str, by_agent: bool = False) -> list[str]:
    """What breaks the format in the file `rel` (below ROOT) with this text, [] when it keeps it. by_agent: an
    agent saves it, which never sets a status other than draft."""
    parsed = parse(text)
    if parsed is None:
        fields = "title" if is_story(rel) else "title, status"
        return [f"the file must start with its header: a line `---`, {fields}, a line `---`"]
    return _story(rel, *parsed) if is_story(rel) else _requirement(rel, *parsed, by_agent)


def refusal(root: Path, rel: str, text: str) -> str:
    """Why an agent may not save `rel` with this text, "" when it may: the format, and a requirement only into a
    story that has its story.md."""
    found = problems(rel, text, by_agent=True)
    folder = Path(rel).parent
    if not is_story(rel) and not (root / folder / STORY).is_file():
        found.insert(0, f"the story `{folder.name}` has no {STORY} yet: save {folder}/{STORY} first (its title and one "
                        f"sentence: who wants what, and why)")
    found += twice(root, rel, text)
    if not found:
        return ""
    return f"not saved, {rel} breaks the format: " + "; ".join(found) + ". Correct that and save it again."


def _same(example: str) -> str:
    return " ".join(example.lower().split())


def twice(root: Path, rel: str, text: str) -> list[str]:
    """The examples of the requirement `rel` (with this text) that stand in another requirement of the workspace
    too, each with that file: no example stands in two requirements. (A chat asked to rename a requirement wrote the
    new file and left the old one: the same four examples in two files, which would have been built twice.)"""
    if is_story(rel):
        return []
    mine = {_same(e): e for e in content(text)["examples"]}
    out = []
    for file in sorted((root / ROOT).glob("*/*.md")):
        other = f"{ROOT}/{file.parent.name}/{file.name}"
        if other == rel or file.name == STORY:
            continue
        shared = [mine[k] for k in map(_same, content(file.read_text(errors="replace"))["examples"]) if k in mine]
        if shared:
            out.append(f"the example `{shared[0]}` stands in {other} too, and no example stands in two requirements: "
                       f"write another example here, or, if {other} is this requirement under its old name, take "
                       f"that file away first with delete_file")
    return out


def kept(root: Path, rel: str) -> str:
    """Why an agent may not delete the requirement or story file `rel`, "" when it may: a draft, or a story that has
    no requirement left. What the user agreed, and what is built, only the user takes away."""
    file = root / rel
    if is_story(rel):
        left = sorted(f.name for f in file.parent.glob("*.md") if f.name != STORY)
        if left:
            return (f"not deleted: the story `{file.parent.name}` still has requirements ({', '.join(left)}). Delete "
                    f"those first, or move them: save each under its new story, then delete it here.")
        return ""
    status = content(file.read_text(errors="replace"))["status"]
    if status in ("agreed", "done"):
        return (f"not deleted: {rel} is {status}, and only the user takes away what they agreed. Leave the file, and "
                f"say in your answer that the user can delete it and why.")
    return ""


def content(text: str) -> dict:
    """What a requirement or story file says: its title, status ("" for a story), sentence and examples (each
    without its `- `)."""
    fields, body = parse(text) or ({}, "")
    lines = body.splitlines()
    at = next((i for i, ln in enumerate(lines) if ln.startswith("#")), len(lines))
    return {"title": fields.get("title", ""), "status": fields.get("status", ""),
            "sentence": " ".join(" ".join(lines[:at]).split()),
            "examples": [ln[2:].strip() for ln in lines[at + 1:] if ln.startswith("- ")]}


def read(root: Path) -> list[dict]:
    """The stories of a workspace with their requirements, by folder and file name, each with what its file says and
    whether the file keeps the format (`sound`)."""
    out = []
    for folder in sorted(p for p in (root / ROOT).glob("*") if p.is_dir()):
        story = folder / STORY
        text = story.read_text(errors="replace") if story.is_file() else ""
        reqs = []
        for file in sorted(f for f in folder.glob("*.md") if f.name != STORY):
            rel = f"{ROOT}/{folder.name}/{file.name}"
            said = file.read_text(errors="replace")
            reqs.append({"name": f"{folder.name}/{file.stem}", **content(said), "sound": not problems(rel, said)})
        out.append({"name": folder.name, "title": content(text)["title"], "sentence": content(text)["sentence"],
                    "has_story": story.is_file(), "requirements": reqs})
    return out


def with_status(text: str, status: str) -> str:
    """The file's text with this status in its header."""
    head, sep, rest = text.replace("\r\n", "\n").partition("\n---")
    if re.search(r"^status:.*$", head, re.M):
        head = re.sub(r"^status:.*$", f"status: {status}", head, count=1, flags=re.M)
    else:
        head += f"\nstatus: {status}"
    return head + sep + rest


def agree(root: Path, name: str) -> list[str]:
    """The user agrees a requirement (`<story>/<name>`) or every draft of a story (`<story>`): the files get
    `status: agreed`. Returns the requirements agreed now. A file that breaks the format is not agreed: ValueError
    with what to fix, and nothing is changed."""
    story, _, one = name.strip("/").partition("/")
    folder = root / ROOT / story
    if not story or not folder.is_dir() or (one and not (folder / f"{one}.md").is_file()):
        raise ValueError(f"there is no requirement or story {name!r} in {ROOT}/")
    if not (folder / STORY).is_file():
        raise ValueError(f"the story `{story}` has no {STORY}: it says who the story is for, and is written first")
    files = [folder / f"{one}.md"] if one else sorted(f for f in folder.glob("*.md") if f.name != STORY)
    drafts = [f for f in files if content(f.read_text(errors="replace"))["status"] == "draft"]
    broken = [f"{story}/{f.stem}: {why}" for f in drafts
              for why in problems(f"{ROOT}/{story}/{f.name}", f.read_text(errors="replace"))]
    if broken:
        raise ValueError("not agreed, the format is broken: " + "; ".join(broken))
    for f in drafts:
        f.write_text(with_status(f.read_text(errors="replace"), "agreed"))
    return [f"{story}/{f.stem}" for f in drafts]


def rename(root: Path, name: str, title: str) -> str:
    """The user gives a requirement (`<story>/<name>`) or a story (`<story>`) another title: its file or folder moves to
    the name of the title, and every contract line (`@serves`) that names it follows. Its status stays: what it says is
    the same. Returns the new name; ValueError when it cannot be, and nothing is changed."""
    story, _, one = name.strip("/").partition("/")
    old = root / ROOT / story / (f"{one}.md" if one else "")
    if not story or not old.exists():
        raise ValueError(f"there is no requirement or story {name!r} in {ROOT}/")
    fresh = slug(title)
    if not fresh:
        raise ValueError("a title needs at least one letter or digit")
    new = old.with_name(f"{fresh}.md") if one else old.with_name(fresh)
    if new != old and new.exists():
        raise ValueError(f"not renamed: {new.relative_to(root)} is there already")
    text = (old if one else old / STORY).read_text(errors="replace")
    (old if one else old / STORY).write_text(re.sub(r"^title:.*$", lambda _: f"title: {title.strip()}", text, count=1,
                                                    flags=re.M))
    old.rename(new)
    to = f"{story}/{fresh}" if one else fresh
    _follow(root, name.strip("/"), to, whole=bool(one))
    return to


def _follow(root: Path, old: str, new: str, whole: bool) -> None:
    """Every `@serves` line that names the requirement `old` (whole), or one in the story `old`, names the new one."""
    named = re.compile(rf"(?<![\w/-]){re.escape(old)}" + (r"(?![\w-])" if whole else r"(?=/)"))
    for f in root.rglob("*"):
        rel = f.relative_to(root).parts
        if not f.is_file() or rel[0].startswith(".") or "node_modules" in rel or f.suffix not in CODE:
            continue
        lines = f.read_text(errors="replace").splitlines(keepends=True)
        told = [named.sub(new, ln) if "@serves" in ln else ln for ln in lines]
        if told != lines:
            f.write_text("".join(told))


def status(story: dict) -> str:
    """A story's status, derived: draft while a requirement is a draft or there is none, done when all are done."""
    states = [r["status"] for r in story["requirements"]]
    if not states or any(s not in ("agreed", "done") for s in states):
        return "draft"
    return "done" if all(s == "done" for s in states) else "agreed"


def tree_problems(root: Path) -> list[str]:
    """Everything that breaks the format in a workspace's requirement files, each with its path."""
    out = []
    for folder in sorted(p for p in (root / ROOT).glob("*") if p.is_dir()):
        rel = f"{ROOT}/{folder.name}"
        if not (folder / STORY).is_file():
            out.append(f"{rel}: the folder has no {STORY}")
        for file in sorted(folder.glob("*.md")):
            text = file.read_text(errors="replace")
            out += [f"{rel}/{file.name}: {why}" for why in problems(f"{rel}/{file.name}", text)]
            out += [f"{rel}/{file.name}: {why.split(': write another')[0]}"
                    for why in twice(root, f"{rel}/{file.name}", text)]
    return out


def listing(root: Path) -> str:
    """The stories and requirements that exist, one line each, for an agent's task."""
    rows = []
    for s in read(root):
        rows.append(f"{ROOT}/{s['name']}/  {s['title'] or '(no story.md yet)'}  [{status(s)}]")
        rows += [f"  {r['name']}.md  {r['title']}  [{r['status']}]" for r in s["requirements"]]
    return "\n".join(rows) or "(none yet)"
