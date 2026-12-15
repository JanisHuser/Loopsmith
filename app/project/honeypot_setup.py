"""The honeypot's setup in the project's repository (no LLM): .loopsmith/honeypot/, so it travels with the code and its
history shows how the honeypot changed.

  honeypot.json   {"name": ...}: what runs there
  setup.sh        installs it while the sandbox has a network
  start.sh        runs it in the foreground once the network is cut
  ready.sh        exits 0 once it answers
  contract.md     what it promises; findings are measured against it

project.json's attack_plan target (app/project/attack_plan.py) is what an attack uses; these files are written from it
whenever it changes (app/loop/actions.py: set_attack_plan), and removed when the project's own app is attacked.

The folder is never shown to the exploiter: the arena's copy of the code (app/workspace/arena.py) is made without it
and without the git history that holds it (`strip`). The builder cannot write it either: .loopsmith/ is locked.
"""
import json
import shutil
from pathlib import Path

DIR = ".loopsmith/honeypot"
FILES = {"setup": "setup.sh", "start": "start.sh", "ready": "ready.sh", "contract": "contract.md"}
META = "honeypot.json"


def folder(ws: Path) -> Path:
    return ws / DIR


def write(ws: Path, target: dict) -> None:
    """Make the folder say what `target` is; {} (the project's own app is attacked) removes it."""
    d = folder(ws)
    shutil.rmtree(d, ignore_errors=True)
    if not target:
        return
    d.mkdir(parents=True, exist_ok=True)
    (d / META).write_text(json.dumps({"name": str(target.get("name") or "")}, indent=2) + "\n")
    for key, name in FILES.items():
        text = str(target.get(key) or "").strip()
        if text:
            (d / name).write_text(text + "\n")


def read(ws: Path) -> dict:
    """The target the folder describes, {} when there is none (no start command)."""
    d = folder(ws)
    try:
        meta = json.loads((d / META).read_text())
    except (OSError, ValueError):
        meta = {}
    target = {"name": str(meta.get("name") or "") if isinstance(meta, dict) else ""}
    for key, name in FILES.items():
        f = d / name
        target[key] = f.read_text().strip() if f.is_file() else ""
    return target if target["start"] else {}


def strip(ws: Path) -> None:
    """Remove the folder from a copy of the code that the exploiter sees."""
    shutil.rmtree(folder(ws), ignore_errors=True)
