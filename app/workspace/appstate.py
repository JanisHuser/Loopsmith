"""What an app leaves behind in a workspace (plain git, no LLM): the database files git ignores.

A check starts the app in the workspace and the app keeps its data there. `recipes.db` is ignored by git, so it is in
no commit and no merge, and it stays from one run to the next: two clones of the same code then answer differently.
The recipe manager's vendor bug passed its gate and QA in its own clone, whose database still had the tables an
earlier run had made, and failed three times on the feature branch, whose database was empty: the app never created
its tables. Its worker could not see that in its clone. So a check is run on the state a fresh checkout has:
clear() removes those files before a worker's next run, before a merge is tested and before every run of the
checks (loop/acceptance.run_setup): a worker's own unit tests make such a file during its run as well.
"""
import subprocess
from pathlib import Path

DATABASES = (".db", ".sqlite", ".sqlite3")
BESIDE = ("-journal", "-wal", "-shm")  # what SQLite writes next to a database
DEPENDENCIES = {"node_modules", ".venv", "venv", "site-packages", "vendor"}


def _is_database(name: str) -> bool:
    for extra in BESIDE:
        name = name.removesuffix(extra)
    return name.endswith(DATABASES)


def files(ws: Path) -> list[str]:
    """The database files in `ws` that git ignores (sorted): never one that is committed, never one a dependency
    brought along."""
    r = subprocess.run(["git", "ls-files", "--others", "--ignored", "--exclude-standard"], cwd=ws,
                       capture_output=True, text=True)
    if r.returncode != 0:
        return []
    return sorted(f for f in r.stdout.splitlines()
                  if _is_database(f.rsplit("/", 1)[-1]) and not DEPENDENCIES & set(f.split("/")[:-1]))


def clear(ws: Path) -> list[str]:
    """Remove them; returns the ones removed."""
    gone = []
    for f in files(ws):
        try:
            (ws / f).unlink()
        except OSError:
            continue
        gone.append(f)
    return gone
