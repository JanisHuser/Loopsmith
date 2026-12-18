"""Models: the GPU model host, Ollama and the model per agent role."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..core import config, models, swap, workers
from .deps import guard

router = APIRouter()


@router.api_route("/api/modelhost/{path:path}", methods=["GET", "POST", "DELETE"])
async def modelhost_proxy(path: str, request: Request):
    body = await request.json() if request.method == "POST" and await request.body() else None
    if request.method == "POST" and path == "server/start":
        return guard(models.host_start, body or {})
    timeout = 120 if path.startswith("hf/") else 60
    return guard(models.host, request.method, f"/{path}", dict(request.query_params), body, timeout)


class NameIn(BaseModel):
    name: str
    role: str | None = None


@router.get("/api/ollama")
def ollama_status():
    return guard(models.ollama_status)


@router.post("/api/ollama/pull")
def ollama_pull(body: NameIn):
    return guard(models.ollama_pull, body.name)


@router.post("/api/ollama/delete")
def ollama_delete(body: NameIn):
    guard(models.ollama_delete, body.name)
    return {"ok": True}


@router.post("/api/ollama/use")
def ollama_use(body: NameIn):
    return guard(models.ollama_use, body.name, body.role)


@router.get("/api/models/servers")
def model_servers():
    """Every model server a call can go to (LLM_BASE_URL + LLM_WORKERS), checked live, the setting's error, and the
    role groups whose model no server runs (unserved), and with one model at a time the model whose turn it is
    (swap)."""
    servers = workers.probe()
    available = {s["url"]: s["available"] for s in servers if s.get("ok")}
    return {"servers": servers, "error": workers.status()["error"],
            "unserved": workers.unserved(workers.GROUPS, available), "swap": swap.state()}


@router.get("/api/models/roles")
def model_roles():
    return {"default": config.LLM_MODEL, "roles": config.role_models()}


class RoleIn(BaseModel):
    role: str
    model: str = ""  # "" = use the default model


@router.put("/api/models/roles")
def set_model_role(body: RoleIn):
    if body.role not in dict(config.ROLES):
        raise HTTPException(400, "unknown role")
    if body.model and config.OLLAMA_URL and "-ctx" not in body.model and ":ctx" not in body.model \
            and config.LLM_BASE_URL.startswith(config.OLLAMA_URL.rstrip("/")):
        return guard(models.ollama_use, body.model, body.role)  # give it a large context window first
    config.update({body.role: body.model})
    return {"model": body.model, "role": body.role}


class UseIn(BaseModel):
    base_url: str
    model: str


@router.post("/api/models/use")
def use_model(body: UseIn):
    config.update({"LLM_BASE_URL": body.base_url, "LLM_MODEL": body.model})
    return {"ok": True}
