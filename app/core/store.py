"""Persistence.

Runtime state (status, event log) lives in data/projects/<id>/. Everything worth keeping lives in the
project's git repo under .loopsmith/ so it travels with the code on GitHub:

  .loopsmith/requirements.json   REQUIREMENTS.md   plan.json   CONTRACT.md   REPORT.md
  .loopsmith/acceptance/         locked acceptance tests (verifier only)
  .loopsmith/sessions/*.json     chats (app/chat/sessions.py)
  .loopsmith/sessions/files/     files uploaded to the chats (app/chat/files.py)
  (notes are part of the code: docs/notes/*.md, see notes.py)
  .loopsmith/guidance.json       project overrides of the development guidance (structure, test, quality, run)
  .loopsmith/quality/            locked analyzer configs generated from the quality goals, baseline.json
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TypeVar

from . import config, gitenv, jsonl
from ..workspace import branches, github
from ..project import feature_plan, stories, tickets
from .config import PROJECTS_DIR

gitenv.pin()  # before the engine's first git call: no hooks and no fsmonitor from a workspace's own .git/

_lock = threading.RLock()
repo_lock = _lock  # held by every commit; whoever rewrites a project's history holds it too
LS = ".loopsmith"
# Run output the app and its tools write (coverage data, caches, a local SQLite database): committed, it travelled
# with every feature and conflicted in each merge.
GITIGNORE = ("node_modules/\n.venv/\nvenv/\n__pycache__/\n*.pyc\n.pytest_cache/\n.mypy_cache/\n.ruff_cache/\n"
             ".coverage\n.coverage.*\nhtmlcov/\ncoverage/\ndist/\nbuild/\n.env\n.env.*\n*.log\n"
             "*.db\n*.sqlite\n*.sqlite3\n")


_reads_only: ContextVar[bool] = ContextVar("reads_only", default=False)


@contextmanager
def reads_only() -> Iterator[None]:
    """Within it nothing is written: the web process serving a read (app/web/). The engine is the only writer of
    data/, so a write here raises instead of racing it."""
    token = _reads_only.set(True)
    try:
        yield
    finally:
        _reads_only.reset(token)


def writable() -> None:
    """Raises inside reads_only."""
    if _reads_only.get():
        raise RuntimeError("the web process only reads: writing is the engine's")


def _slug(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", name).strip("-").lower()[:40]
    return s or "project"


def project_dir(pid: str) -> Path:
    d = (PROJECTS_DIR / pid).resolve()
    if PROJECTS_DIR.resolve() not in d.parents:
        raise ValueError("bad project id")
    return d


# The feature the current job works on, (pid, feature id, leaf id): its code lives in a clone of its own
# (app/workspace/clones.py), a leaf of it built side by side with others in a clone of the feature's clone
# (app/workspace/leafclones.py), so workspace() of that project points there. Leaf id '' = the feature's own clone.
# Queue workers start without one.
_lane: ContextVar[tuple[str, str, str] | None] = ContextVar("loopsmith_lane", default=None)
T = TypeVar("T")
_ID = re.compile(r"[A-Za-z0-9_-]+")


def main_workspace(pid: str) -> Path:
    """Loopsmith's own checkout of the project: on development, the hub every feature clone fetches from and is
    collected into, and the only one that pushes to the project's remote. Chats live here."""
    return project_dir(pid) / "workspace"


def feature_dir(pid: str, sid: str) -> Path:
    if not _ID.fullmatch(sid):
        raise ValueError("bad feature id")
    return project_dir(pid) / "features" / sid


def leaf_dir(pid: str, sid: str, tid: str) -> Path:
    """Where a leaf of the feature built beside others keeps its clone (projects/<pid>/features/<sid>/leaves/<tid>)."""
    if not _ID.fullmatch(tid):
        raise ValueError("bad leaf id")
    return feature_dir(pid, sid) / "leaves" / tid


def workspace(pid: str) -> Path:
    """The checkout the current job works in: its leaf's clone inside store.in_leaf(), its feature's clone inside
    store.in_feature(), else the main one."""
    lane_ = _lane.get()
    if lane_ and lane_[0] == pid:
        return (leaf_dir(pid, lane_[1], lane_[2]) if lane_[2] else feature_dir(pid, lane_[1])) / "workspace"
    return main_workspace(pid)


def lane(pid: str) -> str:
    """The feature the current job works on for this project (also inside one of its leaves), '' on the main
    checkout."""
    lane_ = _lane.get()
    return lane_[1] if lane_ and lane_[0] == pid else ""


