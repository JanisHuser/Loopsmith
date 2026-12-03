"""HTTP API + static UI."""
import asyncio
import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .conversations import chat, implementation
from .core import config, guidance, livecalls, llm, models, resources, store, usage
from .loop import actions, changes, pipeline, runner, verify
from .project import board, concept, mockups, notes, requirements
from .workspace import github, gitview, quality, sandbox, screenshots
from .workspace.shell import IGNORE_DIRS

app = FastAPI(title="Loopsmith")
STATIC = Path(__file__).parent / "static"
MODEL_HOST_DIR = Path(__file__).parent.parent / "model-host"
NOVNC_DIR = Path(os.environ.get("NOVNC_DIR", "/opt/novnc"))  # noVNC web client, installed by the Dockerfile


@app.on_event("startup")
def recover_interrupted():
    """A restart kills running loops; mark them so the UI offers 'Continue loop' instead of looking busy."""
    for row in store.list_projects():
        if row["status"] in ("requirements", "planning", "testing", "building", "verifying"):
            store.update(row["id"], status="stopped",
                         phase_detail="Interrupted by a server restart. Press Continue loop to resume.")


@app.middleware("http")
async def no_cache(request, call_next):
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except FileNotFoundError:
        raise HTTPException(404, "not found")
    except (RuntimeError, ValueError, PermissionError, models.ModelError) as e:
        raise HTTPException(400, str(e))


def _proj(pid):
    p = _guard(store.load, pid)
    p["running"] = runner.is_running(pid)
    p["activity"] = store.last_activity(pid)
    p["changes"] = changes.all_(pid)
    return p


# --------------------------------------------------------------------------- system
@app.get("/api/health")
def health():
    return {"llm": llm.health(), "github": github.status(), "sandbox": sandbox.info()}


# --------------------------------------------------------------------------- projects
class RepoIn(BaseModel):
    mode: str = "none"  # none | new | clone
    name: str = ""
    url: str = ""
    branch: str = ""
    private: bool = True
    auto_push: bool = True


class ProjectIn(BaseModel):
    name: str
    description: str = ""
    repo: RepoIn = RepoIn()


@app.get("/api/projects")
def projects():
    return store.list_projects(set(chat._running))


@app.post("/api/projects")
def create(body: ProjectIn):
    return _guard(store.create_project, body.name, body.description, body.repo.model_dump())


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    return _proj(pid)


class MetaIn(BaseModel):
    description: str | None = None
    answers: str | None = None
    notes: list[str] | None = None
    auto_push: bool | None = None


@app.put("/api/projects/{pid}/meta")
def meta(pid: str, body: MetaIn):
    p = _guard(store.load, pid)
    for k in ("description", "answers", "notes"):
        if getattr(body, k) is not None:
            p[k] = getattr(body, k)
    if body.auto_push is not None:
        p["repo"]["auto_push"] = body.auto_push
    store.save(p)
    store.git_commit(pid, "update project settings")
    return _proj(pid)


class ReqsIn(BaseModel):
    requirements: list[dict]


def _queued(pid: str, target: str, items: list[dict]) -> dict:
    """While the loop runs, edits wait for the next iteration boundary; the reply shows them as queued."""
    _guard(changes.queue_edit, pid, target, items)
    return {**_proj(pid), target: items, "queued": target}


@app.put("/api/projects/{pid}/requirements")
def put_reqs(pid: str, body: ReqsIn):
    if runner.is_running(pid):
        return _queued(pid, "requirements", body.requirements)
    _guard(requirements.set_requirements, pid, body.requirements)
    store.git_commit(pid, "edit requirements")
    return _proj(pid)


@app.post("/api/projects/{pid}/draft-requirements")
def draft(pid: str):
    _guard(actions.draft_requirements, pid)
    return {"ok": True}


class StoriesIn(BaseModel):
    stories: list[dict]


@app.put("/api/projects/{pid}/stories")
def put_stories(pid: str, body: StoriesIn):
    if runner.is_running(pid):
        return _queued(pid, "stories", body.stories)
    _guard(requirements.set_stories, pid, body.stories)
    store.git_commit(pid, "edit user stories")
    return _proj(pid)


@app.post("/api/projects/{pid}/sprints/{sid}/skip")
def skip_sprint(pid: str, sid: str):
    return _guard(actions.skip_sprint, pid, sid)


