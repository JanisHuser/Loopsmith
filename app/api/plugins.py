"""Plugins of a project: what is installed, switching one on or off, importing from its source, exporting now."""
from fastapi import APIRouter
from pydantic import BaseModel

from ..core import plugins, store
from ..loop import exchange
from .deps import guard

router = APIRouter()


def _public(x: plugins.Loaded, state: dict | None) -> dict:
    out = {"name": x.name, "title": x.name, "description": "", "built_in": x.built_in, "error": x.error,
           "on": state is not None, "lends": x.lends(), "roles": [], "folder": "", "options": []}
    if x.plugin is None:
        return out
    values = plugins.options(x.plugin, (state or {}).get("options") or {})
    return {**out, "title": x.plugin.title or x.name, "description": x.plugin.description, "folder": x.plugin.folder,
            "roles": sorted(guard(x.plugin.agents)),
            "options": [{"key": k, "label": o.label, "help": o.help, "type": o.type, "options": list(o.choices),
                         "value": values[k]} for k, o in x.plugin.options.items()]}


@router.get("/api/projects/{pid}/plugins")
def list_plugins(pid: str):
    on = guard(store.load, pid).get("plugins") or {}
    every = plugins.installed()
    missing = [{"name": n, "title": n, "description": "", "built_in": False, "error": "not installed any more",
                "on": True, "lends": [], "roles": [], "folder": "", "options": []} for n in on if n not in every]
    return [_public(x, on.get(n)) for n, x in every.items()] + missing


class SwitchIn(BaseModel):
    on: bool
    options: dict[str, str | bool] = {}


@router.put("/api/projects/{pid}/plugins/{name}")
def switch(pid: str, name: str, body: SwitchIn):
    guard(store.mutate, pid, lambda p: plugins.switch(p, name, body.on, body.options))
    return list_plugins(pid)


class ImportIn(BaseModel):
    save: bool = False  # False: only say what it would do


@router.post("/api/projects/{pid}/plugins/{name}/import")
def import_from(pid: str, name: str, body: ImportIn):
    return guard(exchange.take, pid, name, body.save)


@router.post("/api/projects/{pid}/plugins/{name}/export")
def export_to(pid: str, name: str):
    return {"files": guard(exchange.give_one, pid, name)}