def leaf(pid: str) -> str:
    """The leaf the current job builds in a clone of its own (store.in_leaf), '' otherwise."""
    lane_ = _lane.get()
    return lane_[2] if lane_ and lane_[0] == pid else ""


@contextmanager
def in_feature(pid: str, sid: str) -> Iterator[None]:
    """Inside the block, workspace(pid) is the feature's clone."""
    token = _lane.set((pid, sid, ""))
    try:
        yield
    finally:
        _lane.reset(token)


@contextmanager
def in_leaf(pid: str, sid: str, tid: str) -> Iterator[None]:
    """Inside the block, workspace(pid) is the clone of leaf `tid` of feature `sid`; lane(pid) is still `sid`."""
    leaf_dir(pid, sid, tid)  # a bad id fails here, not at the first workspace()
    token = _lane.set((pid, sid, tid))
    try:
        yield
    finally:
        _lane.reset(token)


@contextmanager
def on_main(pid: str) -> Iterator[None]:
    """Inside the block, workspace(pid) is the main checkout again (the Verifier's locked checks live there)."""
    token = _lane.set(None)
    try:
        yield
    finally:
        _lane.reset(token)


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
        if repo_state["mode"] in ("clone", "fork"):
            url = repo["url"].strip()
            upstream = ""
            if repo_state["mode"] == "fork":  # work on our own fork; the original stays the `upstream` remote
                url, upstream = github.fork_repo(url)
            base = github.default_branch(url) if "github.com" in url and github.TOKEN else "main"
            branch = repo.get("branch") or f"loopsmith/{_slug(name)}"
            github.clone(url, ws, branch)
            if upstream:
                github.set_upstream(ws, upstream)
            repo_state.update(url=url, branch=branch, base=base, **({"upstream": upstream} if upstream else {}))
            if repo.get("fresh"):  # ignore what an earlier Loopsmith project left in the repo
                shutil.rmtree(ws / LS, ignore_errors=True)
            else:
                imported = _import_from_repo(ws)
        else:
            ws.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=ws)
            if repo_state["mode"] == "new":
                url = github.create_repo(repo.get("name") or _slug(name), bool(repo.get("private", True)), description)
                subprocess.run(["git", "remote", "add", "origin", url], cwd=ws)
                repo_state.update(url=url, branch="main", base="main")
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    subprocess.run(["git", "config", "user.email", "loopsmith@localhost"], cwd=ws)
    subprocess.run(["git", "config", "user.name", "Loopsmith"], cwd=ws)
    for sub in ("acceptance", "sessions"):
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
    feature_plan.migrate(p)  # sprints -> features
    stories.migrate(p)
    tickets.migrate(p)
    stories.evaluate(p, config.STORY_SCORING, config.STORY_MIN_CLARITY)
    if (p.get("plan") or {}).get("features"):
        feature_plan.reconcile(p["plan"], p.get("stories") or [], p.get("tickets") or [])
    return p


def write_whole(f: Path, text: str) -> None:
    """Put `text` into `f` so that a crash or a power cut leaves the old file or the new one, never half of one:
    written beside it, flushed to the disk, then moved into its place."""
    tmp = f.with_name(f.name + ".tmp")
    with tmp.open("w") as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(f)


def save(p: dict) -> None:
    writable()
    with _lock:
        p["updated"] = time.time()
        write_whole(project_dir(p["id"]) / "project.json", json.dumps(p, indent=2))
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
        from ..project.lifecycle import markdown
        (d / "DECISIONS.md").write_text(markdown(p))
    if p.get("concept"):
        from ..project.concept import concept_text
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


def mutate(pid: str, fn: Callable[[dict], T]) -> T:
    """Load, change and save the project as one step, so features running side by side never overwrite each
    other's changes. Returns what fn returned."""
    with _lock:
        p = load(pid)
        out = fn(p)
        save(p)
        return out


WAITING = ("waiting", "blocked")  # chat statuses that wait for the user


