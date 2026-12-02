"""Persistence.

Runtime state (status, event log) lives in data/projects/<id>/. Everything worth keeping lives in the
project's git repo under .loopsmith/ so it travels with the code on GitHub:

  .loopsmith/requirements.json   REQUIREMENTS.md   plan.json   CONTRACT.md   REPORT.md
  .loopsmith/acceptance/         locked acceptance tests (verifier only)
  .loopsmith/knowledge/*.md      project knowledge base
  .loopsmith/sessions/*.json     chat sessions
  .loopsmith/guidance.json       project overrides of the development guidance (structure, test, quality, run)
  .loopsmith/quality/            locked analyzer configs generated from the quality goals, baseline.json
"""
import json
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path

from . import config, github, stories
from .config import PROJECTS_DIR

_lock = threading.RLock()
LS = ".loopsmith"
GITIGNORE = "node_modules/\n.venv/\nvenv/\n__pycache__/\n*.pyc\n.pytest_cache/\ndist/\nbuild/\n.env\n.env.*\n*.log\n"


def _slug(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-").lower()[:40]
    return s or "project"


def project_dir(pid: str) -> Path:
    d = (PROJECTS_DIR / pid).resolve()
    if PROJECTS_DIR.resolve() not in d.parents:
        raise ValueError("bad project id")
    return d


def workspace(pid: str) -> Path:
    return project_dir(pid) / "workspace"


def lsdir(pid: str) -> Path:
    return workspace(pid) / LS


# --------------------------------------------------------------------------- projects
def create_project(name: str, description: str, repo: dict | None = None) -> dict:
    repo = repo or {"mode": "none"}
    pid = f"{_slug(name)}-{uuid.uuid4().hex[:6]}"
    d = project_dir(pid)
    ws = d / "workspace"
    d.mkdir(parents=True)
    imported = {}
    repo_state = {"mode": repo.get("mode", "none"), "url": "", "branch": "main", "base": "main",
                  "auto_push": bool(repo.get("auto_push", True))}
    try:
        if repo_state["mode"] == "clone":
            url = repo["url"].strip()
            base = github.default_branch(url) if "github.com" in url and github.TOKEN else "main"
            branch = repo.get("branch") or f"loopsmith/{_slug(name)}"
            github.clone(url, ws, branch)
            repo_state.update(url=url, branch=branch, base=base)
            imported = _import_from_repo(ws)
        else:
            ws.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=ws)
            if repo_state["mode"] == "new":
                url = github.create_repo(repo.get("name") or _slug(name), bool(repo.get("private", True)), description)
                subprocess.run(["git", "remote", "add", "origin", url], cwd=ws)
                repo_state.update(url=url, branch="main", base="main")
    except Exception:
        import shutil
        shutil.rmtree(d, ignore_errors=True)
        raise
    subprocess.run(["git", "config", "user.email", "loopsmith@localhost"], cwd=ws)
    subprocess.run(["git", "config", "user.name", "Loopsmith"], cwd=ws)
    for sub in ("acceptance", "knowledge", "sessions"):
        (ws / LS / sub).mkdir(parents=True, exist_ok=True)
        keep = ws / LS / sub / ".gitkeep"
        if not any((ws / LS / sub).iterdir()):
            keep.touch()
    if not (ws / ".gitignore").exists():
        (ws / ".gitignore").write_text(GITIGNORE)
    p = {
        "id": pid, "name": name, "description": imported.get("description") or description,
        "status": "draft", "phase_detail": "", "questions": [], "answers": "",
        "requirements": imported.get("requirements", []), "plan": imported.get("plan"),
        **({"stories": imported["stories"]} if "stories" in imported else {}),
        "built": bool(imported.get("plan")), "iteration": 0, "max_iterations": None,
        "history": [], "notes": imported.get("notes", []), "repo": repo_state,
        "guidance": imported.get("guidance", {}), "gates": {},
        "created": time.time(), "updated": time.time(),
    }
    save(p)
    git_commit(pid, "loopsmith: initialise project")
    return p


