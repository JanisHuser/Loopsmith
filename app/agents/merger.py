"""The merge engineer: resolves the conflicts git leaves when one branch is merged into another (a feature into
development, development into a feature, a fix branch back into its base). Runs only for conflicts the automatic
rules in app/workspace/branches.py do not settle; it edits nothing but the conflicted files and never commits (the
caller does, once no conflict marker is left)."""
import subprocess
from pathlib import Path

from .base import ToolAgent


def _log(ws: Path, rng: str) -> str:
    r = subprocess.run(["git", "log", "--oneline", "-15", rng], cwd=ws, capture_output=True, text=True)
    return r.stdout.strip() or "(none)"


class Merger(ToolAgent):
    """Resolves the conflicts in `files` (workspace-relative) of the merge of `source` into `target` in `ws`."""
    name = "merger"
    skills = ("merge",)
    tools = ("list_files", "read_file", "search", "write_file", "edit_file", "finish")
    access = "merger"
    max_steps = 60

    def __init__(self, pid: str, ws: Path, source: str, target: str, files: list[str], problems: str = "", **kw):
        super().__init__(pid, **kw)
        self.ws, self.source, self.target, self.files = ws, source, target, files
        self.problems = problems  # what a resolution before this run broke: the files no longer parse

    def workspace(self) -> Path:
        return self.ws

    def make_toolbox(self, **limits):
        return super().make_toolbox(writable=set(self.files), **limits)

    def task(self) -> str:
        """Which branches, which files, and what each side did since they split."""
        return (f"Merging {self.source} into {self.target} (checked out) stopped on conflicts in:\n"
                + "\n".join(f"- {f}" for f in self.files)
                + f"\n\nCommits on {self.target} (ours) since the branches split:\n{_log(self.ws, 'MERGE_HEAD..HEAD')}"
                + f"\n\nCommits on {self.source} (theirs) since the branches split:\n"
                + _log(self.ws, "HEAD..MERGE_HEAD")
                + (f"\n\nThe conflicts are resolved, but these files no longer parse. Repair them (read each one "
                   f"whole, keep what both sides meant):\n{self.problems}" if self.problems else ""))
