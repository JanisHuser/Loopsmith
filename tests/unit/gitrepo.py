"""Tiny helpers for tests that need a real (local, offline) git repo."""
import subprocess
from pathlib import Path


def git(ws: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True, check=True).stdout.strip()


def init(ws: Path, branch: str = "main") -> Path:
    git(ws, "init", "-q", "-b", branch)
    git(ws, "config", "user.email", "t@localhost")
    git(ws, "config", "user.name", "T")
    git(ws, "config", "commit.gpgsign", "false")
    return ws


def commit(ws: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        (ws / name).parent.mkdir(parents=True, exist_ok=True)
        (ws / name).write_text(text)
    git(ws, "add", "-A")
    git(ws, "commit", "-q", "-m", message)
    return git(ws, "rev-parse", "HEAD")


def story(ws: Path, name: str) -> str:
    """Check out branch `name` off development, as a story's clone has it."""
    git(ws, "checkout", "-q", "-B", name, "development")
    return name