def list_projects(busy: Mapping[str, str] | None = None, extra: Callable[[dict], dict] | None = None) -> list[dict]:
    """`busy`: chats with a turn in the work queue, session id -> 'queued' | 'running'. `extra`: more fields for a
    row, computed from its project.json."""
    out = []
    for d in sorted(PROJECTS_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        f = d / "project.json"
        if f.exists():
            try:
                p = json.loads(f.read_text())
            except (OSError, ValueError):  # one damaged project does not take the list (and the engine's start) away
                continue
            row = {k: p.get(k) for k in ("id", "name", "status", "iteration", "updated")}
            row["archived"] = bool(p.get("archived"))
            reqs = p.get("requirements") or []
            row.update(total=len(reqs), passed=sum(1 for r in reqs if (r.get("result") or {}).get("passed")))
            row["waiting"] = 0 if row["archived"] else _waiting(p, busy)
            row.update(extra(p) if extra else {})
            out.append(row)
    return out


def _waiting(p: dict, busy: Mapping[str, str] | None) -> int:
    """How many things wait for the user: open chats on their turn or with a question card, plus a project that
    needs attention."""
    try:
        sessions = list_sessions(p["id"], busy)
    except (OSError, ValueError, KeyError):  # a broken session file must not hide the project
        sessions = []
    return sum(1 for s in sessions if s["status"] in WAITING) + (1 if p.get("status") == "needs_attention" else 0)


def set_archived(pid: str, archived: bool) -> dict:
    """Archived projects keep all their data but leave the project list until they are restored."""
    p = update(pid, archived=archived)
    emit(pid, "phase", "Project archived" if archived else "Project restored")
    return p


def delete_project(pid: str) -> None:
    """Remove the project and everything Loopsmith keeps for it (workspace, events, usage). A remote repository
    on GitHub is not touched."""
    d = project_dir(pid)
    if not (d / "project.json").exists():
        raise FileNotFoundError(pid)
    with _lock:
        shutil.rmtree(d)


# --------------------------------------------------------------------------- events
_listeners: list = []


def subscribe(fn) -> None:
    """fn(pid, event) runs after every emitted event (outside the lock). A failing listener is ignored."""
    if fn not in _listeners:
        _listeners.append(fn)


def emit(pid: str, kind: str, text: str = "", **data) -> None:
    writable()
    ev = {"t": time.time(), "kind": kind, "text": text, **data}
    with _lock, open(project_dir(pid) / "events.jsonl", "a") as f:
        f.write(json.dumps(ev) + "\n")
    for fn in list(_listeners):
        try:
            fn(pid, ev)
        except Exception:  # a listener (e.g. progress posts) must never break the emitting job
            pass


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
    evs = [e for e in jsonl.parse(chunk) if e.get("kind") != "removed"]  # a deleted chat's events (_scrub_events)
    return evs, offset + len(chunk)


def read_events_page(pid: str, offset: int, limit: int) -> tuple[list[dict], int]:
    """Up to `limit` events from byte `offset` on, oldest first, and the offset right after the last one read: the
    whole log page by page (read_events gives the UI everything since its offset)."""
    f = project_dir(pid) / "events.jsonl"
    if not f.exists() or limit <= 0:
        return [], offset
    out: list[dict] = []
    with open(f, "rb") as fh:
        fh.seek(offset)
        while len(out) < limit and (line := fh.readline()).endswith(b"\n"):
            offset += len(line)
            out.extend(e for e in jsonl.parse(line) if e.get("kind") != "removed")
    return out, offset


# --------------------------------------------------------------------------- git
@contextmanager
def writes_held() -> Iterator[None]:
    """Inside the block no project is saved (nor mirrored into its workspace) and nothing is committed by another
    thread: a merge into a clone the loop keeps writing to (workspace/leafclones.merge) sees no file change under it.
    Keep it short: every save waits."""
    with _lock:
        yield


def git_commit(pid: str, message: str) -> None:
    """Commit everything in the workspace on the checked-out branch (local only: the remote gets finished features,
    app/loop/delivery.py). The first line of `message` is the subject, the rest the body
    (app/workspace/commits.py). Nothing is committed while a merge is in progress."""
    writable()
    ws = workspace(pid)
    first, _, rest = message.strip().partition("\n")
    args = ["-m", first[:200]] + (["-m", rest.strip()[:4000]] if rest.strip() else [])
    with _lock:
        if not branches.ready_to_commit(ws):  # the merge agent is resolving conflicts: the merge commit takes this
            return
        branches.keep_empty_dirs(ws)
        subprocess.run(["git", "add", "-A"], cwd=ws, capture_output=True)
        subprocess.run(["git", "commit", "-q", *args], cwd=ws, capture_output=True, text=True)


def git_log(pid: str, n: int = 30) -> list[dict]:
    r = subprocess.run(["git", "log", f"-{n}", "--pretty=format:%h\x1f%s\x1f%ar"], cwd=workspace(pid),
                       capture_output=True, text=True)
    return [dict(zip(("hash", "subject", "when"), l.split("\x1f"))) for l in r.stdout.splitlines() if l]


# --------------------------------------------------------------------------- chat sessions
def _sfile(pid: str, sid: str) -> Path:
    if not re.fullmatch(r"[a-z0-9-]+", sid):
        raise ValueError("bad session id")
    return main_workspace(pid) / LS / "sessions" / f"{sid}.json"


def create_session(pid: str, mode: str, title: str = "") -> dict:
    sid = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}"
    s = {"id": sid, "mode": mode, "title": title or f"{mode} chat", "messages": [], "created": time.time(),
         "updated": time.time(), "busy": False}
    save_session(pid, s)
    return s