def _import_from_repo(ws: Path) -> dict:
    """Pick up requirements/plan when cloning a repo Loopsmith worked on before."""
    out = {}
    f = ws / LS / "requirements.json"
    if f.exists():
        data = json.loads(f.read_text())
        out["requirements"] = data.get("requirements", [])
        out["description"] = data.get("description", "")
        out["notes"] = data.get("notes", [])
        if "stories" in data:
            out["stories"] = data["stories"]
    f = ws / LS / "plan.json"
    if f.exists():
        out["plan"] = json.loads(f.read_text())
    f = ws / LS / "guidance.json"
    if f.exists():
        out["guidance"] = json.loads(f.read_text())
    return out


def load(pid: str) -> dict:
    """The project, with older projects migrated to stories + requirements and the story links up to date."""
    with _lock:
        p = json.loads((project_dir(pid) / "project.json").read_text())
    stories.migrate(p)
    stories.evaluate(p, config.STORY_SCORING, config.STORY_MIN_CLARITY)
    if (p.get("plan") or {}).get("sprints"):
        from .sprints import reconcile
        reconcile(p["plan"], p.get("stories") or [], p.get("tickets") or [])
    return p


def save(p: dict) -> None:
    with _lock:
        p["updated"] = time.time()
        f = project_dir(p["id"]) / "project.json"
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(p, indent=2))
        tmp.replace(f)
        _mirror(p)


def _mirror(p: dict) -> None:
    """Write the durable parts into the repo so they are versioned with the code."""
    d = workspace(p["id"]) / LS
    if not d.parent.exists():
        return
    d.mkdir(exist_ok=True)
    (d / "requirements.json").write_text(json.dumps(
        {"name": p["name"], "description": p["description"], "notes": p.get("notes", []),
         "stories": p.get("stories", []), "requirements": p["requirements"]}, indent=2))
    (d / "REQUIREMENTS.md").write_text(render_requirements_md(p))
    if p.get("tickets"):
        (d / "tickets.json").write_text(json.dumps(p["tickets"], indent=2))
    if p.get("decisions"):
        from .lifecycle import markdown
        (d / "DECISIONS.md").write_text(markdown(p))
    if p.get("concept"):
        from .discovery import concept_text
        (d / "CONCEPT.md").write_text(f"# Product concept: {p['name']}\n\n{concept_text(p['concept'])}\n")
    if p.get("plan"):
        (d / "plan.json").write_text(json.dumps(p["plan"], indent=2))
        plan = p["plan"]
        test, run = plan.get("test") or {}, plan.get("run") or {}
        (d / "CONTRACT.md").write_text(
            f"# Contract\n\nStack: {plan.get('stack', '')}\n\nSetup: `{plan.get('setup_command', '')}`\n\n"
            f"Test: `{test.get('command', '')}`\n\nRun: start `{run.get('start', '')}` · ready "
            f"`{run.get('ready', '')}` · smoke `{run.get('smoke', '')}`\n\n"
            f"Structure preset: {(plan.get('structure') or {}).get('preset', '')}\n\n{plan['contract']}\n")
    g = d / "guidance.json"
    if p.get("guidance"):
        g.write_text(json.dumps(p["guidance"], indent=2))
    elif g.exists():
        g.unlink()


def render_requirements_md(p: dict) -> str:
    lines = [f"# {p['name']} — Requirements", "", p["description"], ""]
    if p.get("stories"):
        lines += ["# User stories", ""]
        for st in p["stories"]:
            lines += [f"## {st['id']}: {st['title']}", f"*{st.get('priority', 'must')} · {st.get('complexity') or '?'} "
                      f"points · {'ready' if st.get('ready') else 'needs clarification'}*", "",
                      stories.brief(st), ""]
        lines += ["# Requirements", ""]
    for r in p["requirements"]:
        res = r.get("result") or {}
        state = "✅ verified" if res.get("passed") else ("❌ failing" if res else "⏳ not verified")
        kind = "non-functional" if r.get("kind") == "non_functional" else "functional"
        lines += [f"## {r['id']}: {r['title']}",
                  f"*{kind} · {r.get('priority', 'must')} · {r.get('verification')} · {state}*",
                  "", r.get("description", ""), ""]
        if r.get("story_context"):
            lines += [f"Part of: {', '.join(r.get('stories') or [])}", ""]
        lines += ["**Acceptance criteria**"]
        lines += [f"- {c}" for c in r.get("acceptance_criteria", [])]
        if (r.get("check") or {}).get("command"):
            lines += ["", f"Check: `{r['check']['command']}`"]
        lines.append("")
    return "\n".join(lines)


