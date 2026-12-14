"""Git + GitHub helpers. The token is passed per command as an HTTP header, never written into .git/config."""
import base64
import os
import re
import subprocess
import time
from pathlib import Path

import httpx

from ..core import config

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


def _login() -> str:
    return httpx.get(f"{API}/user", headers=_headers(), timeout=10).json().get("login") or ""


def _find_repo(owner: str, name: str) -> str | None:
    """Clone URL of owner/name, or None if it does not exist (or the token cannot see it)."""
    r = httpx.get(f"{API}/repos/{owner}/{name}", headers=_headers(), timeout=10)
    return r.json().get("clone_url") if r.status_code == 200 else None


def _create(owner: str, name: str, private: bool, description: str, me: str) -> str:
    url = f"{API}/user/repos" if owner == me else f"{API}/orgs/{owner}/repos"
    r = httpx.post(url, headers=_headers(), timeout=30,
                   json={"name": name, "private": private, "description": description[:300], "auto_init": False})
    if r.status_code not in (200, 201):
        raise RuntimeError(f"GitHub create repo failed: {r.status_code} {r.text[:300]}")
    return r.json()["clone_url"]


def create_repo(name: str, private: bool = True, description: str = "") -> str:
    if not config.GITHUB_TOKEN:
        raise RuntimeError("GITHUB_TOKEN is not set")
    me = _login()
    return _create(config.GITHUB_OWNER or me, repo_name(name), private, description, me)


def ensure_repo(name: str, private: bool = True, description: str = "") -> tuple[str, bool]:
    """The repo loopsmith-<name> under GITHUB_OWNER (or the token's user): reused if it exists, else created.
    Returns (clone URL, created)."""
    if not config.GITHUB_TOKEN:
        raise RuntimeError("no GitHub token: set GITHUB_TOKEN in Settings")
    me = _login()
    owner, name = config.GITHUB_OWNER or me, repo_name(name)
    url = _find_repo(owner, name)
    return (url, False) if url else (_create(owner, name, private, description, me), True)


def fork_repo(url: str, wait: float = 60.0) -> tuple[str, str]:
    """Fork the GitHub repo at `url` into GITHUB_OWNER (or the token's user). GitHub reuses an existing fork.
    Returns (clone URL of the fork, clone URL of the original). Waits until the fork is ready to clone: GitHub
    creates it in the background."""
    if not config.GITHUB_TOKEN:
        raise RuntimeError("no GitHub token: set GITHUB_TOKEN in Settings to fork a repository")
    owner, repo = _owner_repo(url)
    me = _login()
    target = config.GITHUB_OWNER or me
    if target.lower() == owner.lower():
        raise RuntimeError(f"{owner}/{repo} already belongs to {target}: use 'Existing repo' instead of forking it")
    body = {"organization": target} if target != me else {}
    r = httpx.post(f"{API}/repos/{owner}/{repo}/forks", headers=_headers(), timeout=60, json=body)
    if r.status_code not in (200, 201, 202):
        raise RuntimeError(f"GitHub fork failed: {r.status_code} {r.text[:300]}")
    data = r.json()
    fork_owner, fork_name = (data.get("owner") or {}).get("login") or target, data.get("name") or repo
    upstream = ((data.get("parent") or data.get("source") or {}).get("clone_url")
                or f"https://github.com/{owner}/{repo}.git")
    deadline = time.monotonic() + wait
    while True:
        ready = _find_repo(fork_owner, fork_name)
        if ready:
            return ready, upstream
        if time.monotonic() >= deadline:
            raise RuntimeError(f"GitHub fork {fork_owner}/{fork_name} is not ready yet; try again in a minute")
        time.sleep(2)


def set_upstream(ws: Path, url: str) -> None:
    """The original of a fork, as the `upstream` remote (fetch only: Loopsmith never pushes there)."""
    code, _ = git(ws, "remote", "get-url", "upstream")
    git(ws, "remote", "set-url" if code == 0 else "add", "upstream", url)
    git(ws, "remote", "set-url", "--push", "upstream", "no-push")


def set_remote(ws: Path, url: str) -> None:
    code, _ = git(ws, "remote", "get-url", "origin")
    git(ws, "remote", "set-url" if code == 0 else "add", "origin", url)


def clone(url: str, dest: Path, branch: str | None = None) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    code, out = git(dest, "clone", url, ".", timeout=900)
    if code != 0:
        raise RuntimeError(f"git clone failed: {out[-500:]}")
    if branch:
        c, _ = git(dest, "checkout", branch)
        if c != 0:
            git(dest, "checkout", "-b", branch)


def push(ws: Path, branch: str, src: str = "HEAD") -> tuple[int, str]:
    """Push local `src` (a branch name or HEAD) to the remote branch `branch`."""
    return git(ws, "push", "-u", "origin", f"{src}:refs/heads/{branch}", timeout=300)


def push_or_create(ws: Path, url: str, branch: str, private: bool = True,
                   description: str = "", src: str = "HEAD") -> tuple[int, str, bool]:
    """Push; if GitHub says the remote repo does not exist, create it (same owner and name) and push again.
    Returns (exit code, output, created)."""
    code, out = push(ws, branch, src)
    if code == 0 or not config.GITHUB_TOKEN or "not found" not in out.lower() or "github.com" not in url:
        return code, out, False
    owner, name = _owner_repo(url)
    if _find_repo(owner, name):
        return code, out, False  # it exists: the push failed for another reason
    _create(owner, name, private, description, _login())
    code, out = push(ws, branch, src)
    return code, f"Created {owner}/{name} on GitHub.\n{out}", True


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


def issues(url: str, label: str, limit: int = 100) -> list[dict]:
    """The open issues with `label`, oldest first (pull requests left out). Works without a token on public repos."""
    owner, repo = _owner_repo(url)
    r = httpx.get(f"{API}/repos/{owner}/{repo}/issues", headers=_headers() if config.GITHUB_TOKEN else {}, timeout=20,
                  params={"labels": label, "state": "open", "sort": "created", "direction": "asc", "per_page": limit})
    if r.status_code != 200:
        raise RuntimeError(f"GitHub said {r.status_code} for the issues of {owner}/{repo}")
    return [i for i in r.json() if "pull_request" not in i]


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
