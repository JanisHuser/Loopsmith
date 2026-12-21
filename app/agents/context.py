"""The context a worker on a spec'd leaf starts with (docs/build-loop-redesign.md §6, BUILD), built by code.

A leaf is a ticket with `files` (the non-test files it creates or changes), `criteria` (the criterion ids it
delivers), `interface` (its signatures from the contract) and `done_when` (the unit tests "path::name" it writes
first). Its worker gets the leaf, its criteria in full, its files and tests in full, one line per other requirement
and the directories of its files, so it starts working instead of reading around. The bundle aims at under 8k
tokens: what does not fit is named, to be read with read_file.
"""
from pathlib import Path

from ..domain import criteria, leaves
from ..workspace import structure
from ..workspace.shell import IGNORE_DIRS
from .briefs import LATER
from .tools import numbered

LEAF_STEPS = leaves.STEP_BUDGET  # a worker's steps on a leaf; a leaf that needs more is too big (split_ticket)
BUDGET = 8000  # tokens the bundle aims at
NOT_SHOWN = "(not shown: read it with read_file)"
NEW_FILE = "(new file)"
MISPLACED = ("The ticket was specified without a look at the project's files. Do not create the files below as they "
             "are named: put the code where the note says, and name the files you used in your finish report. The "
             "done_when tests stay as they are named.")


def tokens(text: str) -> int:
    """A rough token count: about three characters per token for code."""
    return len(text) // 3


def is_leaf(t: dict | None) -> bool:
    """A spec'd leaf: a ticket that names its files (domain/leaves.py)."""
    return t is not None and leaves.is_spec(t)


def leaf_tests(t: dict) -> list[str]:
    """The test files its done_when names, in order."""
    return list(dict.fromkeys(x.partition("::")[0].strip() for x in t.get("done_when") or [] if x.strip()))


def contract(t: dict) -> str:
    """The contract as a leaf's worker gets it: its interface, and where the rest is."""
    own = str(t.get("interface") or "").strip() or "(no interface of its own)"
    return (f"{own}\n(This is your leaf's part of the contract. The full contract is in CONTRACT.md or the plan: read "
            "it only when you need another part.)")


def _criteria(p: dict, t: dict, later: set[str]) -> str:
    texts = criteria.of(p)
    titles = {r["id"]: r["title"] for r in p.get("requirements") or []}
    rows = []
    for cid in t.get("criteria") or []:
        rid = criteria.requirement(cid)
        text = texts.get(cid, "(not in the requirements)")
        rows.append(f"- {cid} ({rid}: {titles.get(rid, '?')}): {text}" + (f" {LATER}" if cid in later else ""))
    return "\n".join(rows) or "-"


def _leaf(p: dict, t: dict, later: set[str]) -> str:
    tests = "\n".join(f"- {x}" for x in t.get("done_when") or []) or "-"
    return (f"=== YOUR LEAF: {t['id']} ===\n{t['id']}: {t.get('title', '')}\n{t.get('description', '')}\n\n"
            f"CRITERIA IT DELIVERS:\n{_criteria(p, t, later)}\n\n"
            f"INTERFACE:\n{str(t.get('interface') or '').strip() or '-'}\n\n"
            f"DONE WHEN these unit tests pass (write them first):\n{tests}")


def _others(p: dict, t: dict) -> str:
    own = {criteria.requirement(c) for c in t.get("criteria") or []}
    rows = [f"- {r['id']}: {r['title']}" for r in p.get("requirements") or [] if r["id"] not in own]
    return "OTHER REQUIREMENTS (do not break them):\n" + ("\n".join(rows) or "-")


def _directories(ws: Path, files: list[str]) -> str:
    out = []
    for d in dict.fromkeys(str(Path(f).parent) for f in files):
        full = ws / d
        if not full.is_dir():
            out.append(f"{d}/: (new directory)")
            continue
        names = sorted(x.name + ("/" if x.is_dir() else "") for x in full.iterdir()
                       if x.name not in IGNORE_DIRS and not x.name.startswith("."))
        out.append(f"{'.' if d == '.' else d}/: {', '.join(names) or '(empty)'}")
    return "DIRECTORIES OF ITS FILES:\n" + "\n".join(out)


def _file(ws: Path, rel: str) -> tuple[str, bool]:
    """The file as the bundle shows it, and whether it exists."""
    full = ws / rel
    if not full.is_file():
        return f"--- {rel} {NEW_FILE}", False
    return f"--- {rel} ---\n{numbered(full.read_text(errors='replace')) or '(empty file)'}", True


def bundle(p: dict, t: dict, ws: Path, later: set[str], budget: int = BUDGET) -> tuple[str, set[str]]:
    """The leaf `t`'s context and the files it put in full. later: criteria a later feature delivers. The leaf and its
    criteria always fit; then its files and tests in order, as long as the budget (tokens) holds."""
    files = [str(x).strip() for x in t.get("files") or [] if str(x).strip()]
    tests = [x for x in leaf_tests(t) if x not in files]
    head = _leaf(p, t, later)
    tail = f"{_others(p, t)}\n\n{_directories(ws, files + tests)}"
    left = budget - tokens(head) - tokens(tail)
    shown: set[str] = set()
    parts = []
    for title, group in (("ITS FILES", files), ("ITS TESTS (done_when)", tests)):
        if not group:
            continue
        rows = []
        for rel in group:
            text, exists = _file(ws, rel)
            if exists and tokens(text) > left:
                text = f"--- {rel} {NOT_SHOWN}"
            elif exists:
                shown.add(rel)
            left -= tokens(text)
            rows.append(text)
        parts.append(f"=== {title} ===\n" + "\n\n".join(rows))
    if note := _misplaced(ws, files):
        parts.append(note)
    return "\n\n".join([head, *parts, tail]), shown


def _misplaced(ws: Path, files: list[str]) -> str:
    """What the worker is told when the leaf names new files where they do not belong (structure.misplaced): tickets
    specified before that rule keep their files, and the worker puts the code where the project's code is."""
    have = structure.list_files(ws)
    why = [w for f in files if f not in have and (w := structure.misplaced(have, f))]
    if not why:
        return ""
    return (f"=== WHERE THIS CODE GOES ===\n{MISPLACED}\n" + "\n".join(f"- {w}" for w in why))
