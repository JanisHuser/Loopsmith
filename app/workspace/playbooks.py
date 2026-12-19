"""The project's Ansible playbooks (no LLM): ansible/base.yml, dev.yml and prod.yml in the repo, written by the DevOps
agent (app/agents/devops.py) and applied when a sandbox is created (app/workspace/sandbox.py).

A sandbox has a profile: `dev` (features, chats, tests: base + dev) or `prod` (the run gate: base + prod). Once a
profile's playbooks were applied, the sandbox is saved as an image, `env_tag()`, keyed by the playbooks' content and
the base image, so the next sandbox of that profile starts from it without running Ansible again.
"""
import hashlib
import shlex
from pathlib import Path

PLAYBOOK_DIR = "ansible"
KINDS = ("base", "dev", "prod")
PROFILES: dict[str, tuple[str, ...]] = {"dev": ("base", "dev"), "prod": ("base", "prod")}
IMAGE_REPO = "loopsmith-env"
# Ansible would otherwise pick Debian's /usr/bin/python3 as the target interpreter, so its pip module installs into a
# Python the app never runs under (or fails: Debian's Python is "externally managed"). The sandbox's python3 is the
# one on PATH (the image's /usr/local/bin/python3); the apt module re-runs itself under the Python with apt bindings.
# Written into a sandbox whose playbooks failed when it was created (app/workspace/sandbox.py): it runs on, but may
# lack what they install. The Run phase (app/workspace/phases.py) reports it when the app does not run.
PROVISION_NOTE = "/var/lib/loopsmith/provision-failed"
INTERPRETER = 'ANSIBLE_PYTHON_INTERPRETER="$(command -v python3)"'


def playbook_paths(ws: Path) -> dict[str, Path]:
    """The project's playbooks by kind (they may not exist yet)."""
    return {k: ws / PLAYBOOK_DIR / f"{k}.yml" for k in KINDS}


def apply_command(kinds: list[str] | tuple[str, ...]) -> str:
    """The bash command (run from the repo root) that applies the given playbooks in order, e.g. base+dev."""
    bad = [k for k in kinds if k not in KINDS]
    if bad or not kinds:
        raise ValueError(f"unknown playbook kind(s): {', '.join(bad) or '(none)'}; use {', '.join(KINDS)}")
    books = " ".join(shlex.quote(f"{PLAYBOOK_DIR}/{k}.yml") for k in kinds)
    return f"ANSIBLE_NOCOLOR=1 {INTERPRETER} ansible-playbook -i localhost, -c local {books}"


def kinds_for(ws: Path, profile: str) -> list[str]:
    """The playbooks of `profile` the project has, in the order they are applied."""
    paths = playbook_paths(ws)
    return [k for k in PROFILES[profile] if paths[k].exists()]


def has_profile(ws: Path, profile: str) -> bool:
    """The profile's own playbook exists (prod.yml for prod): without it the dev sandbox stands in."""
    return playbook_paths(ws)[PROFILES[profile][-1]].exists()


def image_prefix(pid: str, profile: str) -> str:
    return f"{IMAGE_REPO}/{pid.lower()}:{profile}-"


def failed_tag(tag: str) -> str:
    """The image of a sandbox whose playbooks (env tag `tag`) failed: kept as far as they got, with the failure note
    (PROVISION_NOTE), so the next sandbox of the same playbooks starts there instead of running them again."""
    return f"{tag}-failed"


def env_tag(pid: str, profile: str, ws: Path, base_image: str) -> str:
    """The cached image of this profile for the playbooks as they are now; '' when the project has none."""
    kinds = kinds_for(ws, profile)
    if not kinds:
        return ""
    h = hashlib.sha256(base_image.encode())
    for k in kinds:
        h.update(f"\0{k}\0".encode())
        h.update(playbook_paths(ws)[k].read_bytes())
    return image_prefix(pid, profile) + h.hexdigest()[:12]