def update(pid: str, **fields) -> dict:
    with _lock:
        p = load(pid)
        p.update(fields)
        save(p)
        return p


def list_projects(running_sessions: set | frozenset = frozenset()) -> list[dict]:
    out = []
    for d in sorted(PROJECTS_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        f = d / "project.json"
        if f.exists():
            p = json.loads(f.read_text())
            row = {k: p.get(k) for k in ("id", "name", "status", "iteration", "updated")}
            reqs = p.get("requirements") or []
            row.update(total=len(reqs), passed=sum(1 for r in reqs if (r.get("result") or {}).get("passed")))
            try:
                sessions = list_sessions(p["id"], running_sessions)
            except Exception:  # noqa: BLE001
                sessions = []
            row["waiting"] = sum(1 for s in sessions if s["status"] == "waiting") + \
                (1 if p.get("status") == "needs_attention" else 0)
            out.append(row)
    return out


# --------------------------------------------------------------------------- events
def emit(pid: str, kind: str, text: str = "", **data) -> None:
    ev = {"t": time.time(), "kind": kind, "text": text, **data}
    with _lock:
        with open(project_dir(pid) / "events.jsonl", "a") as f:
            f.write(json.dumps(ev) + "\n")


def last_activity(pid: str, tail_bytes: int = 200_000) -> dict[str, dict]:
    """The latest event of every agent role (role prefix -> {role, kind, text, t}), from the end of the log."""
    f = project_dir(pid) / "events.jsonl"
    if not f.exists():
        return {}
    start = max(0, f.stat().st_size - tail_bytes)
    with open(f, "rb") as fh:
        fh.seek(start)
        lines = fh.read().decode("utf-8", "replace").splitlines()[1 if start else 0:]  # a cut first line
    out: dict[str, dict] = {}
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("role") and e.get("kind") in ("agent", "tool", "summary", "tool_result"):
            text = e.get("text", "")
            if e["kind"] == "tool_result":
                continue  # outputs are noise for a status line
            out[e["role"].split(":")[0]] = {"role": e["role"], "kind": e["kind"], "text": text[:240], "t": e["t"]}
    return out


def read_events(pid: str, offset: int) -> tuple[list[dict], int]:
    f = project_dir(pid) / "events.jsonl"
    if not f.exists():
        return [], offset
    with open(f, "rb") as fh:
        fh.seek(offset)
        data = fh.read()
    end = data.rfind(b"\n")
    if end < 0:
        return [], offset
    chunk = data[: end + 1]
    evs = [json.loads(l) for l in chunk.decode("utf-8", "replace").splitlines() if l.strip()]
    return evs, offset + len(chunk)


# --------------------------------------------------------------------------- git
def git_commit(pid: str, message: str, push: bool = True) -> None:
    ws = workspace(pid)
    with _lock:
        subprocess.run(["git", "add", "-A"], cwd=ws, capture_output=True)
        r = subprocess.run(["git", "commit", "-q", "-m", message[:200]], cwd=ws, capture_output=True, text=True)
    if r.returncode != 0:
        return  # nothing to commit
    p = load(pid)
    repo = p.get("repo") or {}
    if push and repo.get("url") and repo.get("auto_push"):
        code, out = github.push(ws, repo["branch"])
        if code != 0:
            emit(pid, "warn", f"git push failed: {out[-400:]}")


def git_log(pid: str, n: int = 30) -> list[dict]:
    r = subprocess.run(["git", "log", f"-{n}", "--pretty=format:%h\x1f%s\x1f%ar"], cwd=workspace(pid),
                       capture_output=True, text=True)
    return [dict(zip(("hash", "subject", "when"), l.split("\x1f"))) for l in r.stdout.splitlines() if l]


# --------------------------------------------------------------------------- knowledge
def _kname(name: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9._-]+", "-", name.strip()).strip("-.").lower()[:60] or "note"
    return base if base.endswith(".md") else base + ".md"


def list_knowledge(pid: str) -> list[dict]:
    d = lsdir(pid) / "knowledge"
    d.mkdir(parents=True, exist_ok=True)
    return [{"name": f.name, "size": f.stat().st_size, "preview": f.read_text(errors="replace")[:160]}
            for f in sorted(d.glob("*.md"))]


def read_knowledge(pid: str, name: str) -> str:
    return (lsdir(pid) / "knowledge" / _kname(name)).read_text()


def write_knowledge(pid: str, name: str, content: str, commit: bool = True) -> str:
    n = _kname(name)
    f = lsdir(pid) / "knowledge" / n
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content)
    if commit:
        git_commit(pid, f"knowledge: {n}")
    return n


