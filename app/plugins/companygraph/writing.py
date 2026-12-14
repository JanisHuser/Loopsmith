"""From Loopsmith to CompanyGraph: the project's requirements as entities of its requirements pack, each with the
level it has reached and the test that shows it. A person merges them into the company's own model: a page that came
from an instance keeps its id."""
import os
import re
import time
import uuid
from pathlib import Path

from app.core.plugins import Run
from app.workspace import treeguard

from .graph import Page, parse

SOURCE = "Loopsmith"
MODALITY = {"must": "must", "should": "should", "could": "may"}
LEVELS = {  # level -> (rank, evidence it must show, what it means)
    "Open": (10, "none", "Loopsmith has not found the requirement met yet. A reader relies on nothing. It moves on "
                         "once its acceptance check or the review passes."),
    "Passed": (20, "none", "The requirement passed in Loopsmith, by review or by a check nobody else can open yet. A "
                           "reader may rely on it having passed, and cannot run it again from here."),
    "Verified": (30, "verifies", "A locked acceptance test, written apart from the code, passed at the commit the "
                                 "evidence links to. A reader may run it again. It moves back when the test fails."),
}
_UUID7 = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def uuid7() -> str:
    """A UUID version 7 (RFC 9562), the format an instance declares by default."""
    n = (int(time.time() * 1000) << 80) | int.from_bytes(os.urandom(10), "big")
    return str(uuid.UUID(int=n & ~(0xF << 76) & ~(0x3 << 62) | (0x7 << 76) | (0x2 << 62)))


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unnamed"


def _line(text: str) -> str:
    return " ".join(str(text).split())


def _cell(text: str) -> str:
    return _line(text).replace("|", "\\|")


def _table(head: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    cells = [head, ("---",) * len(head), *(tuple(map(_cell, r)) for r in rows)]
    return "\n".join(f"| {' | '.join(r)} |" for r in cells)


def _page(fields: dict[str, str], name: str, tagline: str, sections: list[tuple[str, str]]) -> str:
    front = "\n".join(f"{k}: {v}" for k, v in fields.items())
    body = "".join(f"\n## {title}\n\n{text}\n" for title, text in sections)
    return f"---\n{front}\n---\n\n# {name}\n\n> {_line(tagline)}\n{body}"


def permalink(run: Run, path: str) -> str:
    """Where anyone can open a file at the run's commit, '' when nobody can (not pushed, not on GitHub)."""
    url = (run.project.get("repo") or {}).get("url") or ""
    m = re.match(r"^https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url)
    if not (m and run.published and run.commit and treeguard.read(run.workspace, run.commit, path) is not None):
        return ""
    return f"https://github.com/{m.group(1)}/blob/{run.commit}/{path}"


def _test_file(run: Run, command: str) -> str:
    """The test a check command runs."""
    words = [w.strip("'\"").split("::")[0].removeprefix("./") for w in command.split()]
    return next((w for w in words if "." in w and not w.startswith(("/", "-")) and (run.workspace / w).is_file()), "")


def realization(run: Run, r: dict) -> tuple[str, str, list[tuple[str, str, str]]]:
    """(level, what is realized, its evidence)."""
    result = r.get("result") or {}
    command = (r.get("check") or {}).get("command") or ""
    if not result.get("passed"):
        return "Open", f"Not met yet: the last verification says {result.get('outcome') or 'nothing'}.", []
    if not command or not (result.get("check") or {}).get("passed"):
        return "Passed", "A reviewer apart from the builder found every acceptance criterion met.", []
    test = _test_file(run, command)
    if url := permalink(run, test) if test else "":
        return "Verified", f"Every acceptance criterion is met; `{_line(command)}` passes.", [(test, "verifies", url)]
    return "Passed", f"`{_line(command)}` passes; the test is not published where others can open it.", []


class Model:
    """Collects the pages. An entity written before keeps the id it has."""
    def __init__(self, folder: Path):
        self.folder, self.files = folder, dict[str, str]()

    def add(self, type_: str, name: str, tagline: str, sections: list[tuple[str, str]], key: str = "",
            **fields: str) -> None:
        path = f"model/{type_}/{slug(name)}.md"
        base = {"id": key if _UUID7.match(key) else self._known(type_, path)}
        if type_ != "sources":
            base["source"] = SOURCE
        own = {k.replace("_", "-"): v for k, v in fields.items()}
        self.files[path] = _page({**base, **own}, name, tagline, sections)

    def _known(self, type_: str, path: str) -> str:
        f = self.folder / path
        old: Page | None = parse(f.read_text(errors="replace"), f"{type_}/{f.name}") if f.is_file() else None
        return old.text("id") if old and _UUID7.match(old.text("id")) else uuid7()


def _why(p: dict, r: dict) -> str:
    """The need behind it: what its user stories are for."""
    wants = [(s.get("story") or {}).get("so_that") for s in p.get("stories") or [] if r["id"] in s["requirements"]]
    return _line("; ".join(dict.fromkeys(w for w in wants if w)) or r.get("description") or r["title"])


def files(run: Run, folder: str) -> dict[str, str]:
    p = run.project
    product = _line(run.options["product"] or p["name"])
    m = Model(run.workspace / folder)
    m.add("sources", SOURCE, "The project these pages were written from.", [])
    m.add("domains", "Software", "The software the company builds.", [])
    m.add("product-kinds", "Software", "Programs people or other programs use.",
          [("What it means", "A program built and verified in Loopsmith. Services and documents are no products of "
                             "this kind.")], rank="10")
    m.add("products", product, p.get("description") or product, [], domain="Software", kind="Software")
    for level, (rank, needs, meaning) in LEVELS.items():
        m.add("requirement-realizations", level, meaning.split(". ")[0] + ".", [("What it means", meaning)],
              rank=str(rank), evidence=needs)
    taken: set[str] = set()
    for r in p["requirements"]:
        name = _line(r["title"])
        if slug(name) in taken:  # two pages of one type never share a name
            name = f"{name} ({r['id']})"
        taken.add(slug(name))
        level, realized, evidence = realization(run, r)
        sections = [("Why", _why(p, r)),
                    ("Fit criterion", "\n".join(f"- {_line(c)}" for c in r["acceptance_criteria"])),
                    ("Applies to", _table(("Type", "Entity"), [("product", product)])), ("Realization", realized)]
        if evidence:
            sections.append(("Evidence", _table(("What", "Shows", "URL"), [tuple(e) for e in evidence])))
        m.add("requirements", name, (r.get("description") or name).strip().split("\n\n")[0], sections,
              key=(r.get("source") or {}).get("key", ""), source_id=r["id"],
              kind="quality" if r.get("kind") == "non_functional" else "functional",
              modality=MODALITY.get(r.get("priority", ""), "must"), realization=level)
    return m.files
