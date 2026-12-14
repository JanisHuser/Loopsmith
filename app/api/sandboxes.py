"""The Sandboxes page: every sandbox of the project and who uses it, the user's demo, and stopping one feature.

  your demo        the user's own checkout and sandbox (app/workspace/demo.py): the app runs there while the loop works
  main workspace   the project's own sandbox (chats, hardening, the loop's own commands); removed when idle
                   shown as its web UI (app/api/webui.py), its desktop or its console
  F<n>             a feature's sandbox on its clone, while the feature is built or its clone is kept
  attack           the exploiter's throwaway copy of the app, without a network (app/workspace/arena.py)
  run gate         a workspace's prod sandbox (QA's run gate), only while it is in use: one per run
Who uses a sandbox comes from the leases agents take (app/workspace/leases.py).
"""
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..core import config, store
from ..loop import runner
from ..workspace import clones, demo, leases, sandbox
from . import webui
from .deps import guard
from .sandbox import _box, app_config

router = APIRouter()


def _containers(pid: str) -> dict[str, str]:
    """Container name -> state, of the project's sandboxes ({} when sandboxes are off or Docker is unreachable)."""
    if not sandbox.enabled():
        return {}
    try:
        return {b["name"]: b["state"] for b in sandbox.boxes(pid)}
    except Exception:  # Docker unreachable: the page still shows the leases
        return {}


def _doing(row: dict, lane: dict | None) -> str:
    """One line: what the sandbox is used for right now, or what happened last."""
    if row["waiting"] and not row["holders"]:
        return f"{row['waiting'][0]} waits for a free sandbox"
    if lane and lane.get("detail"):
        return lane["detail"]
    if row["holders"]:
        last = row["history"][0]["cmd"] if row["history"] else ""
        return f"{row['holders'][0]['label']}: {last}" if last else f"{row['holders'][0]['label']} holds it"
    if row["history"]:
        h = row["history"][0]
        return f"Last: {h['cmd']}" + (f" (exit {h['exit']})" if h["exit"] is not None else "")
    return "Not used yet"


def sandboxes(pid: str) -> dict:
    p = store.load(pid)
    running = runner.is_running(pid)
    lanes = (p.get("lanes") or {}) if running else {}
    features = {f["id"]: f for f in (p.get("plan") or {}).get("features") or []}
    states = _containers(pid)
    custom = (p.get("demo") or {}).get("custom") or {}
    leased = {r["name"]: r for r in leases.snapshot(pid)}
    rows: list[dict] = []

    def add(box: str, prof: str, kind: str, title: str, tag: str) -> None:
        name = sandbox.name(pid, box, prof)
        lease = leased.get(name) or {"holders": [], "waiting": [], "history": [], "last_used": 0}
        lane = lanes.get(box) if kind == "feature" else None
        state = states.get(name) or ("off" if not sandbox.enabled() else "not created")
        row = {"key": f"{box or 'main'}:{prof}", "box": box, "profile": prof, "name": name, "kind": kind,
               "title": title, "tag": tag, "state": state, "holders": lease["holders"], "waiting": lease["waiting"],
               "history": lease["history"], "lane": lane, "branch": (features.get(box) or {}).get("branch", ""),
               "desktop": sandbox.enabled() and state == "running", "stoppable": bool(lane),
               # its web UI: the Browser view
               "url": webui.app_url(p, box) if sandbox.enabled() and kind != "attack" else "",
               "copyable": kind == "main" or (kind == "feature" and clones.exists(pid, box))}
        row["doing"] = _doing(row, lane)
        rows.append(row)

    add(sandbox.DEMO, "dev", "demo", "Your demo", "YOU")
    add("", "dev", "main", "Main workspace", "MAIN")
    for sid, f in features.items():
        name = sandbox.name(pid, sid, "dev")
        if sid in lanes or clones.exists(pid, sid) or name in states or name in leased:
            add(sid, "dev", "feature", f"{sid} · {f.get('goal', '')}", sid)
    for name, r in sorted({**{n: None for n in states}, **leased}.items()):
        if r and sandbox.is_arena(r["box"]):  # shown while it is attacked: the exploiter holds it
            if r["holders"]:
                of = r["box"].removeprefix(sandbox.ARENA).lstrip("-") or "main"
                add(r["box"], r["profile"], "attack", f"Exploiter · attacks {of}", "ATTACK")
        elif name.endswith("-prod") and "-attack" not in name and not any(x["name"] == name for x in rows):
            box = (r or {}).get("box") or next((b for b in ["", *features] if sandbox.name(pid, b, "prod") == name),
                                               "")
            add(box, "prod", "gate", f"Run gate · {box or 'main'}", "GATE")
    return {"enabled": sandbox.enabled(), "problem": sandbox.problem(), "limit": leases.limit(),
            "in_use": leases.in_use(), "running": running, "demo": p.get("demo") or {}, "demo_ready": demo.ready(pid),
            "web_port": int(config.SANDBOX_WEB_PORT or 0), "boxes": rows,
            "app": {**app_config(p), **custom, "running": sandbox.app_running(pid, sandbox.DEMO)},
            "now": round(time.time(), 1), "cpus": config.SANDBOX_CPUS, "memory": config.SANDBOX_MEMORY,
            "idle_minutes": config.SANDBOX_IDLE_MINUTES}