def delete_knowledge(pid: str, name: str) -> None:
    (lsdir(pid) / "knowledge" / _kname(name)).unlink(missing_ok=True)
    git_commit(pid, f"knowledge: remove {_kname(name)}")


def knowledge_context(pid: str, limit: int = 6000) -> str:
    items = list_knowledge(pid)
    if not items:
        return ""
    out, used = [], 0
    for k in items:
        body = read_knowledge(pid, k["name"])
        if used + len(body) <= limit:
            out.append(f"### {k['name']}\n{body}")
            used += len(body)
        else:
            out.append(f"### {k['name']} (not inlined; read_file {LS}/knowledge/{k['name']})")
    return "\n\nPROJECT KNOWLEDGE (decisions, conventions, domain facts — follow them):\n" + "\n\n".join(out)


# --------------------------------------------------------------------------- chat sessions
def _sfile(pid: str, sid: str) -> Path:
    if not re.fullmatch(r"[a-z0-9-]+", sid):
        raise ValueError("bad session id")
    return lsdir(pid) / "sessions" / f"{sid}.json"


def create_session(pid: str, mode: str, title: str = "") -> dict:
    sid = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
    s = {"id": sid, "mode": mode, "title": title or f"{mode} chat", "messages": [], "created": time.time(),
         "updated": time.time(), "busy": False}
    save_session(pid, s)
    return s


def save_session(pid: str, s: dict) -> None:
    s["updated"] = time.time()
    f = _sfile(pid, s["id"])
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(s, indent=1))


def load_session(pid: str, sid: str) -> dict:
    return json.loads(_sfile(pid, sid).read_text())


def session_status(s: dict, running: bool) -> str:
    """draft (nothing sent yet) · working (assistant busy) · waiting (your turn) · done (closed by you)."""
    if s.get("closed"):
        return "done"
    if running:
        return "working"
    if not any(m["role"] == "user" for m in s.get("messages", [])):
        return "draft"
    return "waiting"


def list_sessions(pid: str, running: set | frozenset = frozenset()) -> list[dict]:
    d = lsdir(pid) / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for f in sorted(d.glob("*.json"), reverse=True):
        s = json.loads(f.read_text())
        is_running = s["id"] in running
        out.append({k: s.get(k) for k in ("id", "mode", "title", "updated")} |
                   {"busy": is_running, "status": session_status(s, is_running),
                    "count": sum(1 for m in s["messages"] if m["role"] == "user")})
    return out


def set_session(pid: str, sid: str, closed: bool | None = None, title: str | None = None) -> dict:
    s = load_session(pid, sid)
    if closed is not None:
        s["closed"] = closed
    if title:
        s["title"] = title.strip()[:120]
    save_session(pid, s)
    git_commit(pid, f"session {s['mode']}: {'done' if s.get('closed') else 'reopened'} — {s['title'][:50]}")
    return s


def delete_session(pid: str, sid: str) -> None:
    _sfile(pid, sid).unlink(missing_ok=True)
    git_commit(pid, f"session: remove {sid}")