def save_session(pid: str, s: dict) -> None:
    writable()
    s["updated"] = time.time()
    f = _sfile(pid, s["id"])
    f.parent.mkdir(parents=True, exist_ok=True)
    write_whole(f, json.dumps(s, indent=1))


def load_session(pid: str, sid: str) -> dict:
    return json.loads(_sfile(pid, sid).read_text())


def session_status(s: dict, busy: str | None = None) -> str:
    """draft (nothing sent yet) · queued (its turn waits in the work queue) · working (assistant busy) · blocked (a
    question card waits for your answers) · waiting (your turn) · idle (the assistant left nothing to answer) ·
    done (closed by you). `busy`: 'queued' | 'running' | None."""
    if s.get("closed"):
        return "done"
    if busy:
        return "working" if busy == "running" else "queued"
    if s.get("question"):
        return "blocked"
    if not any(m["role"] == "user" for m in s.get("messages", [])):
        return "draft"
    return "waiting" if s.get("needs_input", True) else "idle"


def list_sessions(pid: str, busy: Mapping[str, str] | None = None) -> list[dict]:
    """`busy`: chats with a turn in the work queue, session id -> 'queued' | 'running'."""
    busy = busy or {}
    d = main_workspace(pid) / LS / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    out = []
    for f in sorted(d.glob("*.json"), reverse=True):
        try:
            s = json.loads(f.read_text())
        except (OSError, ValueError):  # a damaged chat does not take the others away
            continue
        state = busy.get(s["id"])
        out.append({k: s.get(k) for k in ("id", "mode", "title", "updated", "mockup")} |
                   {"busy": bool(state), "status": session_status(s, state),
                    "count": sum(1 for m in s["messages"] if m["role"] == "user"),
                    "queued": len(s.get("queue") or [])})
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


def session_path(sid: str) -> str:
    """The session file's path inside the workspace repo."""
    _sfile("x", sid)  # validates the id
    return f"{LS}/sessions/{sid}.json"


def delete_session(pid: str, sid: str) -> None:
    """Remove a chat from Loopsmith's own records: its file (committed as removed), the events it emitted, its link
    in the usage log, and the project's pointer to it. Its git history is purged by the caller (app/chat/sessions.py,
    app/workspace/history.py)."""
    with _lock:
        p = load(pid)
        stale = [k for k, v in p.items() if k.endswith("_session") and v == sid]
        if stale:
            update(pid, **{k: None for k in stale})
        _scrub_events(pid, sid)
        _scrub_usage(pid, sid)
        _sfile(pid, sid).unlink(missing_ok=True)
        git_commit(pid, f"session: remove {sid}")  # last: the history purge needs a clean working tree


_REMOVED = b'{"kind": "removed"}'


def _scrub_events(pid: str, sid: str) -> None:
    """Blank the chat's events in place: each line keeps its length, so the byte offsets the UI polls with stay
    valid (read_events skips the blanked lines)."""
    f = project_dir(pid) / "events.jsonl"
    if not f.exists():
        return
    out = []
    for line in f.read_bytes().split(b"\n"):
        mine = any(e.get("session") == sid for e in jsonl.parse(line))
        out.append(_REMOVED.ljust(len(line)) if mine and len(line) >= len(_REMOVED) else line)
    f.write_bytes(b"\n".join(out))


def _scrub_usage(pid: str, sid: str) -> None:
    """Keep the chat's model calls in the cost totals, without the link to the deleted chat."""
    f = project_dir(pid) / "usage.jsonl"
    if not f.exists():
        return
    rows = jsonl.parse(f.read_bytes())
    if any(r.get("session") == sid for r in rows):
        f.write_text("".join(json.dumps({**r, "session": "" if r.get("session") == sid else r.get("session", "")})
                             + "\n" for r in rows))
