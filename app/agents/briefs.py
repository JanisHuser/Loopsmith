"""Prompt text about the project that several agents share: requirements, stories, the user's notes, commands."""
from pathlib import Path

from ..core import store
from ..domain import criteria
from ..project import clarify, stories
from .tools import ToolBox


LATER = "(delivered by a later feature: not judged now, and not built for now)"


def req_brief(r: dict) -> str:
    """The requirement with its criteria by id (domain/criteria.py); those of a later feature marked as such
    (`later_criteria`, set for a verification round)."""
    later = set(r.get("later_criteria") or [])
    crit = "\n".join(f"    - {cid}: {c}" + (f" {LATER}" if cid in later else "")
                     for cid, c in zip(criteria.ids(r), r.get("acceptance_criteria", []), strict=True))
    extra = "\n".join(x for x in (stories.requirement_lines(r), clarify.story_lines(r)) if x)
    tag = r.get("priority", "must") + (", non-functional" if r.get("kind") == "non_functional" else "")
    return (f"{r['id']} [{tag}] {r['title']}\n  {r.get('description', '')}\n"
            f"{extra + chr(10) if extra else ''}  Acceptance criteria:\n{crit}")


def all_stories(p: dict) -> str:
    return "\n\n".join(stories.brief(s) for s in p.get("stories") or [])


def all_reqs(p: dict) -> str:
    return "\n\n".join(req_brief(r) for r in p["requirements"])


def user_notes(p: dict) -> str:
    """The user's standing guidance for every agent."""
    if not p.get("notes"):
        return ""
    return "\n\nGuidance from the user (always follow):\n" + "\n".join(f"- {n}" for n in p["notes"])


def commands(plan: dict) -> str:
    t, r = plan.get("test") or {}, plan.get("run") or {}
    return (f"Unit test command (run_tests): {t.get('command') or '(none yet)'}\n"
            f"Run (run_app): start `{r.get('start') or '-'}` · ready `{r.get('ready') or '-'}` · "
            f"smoke `{r.get('smoke') or '-'}`")


IMPORTED = ("clone", "fork")  # repo modes whose code exists before Loopsmith starts


def existing_code(p: dict) -> bool:
    """The project was imported from a repository: its code is the base, not a draft to replace."""
    return (p.get("repo") or {}).get("mode") in IMPORTED


EXISTING_CODE = """THIS IS AN EXISTING CODEBASE (imported from a repository). Its code is the base everything builds on:
- THE ARCHITECTURE IS FIXED. It is described in docs/notes/codebase-analysis.md: keep its layers, modules, layout,
  frameworks, stack and conventions. Do not restructure, re-architect or migrate it; add no new framework, language
  or top-level directory.
- Keep every existing file, module, name and the existing layout. Plan and build ADDITIONS and focused changes:
  extend the existing modules, and put new code where the analysis says new code goes, in the existing style.
- Never recreate, rewrite from scratch, stub out, rename, move or delete existing modules or their tests. Never
  replace working code with a "skeleton" or "not implemented yet" placeholder.
- The existing test suite must keep passing; use the existing test and run commands."""


def existing_note(p: dict) -> str:
    return f"\n\n{EXISTING_CODE}" if existing_code(p) else ""


def file_tree(pid: str, depth: int = 2) -> str:
    return ToolBox(store.workspace(pid), "reviewer", ["list_files"]).t_list_files(".", depth)


def docs(ws: Path, folder: str) -> str:
    """The markdown files directly in a folder of the workspace, each under its path: the requirement files of a
    story, the system files. They are short by their format, so they are given whole."""
    found = sorted((ws / folder).glob("*.md"))
    return "\n\n".join(f"--- {folder}/{f.name}\n{f.read_text(errors='replace').strip()}" for f in found) or "(none)"
