"""Removing one file from a project's git history, so that what the user deleted (a chat) is gone from the repo too.

Every local branch and tag is rewritten without the file (git filter-branch), commits that only touched it are
dropped, and the old objects are pruned. History that already reached the remote is not rewritten: that would need a
force-push over the user's remote branches, so purge() refuses and says why.
"""
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

# filter-branch's --msg-filter: replaces whole subject lines given in LOOPSMITH_SUBJECTS (a JSON {old: new} map)
_MSG_FILTER = ("import json, os, sys; m = json.loads(os.environ['LOOPSMITH_SUBJECTS']); "
               "t = sys.stdin.read(); s, nl, rest = t.partition(chr(10)); sys.stdout.write(m.get(s, s) + nl + rest)")


def _git(ws: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True, env=env)


def in_history(ws: Path, rel: str, refs: str = "--all") -> bool:
    """True when a commit reachable from `refs` (--all, --remotes, --branches) touched the file."""
    return bool(_git(ws, "log", refs, "--format=%h", "-1", "--", rel).stdout.strip())


def purge(ws: Path, rel: str, subjects: dict[str, str] | None = None) -> str:
    """Rewrite the local history without `rel` (a path relative to the repo root); `subjects` renames commit
    subjects that quote the file's content ({old subject: new}). Returns '' when the file is no longer in any local
    commit, or the reason it is still there. The working tree must be committed first."""
    if not (ws / ".git").exists() or not in_history(ws, rel):
        return ""
    if in_history(ws, rel, "--remotes"):
        return "it was already pushed to the remote, and Loopsmith does not rewrite the remote's history"
    env = {**os.environ, "FILTER_BRANCH_SQUELCH_WARNING": "1", "LOOPSMITH_SUBJECTS": json.dumps(subjects or {})}
    msg = ["--msg-filter", f"{shlex.quote(sys.executable)} -c {shlex.quote(_MSG_FILTER)}"] if subjects else []
    r = _git(ws, "filter-branch", "-f", "--prune-empty", "--tag-name-filter", "cat", *msg, "--index-filter",
             f"git rm -q --cached --ignore-unmatch -- {shlex.quote(rel)}", "--", "--branches", "--tags", env=env)
    if r.returncode != 0:
        return f"git could not rewrite the history: {(r.stderr or r.stdout).strip()[-300:]}"
    for ref in _git(ws, "for-each-ref", "--format=%(refname)", "refs/original").stdout.split():
        _git(ws, "update-ref", "-d", ref)  # filter-branch's backup of the old history
    _git(ws, "reflog", "expire", "--expire=now", "--all")
    _git(ws, "gc", "-q", "--prune=now")
    return "" if not in_history(ws, rel) else "it is still referenced (a stash or another ref)"
