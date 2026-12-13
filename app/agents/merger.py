"""The merge engineer: resolves the conflicts git leaves when one branch is merged into another (a feature into
development, development into a feature, a fix branch back into its base). Runs only for conflicts the automatic
rules in app/workspace/branches.py do not settle; it edits nothing but the conflicted files and never commits (the
caller does, once no conflict marker is left)."""
import subprocess
from pathlib import Path

from . import base
from .runtime import run_agent
from .tools import ToolBox

TOOLS = ["list_files", "read_file", "search", "write_file", "edit_file", "finish"]


def _log(ws: Path, rng: str) -> str:
    r = subprocess.run(["git", "log", "--oneline", "-15", rng], cwd=ws, capture_output=True, text=True)
    return r.stdout.strip() or "(none)"


def brief(ws: Path, source: str, target: str, files: list[str]) -> str:
    """The task: which branches, which files, and what each side did since they split."""
    return (f"Merging {source} into {target} (checked out) stopped on conflicts in:\n"
            + "\n".join(f"- {f}" for f in files)
            + f"\n\nCommits on {target} (ours) since the branches split:\n{_log(ws, 'MERGE_HEAD..HEAD')}"
            + f"\n\nCommits on {source} (theirs) since the branches split:\n{_log(ws, 'HEAD..MERGE_HEAD')}")


def resolve(pid: str, ws: Path, source: str, target: str, files: list[str], should_stop=lambda: False,
            meter: dict | None = None) -> dict:
    """One merge-agent run over the conflicted `files` (workspace-relative). Returns the agent result."""
    tb = ToolBox(ws, "merger", TOOLS, writable=set(files))
    return run_agent(pid, "merger", base.system(pid, "merge"), brief(ws, source, target, files), tb,
                     should_stop=should_stop, meter=meter, max_steps=60)
