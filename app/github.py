"""Git + GitHub helpers. The token is passed per command as an HTTP header, never written into .git/config."""
import base64
import os
import re
import subprocess
from pathlib import Path

import httpx

from . import config

API = "https://api.github.com"


def __getattr__(name):  # github.TOKEN / github.OWNER always reflect current settings
    if name == "TOKEN":
        return config.GITHUB_TOKEN
    if name == "OWNER":
        return config.GITHUB_OWNER
    raise AttributeError(name)


def _auth_args() -> list[str]:
    if not config.GITHUB_TOKEN:
        return []
    b64 = base64.b64encode(f"x-access-token:{config.GITHUB_TOKEN}".encode()).decode()
    return ["-c", f"http.https://github.com/.extraheader=Authorization: Basic {b64}"]


def git(ws: Path, *args: str, timeout: int = 300) -> tuple[int, str]:
    p = subprocess.run(["git", *_auth_args(), *args], cwd=ws, capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    out = (p.stdout + p.stderr).replace(config.GITHUB_TOKEN, "***") if config.GITHUB_TOKEN else p.stdout + p.stderr
    return p.returncode, out


def _headers():
    return {"Authorization": f"Bearer {config.GITHUB_TOKEN}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def status() -> dict:
    if not config.GITHUB_TOKEN:
        return {"configured": False}
    try:
        r = httpx.get(f"{API}/user", headers=_headers(), timeout=10)
        return {"configured": True, "ok": r.status_code == 200, "login": r.json().get("login"),
                "owner": config.GITHUB_OWNER or r.json().get("login")}
    except Exception as e:  # noqa: BLE001
        return {"configured": True, "ok": False, "error": str(e)}


REPO_PREFIX = "loopsmith"


def repo_name(name: str) -> str:
    """Repositories Loopsmith creates are always named loopsmith-<name>, so they are easy to find on GitHub."""
    name = name.strip().strip("-")
    if name.lower() == REPO_PREFIX or name.lower().startswith(f"{REPO_PREFIX}-"):
        return name
    return f"{REPO_PREFIX}-{name}" if name else REPO_PREFIX


def create_repo(name: str, private: bool = True, description: str = "") -> str:
    if not config.GITHUB_TOKEN:
        raise RuntimeError("GITHUB_TOKEN is not set")
    name = repo_name(name)
    me = httpx.get(f"{API}/user", headers=_headers(), timeout=10).json().get("login")
    url = f"{API}/user/repos" if not config.GITHUB_OWNER or config.GITHUB_OWNER == me else f"{API}/orgs/{config.GITHUB_OWNER}/repos"
    r = httpx.post(url, headers=_headers(), timeout=30,
                   json={"name": name, "private": private, "description": description[:300], "auto_init": False})
    if r.status_code not in (200, 201):
        raise RuntimeError(f"GitHub create repo failed: {r.status_code} {r.text[:300]}")
    return r.json()["clone_url"]


def clone(url: str, dest: Path, branch: str | None = None) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    code, out = git(dest, "clone", url, ".", timeout=900)
    if code != 0:
        raise RuntimeError(f"git clone failed: {out[-500:]}")
    if branch:
        c, _ = git(dest, "checkout", branch)
        if c != 0:
            git(dest, "checkout", "-b", branch)


def push(ws: Path, branch: str) -> tuple[int, str]:
    return git(ws, "push", "-u", "origin", f"HEAD:refs/heads/{branch}", timeout=300)


def pull(ws: Path, branch: str) -> tuple[int, str]:
    return git(ws, "pull", "--rebase", "--autostash", "origin", branch, timeout=300)


def _owner_repo(url: str) -> tuple[str, str]:
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?/?$", url)
    if not m:
        raise RuntimeError(f"not a GitHub URL: {url}")
    return m.group(1), m.group(2)


def default_branch(url: str) -> str:
    owner, repo = _owner_repo(url)
    r = httpx.get(f"{API}/repos/{owner}/{repo}", headers=_headers(), timeout=10)
    return r.json().get("default_branch", "main") if r.status_code == 200 else "main"


def open_pr(url: str, branch: str, base: str, title: str, body: str) -> str:
    owner, repo = _owner_repo(url)
    r = httpx.post(f"{API}/repos/{owner}/{repo}/pulls", headers=_headers(), timeout=30,
                   json={"title": title, "head": branch, "base": base, "body": body})
    if r.status_code == 422 and "already exists" in r.text:
        r2 = httpx.get(f"{API}/repos/{owner}/{repo}/pulls", headers=_headers(),
                       params={"head": f"{owner}:{branch}", "state": "open"}, timeout=10)
        if r2.status_code == 200 and r2.json():
            return r2.json()[0]["html_url"]
    if r.status_code not in (200, 201):
        raise RuntimeError(f"GitHub PR failed: {r.status_code} {r.text[:300]}")
    return r.json()["html_url"]
