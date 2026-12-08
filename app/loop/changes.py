"""Changes while the loop runs: a queue that the orchestrator applies at the next iteration boundary.

Two kinds of entries, kept in data/projects/<id>/pending.json (not in project.json, which the running pipeline
saves all the time, so nothing the user queues can be overwritten):
  request  free text ("also support sin and cos"); the Realist folds it into the stories and requirements
  edit     the user's edited list of stories or requirements, saved through the normal paths
apply() runs at the start of every feature, every QA round and every hardening iteration (and when a run starts).
Requirements that do not change keep their acceptance tests; new work gets tests and a feature of its own.
"""
import json
import threading
import time
from typing import Any

from ..project import lifecycle
from ..core import store

_lock = threading.Lock()


def _file(pid: str):
    return store.project_dir(pid) / "pending.json"


def all_(pid: str) -> list[dict]:
    f = _file(pid)
    return json.loads(f.read_text()) if f.exists() else []


def _write(pid: str, items: list[dict]) -> None:
    _file(pid).write_text(json.dumps(items, indent=1))


def pending(pid: str) -> list[dict]:
    return [c for c in all_(pid) if c["status"] == "pending"]


def _add(pid: str, entry: dict) -> dict:
    with _lock:
        items = all_(pid)
        entry = {"id": f"CR-{len(items) + 1}", "status": "pending", "created": round(time.time(), 1),
                 "applied": None, "note": "", **entry}
        items.append(entry)
        _write(pid, items)
    return entry


def request(pid: str, text: str) -> dict:
    text = text.strip()
    if not text:
        raise ValueError("the change request is empty")
    return _add(pid, {"kind": "request", "text": text[:4000]})


def queue_edit(pid: str, target: str, items: list[dict]) -> dict:
    """target: 'stories' or 'requirements'. A newer queued edit of the same list replaces the older one."""
    if target not in ("stories", "requirements"):
        raise ValueError(f"unknown target {target!r}")
    with _lock:
        queued = all_(pid)
        for c in queued:
            if c["status"] == "pending" and c["kind"] == "edit" and c["target"] == target:
                c.update(status="replaced", note="a newer edit replaced it")
        _write(pid, queued)
    return _add(pid, {"kind": "edit", "target": target, "items": items,
                      "text": f"edited {target} ({len(items)} items)"})


def cancel(pid: str, cid: str) -> None:
    with _lock:
        items = all_(pid)
        c = next((x for x in items if x["id"] == cid), None)
        if c is None:
            raise KeyError(cid)
        if c["status"] != "pending":
            raise RuntimeError(f"{cid} is already {c['status']}")
        c.update(status="cancelled", note="cancelled by the user")
        _write(pid, items)


def _mark(pid: str, ids: list[str], status: str, note: str) -> None:
    with _lock:
        items = all_(pid)
        for c in items:
            if c["id"] in ids:
                c.update(status=status, applied=round(time.time(), 1), note=note[:500])
        _write(pid, items)


def apply(pid: str, where: str) -> list[str]:
    """Apply everything queued (called by the orchestrator between iterations). Returns the applied ids."""
    from ..project import requirements
    from . import discovery
    todo = pending(pid)
    if not todo:
        return []
    done: list[str] = []
    for c in [c for c in todo if c["kind"] == "edit"]:
        try:
            (requirements.set_stories if c["target"] == "stories" else requirements.set_requirements)(pid, c["items"])
            _mark(pid, [c["id"]], "applied", f"applied {where}")
            done.append(c["id"])
        except Exception as e:  # a bad edit must not stop the run
            _mark(pid, [c["id"]], "failed", str(e))
    texts: list[Any] = [c for c in todo if c["kind"] == "request"]
    if texts:
        try:
            summary = discovery.apply_changes(pid, [c["text"] for c in texts])
            _mark(pid, [c["id"] for c in texts], "applied", f"{where}: {summary}")
            done += [c["id"] for c in texts]
        except Exception as e:  # nor a failed Realist call
            _mark(pid, [c["id"] for c in texts], "failed", str(e))
    if done:
        p = store.load(pid)
        lifecycle.log(p, "decision", f"Applied change(s) {', '.join(done)} {where}", "orchestrator")
        store.save(p)
        store.emit(pid, "change", f"Applied {', '.join(done)} {where}")
    return done
