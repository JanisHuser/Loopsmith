"""Reads a CompanyGraph instance (https://github.com/companygraph/meta-model): one Markdown file per entity under
model/, YAML frontmatter, an H1 that names it, a tagline and sections. Pure functions over files, no LLM.

Only what this plugin needs is read; checking an instance is its own tooling's job (`companygraph check`).
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

_FRONT = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.S)
_CELL = re.compile(r"(?<!\\)\|")
MAX_FILE = 200_000  # bytes; an entity is a page, not a data file


@dataclass
class Page:
    type: str  # the folder it is in: "requirements", "use-cases", ...
    path: str  # relative to model/
    name: str  # its H1
    tagline: str = ""
    fields: dict[str, str | list[str]] = field(default_factory=dict)
    sections: dict[str, str] = field(default_factory=dict)

    @property
    def key(self) -> str:
        """The id it keeps through every rename, else its path."""
        return self.text("id") or self.path

    def text(self, name: str) -> str:
        v = self.fields.get(name, "")
        return v if isinstance(v, str) else ""

    def many(self, name: str) -> list[str]:
        v = self.fields.get(name, [])
        return v if isinstance(v, list) else [v] if v else []

    def prose(self, section: str) -> str:
        return "\n\n".join(paragraphs(self.sections.get(section, "")))

    def items(self, section: str) -> list[str]:
        return paragraphs(self.sections.get(section, ""))

    def rows(self, section: str) -> list[dict[str, str]]:
        return table(self.sections.get(section, ""))


def _scalar(v: str) -> str:
    v = v.strip()
    return v[1:-1] if len(v) > 1 and v[0] == v[-1] and v[0] in "\"'" else v


def frontmatter(text: str) -> dict[str, str | list[str]]:
    """The subset an instance may use: `key: value` and block lists."""
    out: dict[str, str | list[str]] = {}
    key = ""
    for line in text.splitlines():
        if m := re.match(r"^\s+- (.*)$|^- (.*)$", line):
            have = out.get(key)
            if key and not have:
                out[key] = have = []
            if isinstance(have, list):
                have.append(_scalar(m.group(1) or m.group(2) or ""))
        elif m := re.match(r"^([A-Za-z][\w-]*):(.*)$", line):
            key = m.group(1)
            out[key] = _scalar(m.group(2))
    return out


def paragraphs(text: str) -> list[str]:
    """Each paragraph and each list item on one line: a line break inside them is layout, not content."""
    out: list[str] = []
    fresh = True
    for line in text.splitlines():
        bullet = re.match(r"^(?:[-*]|\d+\.)\s+(.*)$", line)
        if not line.strip():
            fresh = True
        elif bullet or fresh:
            out.append((bullet.group(1) if bullet else line).strip())
            fresh = False
        else:
            out[-1] += " " + line.strip()
    return out


def table(text: str) -> list[dict[str, str]]:
    rows = [[c.strip().replace("\\|", "|") for c in _CELL.split(line.strip())[1:-1]]
            for line in text.splitlines() if line.strip().startswith("|")]
    if len(rows) < 3:
        return []
    return [dict(zip(rows[0], r, strict=False)) for r in rows[2:]]


def _sections(body: str) -> tuple[str, str, dict[str, str]]:
    """(H1, tagline, sections by heading). Headings inside fenced code are text."""
    name, quote, cur, fenced, quote_done = "", [], "", False, False
    sections: dict[str, list[str]] = {}
    for line in body.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        if not fenced and not name and line.startswith("# "):
            name = line[2:].strip()
        elif not fenced and line.startswith("## "):
            cur = line[3:].strip()
            sections.setdefault(cur, [])
        elif cur:
            sections[cur].append(line)
        elif line.startswith(">") and line[1:].strip() and not quote_done:
            quote.append(line[1:].strip())
        elif quote:
            quote_done = True
    return name, " ".join(quote), {k: "\n".join(v).strip() for k, v in sections.items()}


def parse(text: str, path: str) -> Page | None:
    """None for a file that is no entity: a README, or a page without frontmatter or H1."""
    m = _FRONT.match(text.replace("\r\n", "\n"))
    if not m:
        return None
    name, tagline, sections = _sections(m.group(2))
    return Page(path.split("/")[0], path, name, tagline, frontmatter(m.group(1)), sections) if name else None


def read(root: Path) -> list[Page]:
    """Every entity of the instance at `root` (the folder that holds model/). Links that lead outside are skipped."""
    model = (root / "model").resolve()
    out = []
    for f in sorted(model.rglob("*.md")):
        full = f.resolve()
        if f.name == "README.md" or model not in full.parents or full.stat().st_size > MAX_FILE:
            continue
        page = parse(full.read_text(errors="replace"), f.relative_to(model).as_posix())
        if page:
            out.append(page)
    return out
