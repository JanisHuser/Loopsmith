"""The analysis step: before any other work on a project with existing code (cloned or forked, or copied into a local
project that is only attacked), the codebase analyst (app/agents/analyst.py) reads the whole repository once. Its
analysis and the repository inventory (app/workspace/survey.py) are saved as the project note
docs/notes/codebase-analysis.md, which every later agent reads (app/project/notes.py), and the planner keeps the
architecture it describes.

It starts in the background when such a project is created, and runs (again) at the start of drafting and of the
loop if it has not finished yet. A failed run does not block the work: the note then holds the inventory only, and
the next start tries again.
"""
import time

from ..agents.analyst import Analyst
from ..agents.briefs import existing_code
from ..core import store
from ..project import exploits, notes
from ..workspace import survey
from . import runner

NOTE = notes.ANALYSIS
PATH = f"{notes.NOTES_DIR}/{NOTE}"

HEADER = """# Codebase analysis

Written by the codebase analyst before any work on this repository. The architecture described here is FIXED:
plans and changes extend the existing modules and follow these conventions; they never restructure the code,
move or rename modules, or bring in another framework or layout.
"""


def needed(p: dict) -> bool:
    """Imported code, or the code of a local project that is only attacked (it was copied in, app/loop/audit.py)."""
    return (existing_code(p) or exploits.only(p)) and (p.get("analysis") or {}).get("status") != "done"


def note(text: str, inventory: str) -> str:
    body = text.strip() or "_The analyst did not finish; only the inventory is known so far._"
    return f"{HEADER}\n{body}\n\n## Inventory\n\n{inventory}\n"


def ensure(pid: str, stop_ev, force: bool = False) -> dict:
    """Analyse the repository when it has not been analysed yet (or when forced). Returns the analysis record."""
    p = store.load(pid)
    if not force and not needed(p):
        return p.get("analysis") or {}
    ws = store.workspace(pid)
    found = survey.survey(ws)
    inventory = survey.inventory(found, limit=25)
    if not survey.has_code(found):
        rec = {"status": "done", "at": round(time.time(), 1), "note": "", "summary": "the repository has no code yet"}
        store.update(pid, analysis=rec)
        store.emit(pid, "analysis", "Codebase analysis: the repository has no code yet", role="analyst")
        return rec
    runner.phase(pid, "analysis", "Analyst: reading the existing codebase")
    runner.step(pid, "analysis", "Analyst: reading the existing codebase")
    res, text = Analyst(pid, inventory, should_stop=stop_ev.is_set, meter=runner.meter(p)).analyse()
    runner.check(stop_ev)
    notes.write(pid, NOTE, note(text, inventory), commit=False)
    rec = {"status": "done" if text else "failed", "at": round(time.time(), 1), "note": PATH,
           "summary": str(res.get("result") or "")[:500]}
    store.update(pid, analysis=rec)
    store.git_commit(pid, f"analysis: {PATH}")
    store.emit(pid, "analysis", f"Codebase analysis {'saved' if text else 'incomplete (inventory only)'}: {PATH}",
               role="analyst")
    return rec


def job(pid: str, stop_ev) -> None:
    """The analysis as a background job of its own (after creating a project, or on request). The project's status
    is put back afterwards."""
    p = store.load(pid)
    ensure(pid, stop_ev, force=True)
    rec = store.load(pid).get("analysis") or {}
    detail = (f"Codebase analysed ({rec.get('note') or 'no code yet'})." if rec.get("status") == "done"
              else "Codebase analysis incomplete; it is tried again before the next draft or build.")
    store.update(pid, status=p["status"], phase_detail=detail, orch=None)
