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


def playbook_paths(ws: Path) -> dict[str, Path]:
    """The project's playbooks by kind (they may not exist yet)."""
    return {k: ws / PLAYBOOK_DIR / f"{k}.yml" for k in KINDS}


def apply_command(kinds: list[str] | tuple[str, ...]) -> str:
    """The bash command (run from the repo root) that applies the given playbooks in order, e.g. base+dev."""
    bad = [k for k in kinds if k not in KINDS]
    if bad or not kinds:
        raise ValueError(f"unknown playbook kind(s): {', '.join(bad) or '(none)'}; use {', '.join(KINDS)}")
    books = " ".join(shlex.quote(f"{PLAYBOOK_DIR}/{k}.yml") for k in kinds)
    return f"ANSIBLE_NOCOLOR=1 ansible-playbook -i localhost, -c local {books}"


def kinds_for(ws: Path, profile: str) -> list[str]:
    """The playbooks of `profile` the project has, in the order they are applied."""
    paths = playbook_paths(ws)
    return [k for k in PROFILES[profile] if paths[k].exists()]


def has_profile(ws: Path, profile: str) -> bool:
    """The profile's own playbook exists (prod.yml for prod): without it the dev sandbox stands in."""
    return playbook_paths(ws)[PROFILES[profile][-1]].exists()


def image_prefix(pid: str, profile: str) -> str:
    return f"{IMAGE_REPO}/{pid.lower()}:{profile}-"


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
