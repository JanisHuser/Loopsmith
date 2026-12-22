"""Projects: creating, archiving and deleting them, their tickets, the agents' questions and the build."""
import time

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..chat import implementation, sessions
from ..core import store, usage
from ..domain import metrics, runs
from ..loop import actions, analysis, audit, pipeline, runner
from ..project import board, exploits, headlines
from ..workspace import sandbox, screenshots
from .deps import guard, project

router = APIRouter()


class RepoIn(BaseModel):
    mode: str = "none"  # none | new | clone | fork
    name: str = ""
    url: str = ""
    branch: str = ""
    private: bool = True
    auto_push: bool = True


class ProjectIn(BaseModel):
    name: str
    description: str = ""
    repo: RepoIn = RepoIn()
    exploiter: str = ""  # features | final | off | only (attack an existing repo, build nothing); "": the setting


@router.get("/api/projects")
def projects():
    return store.list_projects(sessions.busy_map(), headlines.of)


@router.post("/api/projects")
def create(body: ProjectIn):
    if body.exploiter == exploits.ONLY:  # refused before anything is cloned
        if not sandbox.enabled():
            raise HTTPException(400, "the exploiter needs sandboxes: it only attacks an app in an isolated one "
                                     "(Settings → Sandbox)")
    elif body.exploiter and body.exploiter not in exploits.MODES:
        raise HTTPException(400, f"unknown exploiter mode {body.exploiter!r}")
    p = guard(store.create_project, body.name, body.description, body.repo.model_dump())
    if body.repo.mode in ("clone", "fork"):  # its requirements are its requirement files
        pipeline.read_files(p["id"])
        p = store.load(p["id"])
    if body.exploiter:
        p = store.update(p["id"], exploiter=body.exploiter)
    if exploits.only(p):  # a project that starts empty says what to add before it is attacked
        guard(audit.created, p["id"])
        return store.load(p["id"])
    if analysis.needed(p):  # existing code is analysed before any other work
        runner.launch(p["id"], analysis.job)
    s = store.create_session(p["id"], "requirements", "What it must do")  # a project starts with its requirements
    if body.description.strip():
        guard(sessions.send, p["id"], s["id"], body.description.strip())
    return p


def _ensure_idle(pid: str) -> None:
    """Archiving or deleting a project while the loop or a chat works on it would leave a job writing into it."""
    guard(store.load, pid)
    if runner.is_running(pid):
        raise HTTPException(400, "a job is running for this project; stop it first")
    if any(s["busy"] for s in store.list_sessions(pid, sessions.busy_map())):
        raise HTTPException(400, "a chat is still answering or queued; stop it first")


class ArchiveIn(BaseModel):
    archived: bool = True


@router.put("/api/projects/{pid}/archived")
def archive(pid: str, body: ArchiveIn):
    if body.archived:
        _ensure_idle(pid)
    guard(store.set_archived, pid, body.archived)
    return project(pid)


@router.delete("/api/projects/{pid}")
def delete(pid: str):
    _ensure_idle(pid)
    if sandbox.enabled():
        try:
            sandbox.reset(pid)  # the project's container goes with it
        except Exception as e:  # docker errors vary; the project is deleted regardless
            store.emit(pid, "error", f"could not remove the sandbox container: {e}")
    guard(store.delete_project, pid)
    return {"ok": True}


@router.post("/api/projects/{pid}/analysis")
def analyse(pid: str):
    guard(actions.analyse_codebase, pid)
    return {"ok": True}


@router.get("/api/projects/{pid}")
def get_project(pid: str):
    return project(pid)


class ExploiterIn(BaseModel):
    mode: str = ""


@router.put("/api/projects/{pid}/exploiter")
def set_exploiter(pid: str, body: ExploiterIn):
    """When this project's app is attacked, or that it is only attacked and not built."""
    guard(store.load, pid)
    guard(actions.set_exploiter, pid, body.mode)
    return project(pid)


class MetaIn(BaseModel):
    description: str | None = None
    notes: list[str] | None = None
    auto_push: bool | None = None


@router.put("/api/projects/{pid}/meta")
def meta(pid: str, body: MetaIn):
    p = guard(store.load, pid)
    for k in ("description", "notes"):
        if getattr(body, k) is not None:
            p[k] = getattr(body, k)
    if body.auto_push is not None:
        p["repo"]["auto_push"] = body.auto_push
    store.save(p)
    store.git_commit(pid, "update project settings")
    return project(pid)


