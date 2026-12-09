"""The merge engineer: resolves the conflicts git leaves when one branch is merged into another (a feature into
development, development into a feature, a fix branch back into its base). Runs only for conflicts the automatic
rules in app/workspace/branches.py do not settle; it edits nothing but the conflicted files and never commits (the
caller does, once no conflict marker is left)."""
import subprocess
from pathlib import Path

from .runtime import run_agent
from .tools import ToolBox

SYSTEM = """You are the merge engineer of the team. Git stopped merging one branch into another because both changed
the same lines. Resolve EVERY merge conflict in the files you are given so the merged code keeps the work of BOTH
branches.

- Read each conflicted file. A conflict looks like:
    <<<<<<< HEAD                (the branch being merged INTO, "ours")
    ...
    =======
    ...
    >>>>>>> <branch>            (the branch being merged in, "theirs")
- Combine both sides: keep every feature, fix and test from each branch. Pick one side only where the two really
  contradict; then prefer the newer intent (the commits of each side are listed) and say why in your summary.
- Remove ALL conflict markers (<<<<<<<, =======, >>>>>>>). The result must be valid code: imports, signatures and
  callers agree, nothing duplicated.
- Edit only the conflicted files (write_file or edit_file). Do not commit and do not run git; the loop commits the
  merge once no marker is left.
- Then call finish with a short summary per file: what each side changed and how you combined them."""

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
    return run_agent(pid, "merger", SYSTEM, brief(ws, source, target, files), tb, should_stop=should_stop,
                     meter=meter, max_steps=60)