class ChangeIn(BaseModel):
    text: str


@app.post("/api/projects/{pid}/changes")
def request_change(pid: str, body: ChangeIn):
    """A change for the next iteration. While the loop runs it is applied at the next boundary; otherwise when the
    loop starts."""
    _guard(changes.request, pid, body.text)
    return _proj(pid)


@app.post("/api/projects/{pid}/changes/{cid}/cancel")
def cancel_change(pid: str, cid: str):
    _guard(changes.cancel, pid, cid)
    return _proj(pid)


@app.post("/api/projects/{pid}/environment")
def reconfigure_environment(pid: str):
    _guard(actions.reconfigure_environment, pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/sprints/{sid}/reopen")
def reopen_sprint(pid: str, sid: str):
    return _guard(actions.reopen_sprint, pid, sid)


@app.post("/api/projects/{pid}/refine-requirements")
def refine(pid: str):
    _guard(actions.refine_requirements, pid)
    return {"ok": True}


@app.put("/api/projects/{pid}/concept")
def put_concept(pid: str, body: dict):
    store.update(pid, concept=concept.normalize_concept(body))
    store.git_commit(pid, "edit product concept")
    return store.load(pid)


class TicketIn(BaseModel):
    title: str
    type: str = "task"
    description: str = ""
    parent: str = ""
    sprint: str = ""


class TicketEditIn(BaseModel):
    title: str | None = None
    type: str | None = None
    description: str | None = None
    acceptance: list[str] | None = None


class ParentIn(BaseModel):
    parent: str = ""


class LinkIn(BaseModel):
    type: str
    ticket: str


class CommentIn(BaseModel):
    text: str


@app.post("/api/projects/{pid}/tickets")
def add_ticket(pid: str, body: TicketIn):
    _guard(board.add_ticket, pid, body.title, body.type, body.description, body.parent, body.sprint)
    return _proj(pid)


@app.patch("/api/projects/{pid}/tickets/{tid}")
def edit_ticket(pid: str, tid: str, body: TicketEditIn):
    _guard(board.edit_ticket, pid, tid, body.title, body.description, body.acceptance, body.type)
    return _proj(pid)


@app.put("/api/projects/{pid}/tickets/{tid}/parent")
def set_ticket_parent(pid: str, tid: str, body: ParentIn):
    _guard(board.set_parent, pid, tid, body.parent)
    return _proj(pid)


@app.post("/api/projects/{pid}/tickets/{tid}/links")
def link_ticket(pid: str, tid: str, body: LinkIn):
    _guard(board.link, pid, tid, body.type, body.ticket)
    return _proj(pid)


@app.post("/api/projects/{pid}/tickets/{tid}/links/remove")
def unlink_ticket(pid: str, tid: str, body: LinkIn):
    _guard(board.unlink, pid, tid, body.type, body.ticket)
    return _proj(pid)


class WorkIn(BaseModel):
    note: str = ""


@app.post("/api/projects/{pid}/tickets/{tid}/work")
def give_ticket_to_worker(pid: str, tid: str, body: WorkIn):
    _guard(actions.give_to_worker, pid, tid, body.note)
    return _proj(pid)


@app.post("/api/projects/{pid}/tickets/{tid}/comments")
def comment_ticket(pid: str, tid: str, body: CommentIn):
    _guard(board.comment, pid, tid, body.text)
    return _proj(pid)


class AnswerIn(BaseModel):
    answer: str


@app.post("/api/projects/{pid}/clarifications/{cid}")
def answer_clarification(pid: str, cid: str, body: AnswerIn):
    return _guard(actions.answer_clarification, pid, cid, body.answer)


class DecisionIn(BaseModel):
    approve: bool
    feedback: str = ""


@app.post("/api/projects/{pid}/approval")
def approval(pid: str, body: DecisionIn):
    return _guard(actions.resolve_approval, pid, body.approve, body.feedback)


@app.post("/api/projects/{pid}/build")
def build(pid: str):
    _guard(pipeline.start_build, pid)
    return {"ok": True}


class ImplementationIn(BaseModel):
    session: str | None = None  # the requirements chat the user started it from


@app.post("/api/projects/{pid}/implementation")
def start_implementation(pid: str, body: ImplementationIn):
    """Start the build loop and open the Implementation conversation that reports on it."""
    return _guard(implementation.start, pid, body.session)


@app.get("/api/projects/{pid}/screenshots/{name}")
def screenshot(pid: str, name: str):
    return FileResponse(_guard(screenshots.path, pid, name), media_type="image/png")


@app.post("/api/projects/{pid}/stop")
def stop(pid: str):
    runner.stop(pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/replan")
def replan(pid: str):
    _guard(actions.replan, pid)
    return _proj(pid)


@app.get("/api/projects/{pid}/events")
def events(pid: str, offset: int = 0):
    evs, off = _guard(store.read_events, pid, offset)
    return {"events": evs[-500:], "offset": off}


@app.get("/api/projects/{pid}/usage")
def get_usage(pid: str):
    return usage.summary(pid)


# --------------------------------------------------------------------------- sandbox
@app.get("/api/projects/{pid}/sandbox")
def sandbox_status(pid: str):
    _guard(store.load, pid)
    return sandbox.status(pid)


@app.post("/api/projects/{pid}/sandbox/{action}")
def sandbox_action(pid: str, action: str):
    _guard(store.load, pid)
    if runner.is_running(pid):
        raise HTTPException(400, "stop the build loop first")
    if action == "reset":
        _guard(sandbox.reset, pid)
    elif action == "stop":
        _guard(sandbox.stop, pid)
    elif action == "start":
        _guard(sandbox.ensure, pid)
    else:
        raise HTTPException(404, "unknown action")
    return sandbox.status(pid)


@app.get("/api/projects/{pid}/sandbox/screenshot")
def sandbox_screenshot(pid: str, q: int = 70):
    _guard(store.load, pid)
    try:
        img = sandbox.screenshot(pid, max(20, min(q, 95)))
    except sandbox.SandboxError as e:
        raise HTTPException(409, str(e))
    return Response(img, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


def _app_defaults(p: dict) -> dict:
    """What Start app runs unless the user changed it: setup + run.start (web/GUI), or setup + run.smoke (CLI)."""
    plan = p.get("plan") or {}
    run = plan.get("run") or {}
    start = run.get("start") or run.get("smoke") or ""
    setup = plan.get("setup_command") or ""
    web = bool(run.get("start"))
    return {"command": f"{setup} && {start}" if setup and start else start,
            "url": screenshots.guess_url(run) if web else "", "ready": (run.get("ready") or "") if web else ""}


def _app_config(p: dict) -> dict:
    d, o = _app_defaults(p), p.get("app_run") or {}
    url = o.get("url", d["url"])
    return {"command": o.get("command") or d["command"], "url": url,
            "ready": d["ready"] if url == d["url"] else "",  # a custom URL is polled directly
            "defaults": d, "custom": bool(o)}


@app.get("/api/projects/{pid}/app")
def app_info(pid: str):
    p = _guard(store.load, pid)
    return {**_app_config(p), "running": sandbox.app_running(pid)}


class AppIn(BaseModel):
    command: str | None = None  # None = keep; the plan's default value = forget the override
    url: str | None = None


@app.post("/api/projects/{pid}/app/start")
def app_start(pid: str, body: AppIn):
    p = _guard(store.load, pid)
    if not sandbox.enabled():
        raise HTTPException(400, "Start app needs per-project sandboxes (Settings → Sandbox)")
    if runner.is_running(pid):
        raise HTTPException(400, "stop the build loop first: it starts the app itself to verify it")
    o, d = dict(p.get("app_run") or {}), _app_defaults(p)
    for k in ("command", "url"):
        v = getattr(body, k)
        if v is None:
            continue
        v = v.strip()
        if v == d[k] or (k == "command" and not v):
            o.pop(k, None)
        else:
            o[k] = v
    if o != (p.get("app_run") or {}):
        p = store.update(pid, app_run=o)
    cfg = _app_config(p)
    if not cfg["command"]:
        raise HTTPException(400, "no start command: the plan has no run.start / run.smoke yet, enter one")
    try:
        sandbox.app_start(pid, cfg["command"], cfg["url"], cfg["ready"])
    except sandbox.SandboxError as e:
        raise HTTPException(409, str(e))
    store.emit(pid, "info", f"App started on the sandbox desktop: {cfg['command']}")
    return {**cfg, "running": True}


@app.post("/api/projects/{pid}/app/stop")
def app_stop(pid: str):
    _guard(store.load, pid)
    sandbox.app_stop(pid)
    return {"running": False}


@app.websocket("/api/projects/{pid}/sandbox/vnc")
async def sandbox_vnc(ws: WebSocket, pid: str):
    """noVNC <-> the sandbox's VNC server. Bytes are relayed unchanged in both directions."""
    try:
        store.load(pid)
        stream = await run_in_threadpool(sandbox.VncStream, pid)
    except Exception:  # noqa: BLE001
        await ws.close(code=1011)
        return
    await ws.accept(subprotocol="binary" if "binary" in ws.scope.get("subprotocols", []) else None)
    loop = asyncio.get_running_loop()

    async def to_browser():
        while data := await loop.run_in_executor(None, stream.read):
            await ws.send_bytes(data)

    async def to_vnc():
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                return
            data = msg.get("bytes") or (msg.get("text") or "").encode()
            if data:
                await loop.run_in_executor(None, stream.write, data)

    tasks = [asyncio.create_task(to_browser()), asyncio.create_task(to_vnc())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        stream.close()
        for t in tasks:
            t.cancel()
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass


@app.get("/desktop/{pid}")
def desktop(pid: str):
    """Shareable link to the project's live sandbox desktop (noVNC, full screen)."""
    _guard(store.load, pid)
    if not (NOVNC_DIR / "vnc.html").exists():
        raise HTTPException(404, f"noVNC is not installed ({NOVNC_DIR}); rebuild the Loopsmith image")
    return RedirectResponse(f"/novnc/vnc.html?path=api/projects/{pid}/sandbox/vnc&autoconnect=true"
                            f"&reconnect=true&resize=remote&show_dot=true")


# --------------------------------------------------------------------------- files
@app.get("/api/projects/{pid}/tree")
def tree(pid: str):
    notes.migrate(pid)  # older projects: notes move into the code, where this listing shows them
    ws = store.workspace(pid)
    out = []
    for f in sorted(ws.rglob("*")):
        rel = f.relative_to(ws)
        if any(part in IGNORE_DIRS for part in rel.parts) or not f.is_file():
            continue
        out.append(str(rel).replace("\\", "/"))
        if len(out) > 3000:
            break
    return out


@app.get("/api/projects/{pid}/file")
def file(pid: str, path: str):
    ws = store.workspace(pid).resolve()
    f = (ws / path).resolve()
    if ws not in f.parents or not f.is_file():
        raise HTTPException(404, "not found")
    if f.stat().st_size > 2_000_000:
        return {"path": path, "content": "(file too large to display)"}
    return {"path": path, "content": f.read_text(errors="replace")}


# --------------------------------------------------------------------------- notes (docs/notes/*.md, see notes.py)
class KnowledgeIn(BaseModel):
    content: str


@app.get("/api/projects/{pid}/knowledge")
def knowledge(pid: str):
    return notes.list_(pid)


@app.get("/api/projects/{pid}/knowledge/{name}")
def get_knowledge(pid: str, name: str):
    return {"name": name, "content": _guard(notes.read, pid, name)}


@app.put("/api/projects/{pid}/knowledge/{name}")
def put_knowledge(pid: str, name: str, body: KnowledgeIn):
    return {"name": notes.write(pid, name, body.content)}


@app.delete("/api/projects/{pid}/knowledge/{name}")
def del_knowledge(pid: str, name: str):
    notes.delete(pid, name)
    return {"ok": True}


# --------------------------------------------------------------------------- sessions
class SessionIn(BaseModel):
    mode: str = "requirements"
    title: str = ""


class MessageIn(BaseModel):
    text: str


@app.get("/api/projects/{pid}/sessions")
def sessions(pid: str):
    return store.list_sessions(pid, set(chat._running))


@app.post("/api/projects/{pid}/sessions")
def new_session(pid: str, body: SessionIn):
    if body.mode not in chat.MODES:
        raise HTTPException(400, f"mode must be one of {chat.MODES}")
    return store.create_session(pid, body.mode, body.title)


@app.get("/api/projects/{pid}/sessions/{sid}")
def get_session(pid: str, sid: str):
    s = _guard(store.load_session, pid, sid)
    s["busy"] = sid in chat._running
    s["status"] = store.session_status(s, s["busy"])
    return s


class SessionPatch(BaseModel):
    status: str | None = None  # "done" | "open"
    title: str | None = None


@app.patch("/api/projects/{pid}/sessions/{sid}")
def patch_session(pid: str, sid: str, body: SessionPatch):
    if body.status not in (None, "done", "open"):
        raise HTTPException(400, "status must be done or open")
    closed = None if body.status is None else body.status == "done"
    s = _guard(store.set_session, pid, sid, closed, body.title)
    return {"status": store.session_status(s, sid in chat._running)}


@app.post("/api/projects/{pid}/sessions/{sid}/message")
def message(pid: str, sid: str, body: MessageIn):
    _guard(chat.send, pid, sid, body.text)
    return {"ok": True}


@app.post("/api/projects/{pid}/sessions/{sid}/stop")
def stop_session(pid: str, sid: str):
    chat.stop(sid)
    return {"ok": True}


@app.delete("/api/projects/{pid}/sessions/{sid}")
def delete_session(pid: str, sid: str):
    store.delete_session(pid, sid)
    return {"ok": True}


# --------------------------------------------------------------------------- mockups
class MarkupsIn(BaseModel):
    markups: list[dict]


class MockupMessageIn(BaseModel):
    text: str = ""


def _mockup(pid: str, name: str) -> dict:
    mk = _guard(mockups.get, pid, name)
    s = chat.find_mockup_session(pid, mk["name"])
    return {**mk, "session": s["id"] if s else None}


@app.get("/api/projects/{pid}/mockups")
def list_mockups(pid: str):
    return mockups.list_(pid)


@app.get("/api/projects/{pid}/mockups/{name}")
def get_mockup(pid: str, name: str):
    return _mockup(pid, name)


@app.get("/api/projects/{pid}/mockups/{name}/versions")
def mockup_versions(pid: str, name: str):
    return mockups.versions(pid, name)


@app.get("/api/projects/{pid}/mockups/{name}/versions/{ref}")
def mockup_version(pid: str, name: str, ref: str):
    return {"ref": ref, "html": _guard(mockups.version_html, pid, name, ref)}


@app.put("/api/projects/{pid}/mockups/{name}/markups")
def put_markups(pid: str, name: str, body: MarkupsIn):
    _guard(mockups.set_markups, pid, name, body.markups)
    return _mockup(pid, name)


@app.post("/api/projects/{pid}/mockups/new")
def new_mockup(pid: str, body: MockupMessageIn):
    """Start a mockup conversation with the user's description of the screen."""
    if not body.text.strip():
        raise HTTPException(400, "describe the screen you want")
    s = store.create_session(pid, "mockup", "New mockup: " + body.text.strip()[:50])
    _guard(chat.send, pid, s["id"], body.text.strip())
    return {"session": s["id"]}


@app.post("/api/projects/{pid}/mockups/{name}/revise")
def revise_mockup(pid: str, name: str, body: MockupMessageIn):
    """Send the open markups (and an optional message) to the mockup agent."""
    text = _guard(mockups.revision_request, pid, name, body.text)
    s = chat.mockup_session(pid, mockups.name_of(name))
    _guard(chat.send, pid, s["id"], text)
    return {"session": s["id"]}


@app.post("/api/projects/{pid}/mockups/{name}/build")
def build_mockup(pid: str, name: str):
    """Queue a change request that asks the build loop to implement the screen as designed."""
    _guard(changes.request, pid, _guard(mockups.build_request, pid, name))
    return _proj(pid)


@app.delete("/api/projects/{pid}/mockups/{name}")
def delete_mockup(pid: str, name: str):
    mockups.delete(pid, name)
    return {"ok": True}


# --------------------------------------------------------------------------- git / github
@app.get("/api/projects/{pid}/git")
def git_info(pid: str):
    p = store.load(pid)
    return {"repo": p["repo"], "log": store.git_log(pid)}


@app.get("/api/projects/{pid}/git/branches")
def git_branches(pid: str):
    return _guard(gitview.branches, store.workspace(pid))


@app.get("/api/projects/{pid}/git/log")
def git_branch_log(pid: str, ref: str, n: int = 200, path: str = ""):
    return _guard(gitview.log, store.workspace(pid), ref, n, path)


@app.get("/api/projects/{pid}/git/commit/{ref}")
def git_commit_diff(pid: str, ref: str):
    return _guard(gitview.commit, store.workspace(pid), ref)


@app.post("/api/projects/{pid}/git/push")
def git_push(pid: str):
    """Push to the project's remote; a GitHub repo that no longer exists is created again first."""
    p = store.load(pid)
    if not p["repo"].get("url"):
        raise HTTPException(400, "project has no remote repository: publish it to GitHub first")
    store.git_commit(pid, "manual save", push=False)
    code, out, _ = _guard(github.push_or_create, store.workspace(pid), p["repo"]["url"], p["repo"]["branch"],
                          True, p.get("description", ""))
    return {"ok": code == 0, "output": out[-2000:]}


class PublishIn(BaseModel):
    name: str = ""  # repo name without the loopsmith- prefix; empty = project name
    private: bool = True


@app.post("/api/projects/{pid}/git/publish")
def git_publish(pid: str, body: PublishIn):
    """Give a local project a GitHub remote: reuse loopsmith-<name> if it exists, else create it; then push."""
    p = store.load(pid)
    if p["repo"].get("url"):
        raise HTTPException(400, "project already has a remote repository")
    url, created = _guard(github.ensure_repo, body.name.strip() or p["name"], body.private, p.get("description", ""))
    ws = store.workspace(pid)
    github.set_remote(ws, url)
    p["repo"].update(mode="new", url=url)
    store.save(p)
    store.git_commit(pid, "connect GitHub repository", push=False)
    code, out = github.push(ws, p["repo"]["branch"])
    note = f"{'Created' if created else 'Using existing'} {url}\n"
    return {"ok": code == 0, "created": created, "repo_url": url, "output": (note + out)[-2000:]}


@app.post("/api/projects/{pid}/git/pull")
def git_pull(pid: str):
    p = store.load(pid)
    if not p["repo"].get("url"):
        raise HTTPException(400, "project has no remote repository")
    if runner.is_running(pid):
        raise HTTPException(400, "stop the build loop first")
    store.git_commit(pid, "save before pull", push=False)
    code, out = github.pull(store.workspace(pid), p["repo"]["branch"])
    return {"ok": code == 0, "output": out[-2000:]}


@app.post("/api/projects/{pid}/git/pr")
def git_pr(pid: str):
    p = store.load(pid)
    repo = p["repo"]
    if not repo.get("url") or repo["branch"] == repo.get("base"):
        raise HTTPException(400, "PRs need a cloned repo with a working branch")
    store.git_commit(pid, "save before PR", push=False)
    code, out = github.push(store.workspace(pid), repo["branch"])
    if code != 0:
        raise HTTPException(400, f"push failed: {out[-500:]}")
    body = (store.lsdir(pid) / "REPORT.md").read_text() if (store.lsdir(pid) / "REPORT.md").exists() else ""
    url = _guard(github.open_pr, repo["url"], repo["branch"], repo["base"], f"Loopsmith: {p['name']}", body)
    return {"url": url}


# --------------------------------------------------------------------------- settings
@app.get("/api/settings")
def get_settings():
    return config.public()


@app.get("/api/settings/sections")
def get_setting_sections():
    return [{"name": n, "description": d, "groups": g} for n, (d, g) in config.SECTIONS.items()]


@app.put("/api/settings")
def put_settings(body: dict):
    for key in body.pop("_reset", None) or []:
        if key in config.FIELDS:
            config.reset(key)
    _guard(config.update, body)
    return config.public()


# --------------------------------------------------------------------------- development guidance
@app.get("/api/guidance/presets")
def guidance_presets():
    from .core.guidance_defaults import STRUCTURE_PRESETS
    return STRUCTURE_PRESETS


@app.get("/api/projects/{pid}/guidance")
def get_guidance(pid: str):
    p = _guard(store.load, pid)
    fields = [f for f in config.public() if f["key"] in config.GUIDANCE_KEYS]
    eff, src = guidance.effective(p), guidance.sources(p)
    for f in fields:
        f.update(effective=eff[f["key"]], source=src[f["key"]], inherited=config.value(f["key"]))
    return {"fields": fields, "overrides": p.get("guidance") or {}, "preset": guidance.preset_name(p, eff),
            "rules": guidance.rules_text(p, eff), "rule_errors": guidance.rules(p, eff).errors}


@app.put("/api/projects/{pid}/guidance")
def put_guidance(pid: str, body: dict):
    """{KEY: value} sets a project override; {KEY: null} inherits the global setting again."""
    if runner.is_running(pid):
        raise HTTPException(400, "stop the running loop before changing guidance")
    p = _guard(store.load, pid)
    _guard(guidance.set_overrides, p, body)
    store.save(p)
    store.git_commit(pid, "guidance: update project overrides")
    return get_guidance(pid)


@app.get("/api/projects/{pid}/quality")
def get_quality(pid: str):
    f = store.project_dir(pid) / "quality.json"
    p = _guard(store.load, pid)
    data = json.loads(f.read_text()) if f.exists() else None
    return {"analysis": data, "gates": p.get("gates") or {},
            "baseline": quality.load_baseline(store.lsdir(pid)) is not None}


@app.post("/api/projects/{pid}/quality/run")
def run_quality(pid: str):
    """Static analysis now, outside the loop (coverage comes from the last verification round)."""
    if runner.is_running(pid):
        raise HTTPException(400, "the loop is running; it analyses every round")
    p = _guard(store.load, pid)
    tests = (p.get("gates") or {}).get("tests")
    data = _guard(quality.analyze, store.workspace(pid), store.lsdir(pid), p, tests)
    _store_analysis(pid, data)
    return get_quality(pid)


def _store_analysis(pid: str, data: dict) -> None:
    """Keep the full findings on disk and the gate summary on the project, so every view shows the same result."""
    (store.project_dir(pid) / "quality.json").write_text(json.dumps(data))
    p = store.load(pid)
    p["gates"] = {**(p.get("gates") or {}), "structure": verify.slim(data["structure"]),
                  "quality": verify.slim(data["quality"])}
    store.save(p)


@app.post("/api/projects/{pid}/quality/baseline")
def quality_baseline(pid: str, body: dict):
    """action=create: accept today's findings as the baseline · action=clear: every finding counts again."""
    if runner.is_running(pid):
        raise HTTPException(400, "stop the running loop first")
    p = _guard(store.load, pid)
    f = store.lsdir(pid) / "quality" / "baseline.json"
    if body.get("action") == "clear":
        f.unlink(missing_ok=True)
    else:
        f.unlink(missing_ok=True)
        data = _guard(quality.analyze, store.workspace(pid), store.lsdir(pid), p,
                      (p.get("gates") or {}).get("tests"), True)
        _store_analysis(pid, data)
    store.git_commit(pid, f"quality: baseline {body.get('action') or 'create'}")
    return get_quality(pid)


@app.get("/api/setup")
def setup_state():
    return {"done": config.setup_done(), "llm": llm.health(), "github": github.status(),
            "model_host": bool(config.MODEL_HOST_URL), "ollama": bool(config.OLLAMA_URL)}


@app.post("/api/setup/done")
def setup_done(body: dict):
    config.mark_setup_done(bool(body.get("done", True)))
    return {"ok": True}


class TestIn(BaseModel):
    kind: str  # llm | host | ollama | github
    values: dict = {}


@app.post("/api/setup/test")
def setup_test(body: TestIn):
    """Test connection values before (or without) saving them."""
    import httpx
    v = body.values
    try:
        if body.kind == "llm":
            base = (v.get("LLM_BASE_URL") or config.LLM_BASE_URL).rstrip("/")
            key = v.get("LLM_API_KEY") or config.LLM_API_KEY
            r = httpx.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"}, timeout=8)
            r.raise_for_status()
            return {"ok": True, "detail": "models: " + ", ".join(m.get("id", "?") for m in r.json().get("data", []))}
        if body.kind == "host":
            base = (v.get("MODEL_HOST_URL") or config.MODEL_HOST_URL).rstrip("/")
            tok = v.get("MODEL_HOST_TOKEN") or config.MODEL_HOST_TOKEN
            r = httpx.get(f"{base}/status", headers={"Authorization": f"Bearer {tok}"}, timeout=10)
            if r.status_code == 401:
                return {"ok": False, "detail": "reached the model host, but the token is wrong"}
            r.raise_for_status()
            st = r.json()
            gpu = st["gpus"][0]["name"] if st.get("gpus") else "no NVIDIA GPU detected"
            return {"ok": True, "detail": f"{st.get('os', '')} · {gpu} · llama.cpp "
                                          f"{'installed' if st.get('llama', {}).get('path') else 'not installed yet'}"}
        if body.kind == "ollama":
            base = (v.get("OLLAMA_URL") or config.OLLAMA_URL).rstrip("/")
            r = httpx.get(f"{base}/api/tags", timeout=8)
            r.raise_for_status()
            return {"ok": True, "detail": f"{len(r.json().get('models', []))} model(s) installed"}
        if body.kind == "github":
            tok = v.get("GITHUB_TOKEN") or config.GITHUB_TOKEN
            r = httpx.get("https://api.github.com/user", timeout=10,
                          headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"})
            if r.status_code != 200:
                return {"ok": False, "detail": f"GitHub said {r.status_code}: check the token"}
            return {"ok": True, "detail": f"signed in as {r.json().get('login')}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": str(e)}
    raise HTTPException(400, "unknown test")


@app.get("/download/model-host/{name}")
def download_model_host(name: str):
    if name not in ("model_host.py", "start-model-host.ps1"):
        raise HTTPException(404, "not found")
    return PlainTextResponse((MODEL_HOST_DIR / name).read_text(), headers={
        "Content-Disposition": f'attachment; filename="{name}"'})


# --------------------------------------------------------------------------- models
@app.api_route("/api/modelhost/{path:path}", methods=["GET", "POST", "DELETE"])
async def modelhost_proxy(path: str, request: Request):
    body = await request.json() if request.method == "POST" and await request.body() else None
    if request.method == "POST" and path == "server/start":
        return _guard(models.host_start, body or {})
    timeout = 120 if path.startswith("hf/") else 60
    return _guard(models.host, request.method, f"/{path}", dict(request.query_params), body, timeout)


class NameIn(BaseModel):
    name: str
    role: str | None = None


@app.get("/api/ollama")
def ollama_status():
    return _guard(models.ollama_status)


@app.post("/api/ollama/pull")
def ollama_pull(body: NameIn):
    return _guard(models.ollama_pull, body.name)


@app.post("/api/ollama/delete")
def ollama_delete(body: NameIn):
    _guard(models.ollama_delete, body.name)
    return {"ok": True}


@app.post("/api/ollama/use")
def ollama_use(body: NameIn):
    return _guard(models.ollama_use, body.name, body.role)


@app.get("/api/models/roles")
def model_roles():
    return {"default": config.LLM_MODEL, "roles": config.role_models()}


class RoleIn(BaseModel):
    role: str
    model: str = ""  # "" = use the default model


@app.put("/api/models/roles")
def set_model_role(body: RoleIn):
    if body.role not in dict(config.ROLES):
        raise HTTPException(400, "unknown role")
    if body.model and config.OLLAMA_URL and "-ctx" not in body.model and ":ctx" not in body.model \
            and config.LLM_BASE_URL.startswith(config.OLLAMA_URL.rstrip("/")):
        return _guard(models.ollama_use, body.model, body.role)  # give it a large context window first
    config.update({body.role: body.model})
    return {"model": body.model, "role": body.role}


class UseIn(BaseModel):
    base_url: str
    model: str


@app.post("/api/models/use")
def use_model(body: UseIn):
    config.update({"LLM_BASE_URL": body.base_url, "LLM_MODEL": body.model})
    return {"ok": True}


# --------------------------------------------------------------------------- debug
@app.get("/api/debug/resources")
def debug_resources():
    return resources.snapshot()


@app.get("/api/debug/cost")
def debug_cost():
    names = {p["id"]: p["name"] for p in store.list_projects()}
    out = usage.overall()
    out["names"] = names
    out["endpoint"] = resources.endpoint()
    return out


@app.get("/api/debug/live")
def debug_live(pid: str = ""):
    """Model calls in flight and the latest finished ones, plus which loops and chats are running."""
    rows = store.list_projects(set(chat._running))
    loops = [{"pid": p["id"], "name": p["name"], "status": p["status"], "iteration": p["iteration"]}
             for p in rows if runner.is_running(p["id"])]
    return {**livecalls.snapshot(pid or None), "loops": loops, "chats": len(chat._running),
            "names": {p["id"]: p["name"] for p in rows}}


@app.get("/api/debug/calls/{cid}")
def debug_call(cid: int, since: int = 0):
    return _guard(livecalls.detail, cid, since)


@app.post("/api/debug/clear")
def debug_clear():
    livecalls.clear()
    return {"ok": True}


# --------------------------------------------------------------------------- UI
app.mount("/static", StaticFiles(directory=STATIC), name="static")
if NOVNC_DIR.is_dir():
    app.mount("/novnc", StaticFiles(directory=NOVNC_DIR), name="novnc")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