@router.get("/api/projects/{pid}/sandboxes")
def sandboxes_page(pid: str):
    guard(store.load, pid)
    return sandboxes(pid)


class CopyIn(BaseModel):
    source: str = demo.MAIN  # "main" (latest verified) or a feature id (its work in progress)


@router.post("/api/projects/{pid}/sandboxes/demo/copy")
def demo_copy(pid: str, body: CopyIn):
    """Put the latest verified code, or a feature's work in progress, into the user's demo checkout."""
    guard(store.load, pid)
    was = sandbox.app_running(pid, sandbox.DEMO)
    if was:
        demo.stop_app(pid)  # the files change under it
    now = guard(demo.prepare, pid, body.source)
    what = "the latest verified code" if body.source == demo.MAIN else f"{body.source}'s work in progress"
    store.emit(pid, "info", f"Your demo now runs {what} ({now['commit']}: {now['subject'][:80]})"
                            + (": start the app again" if was else ""))
    return sandboxes(pid)


class AppIn(BaseModel):
    command: str = ""
    url: str = ""
    source: str = ""  # "main" or a feature id; empty: what the demo runs now


@router.post("/api/projects/{pid}/sandboxes/demo/app/start")
def demo_app_start(pid: str, body: AppIn):
    """Start the app on a new instance of the user's demo: the code freshly from its source, a new sandbox (the
    previous one is thrown away). The loop may go on meanwhile (its workers use sandboxes of their own)."""
    p = guard(store.load, pid)
    if not sandbox.enabled():
        raise HTTPException(400, "the demo needs per-project sandboxes (Settings → Sandbox)")
    cfg = app_config(p)
    command, url = body.command.strip() or cfg["command"], body.url.strip() or cfg["url"]
    if not command:
        raise HTTPException(400, "no start command: the plan has no run.start / run.smoke yet, enter one")
    try:
        now = guard(demo.start_app, pid, command, url, cfg["ready"] if url == cfg["url"] else "",
                    body.source.strip() or None)
    except sandbox.SandboxError as e:
        raise HTTPException(409, str(e)) from e
    custom = {k: v for k, v in (("command", command), ("url", url)) if v != cfg[k]}  # what Restart starts again
    store.update(pid, demo={**now, "custom": custom})
    store.emit(pid, "info", f"App started on a new demo sandbox ({now['source']} @ {now['commit']}): {command}")
    return sandboxes(pid)


@router.post("/api/projects/{pid}/sandboxes/demo/app/stop")
def demo_app_stop(pid: str):
    """Stop the app and remove the demo's sandbox; the next Start app makes a new one."""
    guard(store.load, pid)
    demo.stop_app(pid)
    return sandboxes(pid)


@router.get("/api/projects/{pid}/sandboxes/console")
def console(pid: str, box: str = "demo"):
    """The console of one sandbox: what the demo's app prints, and the latest commands with their output."""
    guard(store.load, pid)
    b, prof = _box(box)
    app = sandbox.app_output(pid, b) if b == sandbox.DEMO and sandbox.enabled() else ""
    return {"app": app, "commands": leases.transcript(sandbox.name(pid, b, prof))}


class CommandIn(BaseModel):
    command: str


@router.post("/api/projects/{pid}/sandboxes/demo/console")
def console_run(pid: str, body: CommandIn):
    """Run a command the user typed in the demo's console; returns the console."""
    guard(store.load, pid)
    if not body.command.strip():
        raise HTTPException(400, "no command")
    try:
        demo.run_command(pid, body.command)
    except sandbox.SandboxError as e:
        raise HTTPException(409, f"{e}: start the app first") from e
    return console(pid)


@router.post("/api/projects/{pid}/sandboxes/lanes/{sid}/stop")
def lane_stop(pid: str, sid: str):
    """Stop the worker building one feature; the other features go on, and nothing new starts until the user
    continues the loop."""
    guard(store.load, pid)
    if not runner.stop_lane(pid, sid):
        raise HTTPException(400, f"nothing is building {sid} right now")
    store.update(pid, halted=sid)
    store.emit(pid, "phase", f"{sid} stopped by you: the other features go on, nothing new starts until you "
                             f"continue the loop", feature=sid)
    return sandboxes(pid)