@router.post("/api/projects/{pid}/features/{sid}/skip")
def skip_feature(pid: str, sid: str):
    return guard(actions.skip_feature, pid, sid)


@router.post("/api/projects/{pid}/environment")
def reconfigure_environment(pid: str):
    guard(actions.reconfigure_environment, pid)
    return {"ok": True}


class ReopenIn(BaseModel):
    remark: str = ""


@router.post("/api/projects/{pid}/features/{sid}/reopen")
def reopen_feature(pid: str, sid: str, body: ReopenIn):
    return guard(actions.reopen_feature, pid, sid, body.remark)


class TicketIn(BaseModel):
    title: str
    type: str = "task"
    description: str = ""
    feature: str = ""


class TicketEditIn(BaseModel):
    title: str | None = None
    description: str | None = None
    acceptance: list[str] | None = None
    priority: str | None = None


class CommentIn(BaseModel):
    text: str


@router.post("/api/projects/{pid}/tickets")
def add_ticket(pid: str, body: TicketIn):
    guard(board.add_ticket, pid, body.title, body.type, body.description, body.feature)
    return project(pid)


@router.patch("/api/projects/{pid}/tickets/{tid}")
def edit_ticket(pid: str, tid: str, body: TicketEditIn):
    guard(board.edit_ticket, pid, tid, body.title, body.description, body.acceptance, body.priority)
    return project(pid)


class WorkIn(BaseModel):
    note: str = ""


@router.post("/api/projects/{pid}/tickets/{tid}/work")
def give_ticket_to_worker(pid: str, tid: str, body: WorkIn):
    guard(actions.give_to_worker, pid, tid, body.note)
    return project(pid)


@router.post("/api/projects/{pid}/tickets/{tid}/comments")
def comment_ticket(pid: str, tid: str, body: CommentIn):
    guard(board.comment, pid, tid, body.text)
    return project(pid)


class AnswerIn(BaseModel):
    answer: str


@router.post("/api/projects/{pid}/clarifications/{cid}")
def answer_clarification(pid: str, cid: str, body: AnswerIn):
    return guard(actions.answer_clarification, pid, cid, body.answer)


@router.post("/api/projects/{pid}/build")
def build(pid: str):
    guard(pipeline.start_build, pid)
    return {"ok": True}


@router.post("/api/projects/{pid}/implementation")
def start_implementation(pid: str):
    """Queue the build loop and open the Implementation chat that reports on it."""
    return guard(implementation.start, pid)


@router.get("/api/projects/{pid}/screenshots/{name}")
def screenshot(pid: str, name: str):
    return FileResponse(guard(screenshots.path, pid, name), media_type="image/png")


@router.post("/api/projects/{pid}/stop")
def stop(pid: str):
    runner.stop(pid)
    return {"ok": True}


@router.post("/api/projects/{pid}/replan")
def replan(pid: str):
    guard(actions.replan, pid)
    return project(pid)


@router.get("/api/projects/{pid}/events")
def events(pid: str, offset: int = 0, limit: int = 0):
    """Everything since `offset` (its last 500, for the UI); with `limit`, the next `limit` events from `offset` on and
    the offset after them, to read the whole log page by page."""
    if limit > 0:
        evs, off = guard(store.read_events_page, pid, offset, min(limit, 5000))
        return {"events": evs, "offset": off}
    evs, off = guard(store.read_events, pid, offset)
    return {"events": evs[-500:], "offset": off}


@router.get("/api/projects/{pid}/usage")
def get_usage(pid: str):
    return usage.summary(pid)


@router.get("/api/projects/{pid}/metrics")
def get_metrics(pid: str, since: float | None = None, until: float | None = None):
    """Runs per role group and per ticket: calls, tokens, time, outcomes, refused finishes (app/domain/metrics.py).
    With since and/or until (epoch seconds): that stretch of time alone, with what came of the tickets in it
    (metrics.window), to set the stretch before a harness change against the one after."""
    p = guard(store.load, pid)
    if since is None and until is None:
        return metrics.summary(p)
    return metrics.window(p, runs.read(pid), since or 0.0, until if until is not None else time.time())


@router.post("/api/projects/{pid}/usage/reset")
def reset_usage(pid: str):
    """Start the project's statistics from zero (the Usage page's Reset)."""
    guard(store.load, pid)
    usage.reset(pid)
    store.emit(pid, "info", "usage statistics reset")
    return usage.summary(pid)
