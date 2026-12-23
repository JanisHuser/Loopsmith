"""Health, first-run setup, the model-host download and the Debug page."""

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from ..chat import sessions
from ..core import config, livecalls, llm, resources, store, usage, workers
from ..loop import runner, workqueue
from ..workspace import github, sandbox
from .deps import guard
from .paths import MODEL_HOST_DIR

router = APIRouter()


@router.get("/api/health")
def health():
    return {"llm": llm.health(), "github": github.status(), "sandbox": sandbox.info()}


@router.get("/api/setup")
def setup_state():
    return {"done": config.setup_done(), "llm": llm.health(), "github": github.status(),
            "model_host": bool(config.MODEL_HOST_URL), "ollama": bool(config.OLLAMA_URL)}


@router.post("/api/setup/done")
def setup_done(body: dict):
    config.mark_setup_done(bool(body.get("done", True)))
    return {"ok": True}


class TestIn(BaseModel):
    kind: str  # llm | host | ollama | github
    values: dict = {}


@router.post("/api/setup/test")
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
    except Exception as e:
        return {"ok": False, "detail": str(e)}
    raise HTTPException(400, "unknown test")


@router.get("/download/model-host/{name}")
def download_model_host(name: str):
    if name not in ("model_host.py", "start-model-host.ps1"):
        raise HTTPException(404, "not found")
    return PlainTextResponse((MODEL_HOST_DIR / name).read_text(), headers={
        "Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/api/debug/resources")
def debug_resources():
    return resources.snapshot()


@router.get("/api/debug/cost")
def debug_cost():
    names = {p["id"]: p["name"] for p in store.list_projects()}
    out = usage.overall()
    out["names"] = names
    out["endpoint"] = resources.endpoint()
    return out


@router.get("/api/debug/live")
def debug_live(pid: str = ""):
    """Model calls in flight and the latest finished ones, plus which loops and chats are running and the queue."""
    busy = sessions.busy_map()
    rows = store.list_projects(busy)
    loops = [{"pid": p["id"], "name": p["name"], "status": p["status"], "iteration": p["iteration"]}
             for p in rows if runner.is_running(p["id"])]
    return {**livecalls.snapshot(pid or None), "loops": loops,
            "chats": sum(1 for v in busy.values() if v == "running"), "queue": queue_state(),
            "names": {p["id"]: p["name"] for p in rows}}


@router.get("/api/queue")
def queue_state(pid: str = ""):
    """The work queue: chat turns and loop tasks, running first, then in the order the workers pick them; and the
    model servers (LLM workers) the model calls go to. unprotected: commands run without a sandbox."""
    return {"items": workqueue.snapshot(pid or None), "workers": workqueue.workers(), "model": llm.gate.state(),
            "servers": workers.status(), "unprotected": config.SANDBOX == "off"}


@router.get("/api/debug/calls/{cid}")
def debug_call(cid: int, since: int = 0):
    return guard(livecalls.detail, cid, since)


@router.post("/api/debug/clear")
def debug_clear():
    livecalls.clear()
    return {"ok": True}
