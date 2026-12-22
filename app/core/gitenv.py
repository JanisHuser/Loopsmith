"""Git in the engine never runs what a workspace's own git data names.

The engine commits, merges and reads every workspace with plain `git` (store.git_commit, workspace/branches.py,
clones.py, ...), as the user Loopsmith runs as, with the Docker socket and the settings in reach. A repository's
.git/config can name programs git runs by itself: `core.fsmonitor` on every status and add, the hooks on every
commit and merge. An agent that wrote `.git/config` or `.git/hooks/pre-commit`, with its file tool or from its
sandbox's shell (the workspace is mounted there), or a cloned repository's own build script doing the same, had a
command run in the engine by the next commit.

`pin()` sets git's configuration from the environment (GIT_CONFIG_COUNT, read by every git the engine starts, and
ahead of any repository's own file): no hooks, no fsmonitor. The file tools refuse `.git/` besides
(agents/tools.py). What a sandbox's own git does stays inside the sandbox.
"""
import os

PINNED = {"core.hooksPath": "/dev/null", "core.fsmonitor": "false"}


def pin(env: dict[str, str] | None = None) -> None:
    """Add PINNED to the git configuration in `env` (the engine's own environment by default), once: values
    somebody set there already stay, and a second call changes nothing."""
    target = os.environ if env is None else env
    try:
        count = int(target.get("GIT_CONFIG_COUNT") or 0)
    except ValueError:
        count = 0
    have = {target.get(f"GIT_CONFIG_KEY_{i}") for i in range(count)}
    for key, value in PINNED.items():
        if key in have:
            continue
        target[f"GIT_CONFIG_KEY_{count}"] = key
        target[f"GIT_CONFIG_VALUE_{count}"] = value
        count += 1
    target["GIT_CONFIG_COUNT"] = str(count)
