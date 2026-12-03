"""Hardware resource usage for the Debug page: this server, the model host (GPU PC), Ollama and the sandboxes.

Every source is optional and fails soft: a missing or unreachable one reports {"error": ...} instead of raising.
"""
import ipaddress
import os
import shutil
import threading
import time
import urllib.parse

import httpx

from . import config
from ..workspace import sandbox

try:
    import psutil
except ImportError:  # pragma: no cover - psutil is in requirements.txt; degrade instead of breaking the page
    psutil = None

_cpu_prev: dict[str, tuple[float, float]] = {}  # container name -> (container cpu ns, system cpu ns)
_prev_lock = threading.Lock()


def local() -> dict:
    """The machine (or container) Loopsmith itself runs on."""
    disk = shutil.disk_usage(config.DATA_DIR)
    out: dict = {"cores": os.cpu_count(), "disk": {"total": disk.total, "used": disk.used, "free": disk.free},
                 "load": _loadavg()}
    if psutil is None:
        out["note"] = "install psutil for CPU and memory numbers"
        return out
    vm = psutil.virtual_memory()
    proc = psutil.Process()
    with proc.oneshot():
        out["process"] = {"rss": proc.memory_info().rss, "threads": proc.num_threads(),
                          "cpu": proc.cpu_percent(interval=None)}
    out.update(cpu=psutil.cpu_percent(interval=None), per_cpu=psutil.cpu_percent(interval=None, percpu=True),
               memory={"total": vm.total, "used": vm.total - vm.available, "percent": vm.percent})
    return out


def _loadavg() -> list[float] | None:
    try:
        return [round(x, 2) for x in os.getloadavg()]
    except (AttributeError, OSError):
        return None


def model_host() -> dict | None:
    """Live GPU / RAM numbers from model_host.py (its /stats endpoint)."""
    base = config.MODEL_HOST_URL.rstrip("/")
    if not base:
        return None
    try:
        r = httpx.get(f"{base}/stats", headers={"Authorization": f"Bearer {config.MODEL_HOST_TOKEN}"}, timeout=3)
    except httpx.HTTPError as e:
        return {"url": base, "error": f"unreachable: {e}"}
    if r.status_code == 404:
        return {"url": base, "error": "this model_host.py has no live stats yet: download and restart the current one"}
    if r.status_code != 200:
        return {"url": base, "error": f"HTTP {r.status_code}"}
    return {"url": base, **r.json()}


def ollama() -> dict | None:
    """Models Ollama has loaded right now and how much of each sits in VRAM."""
    base = config.OLLAMA_URL.rstrip("/")
    if not base:
        return None
    try:
        r = httpx.get(f"{base}/api/ps", timeout=3)
        r.raise_for_status()
    except httpx.HTTPError as e:
        return {"url": base, "error": f"unreachable: {e}"}
    return {"url": base, "loaded": [{"name": m.get("name"), "size": m.get("size", 0), "vram": m.get("size_vram", 0),
                                     "expires": m.get("expires_at", "")} for m in r.json().get("models") or []]}


def sandboxes() -> list[dict] | None:
    """CPU and memory of every running project sandbox container."""
    if not sandbox.enabled():
        return None
    try:
        containers = sandbox._docker().containers.list(filters={"name": "loopsmith-sbx-"})
    except Exception as e:  # docker raises many kinds
        return [{"name": "docker", "error": str(e)}]
    out = []
    for c in containers:
        try:
            st = c.stats(stream=False, one_shot=True)
        except Exception as e:
            out.append({"name": c.name, "error": str(e)})
            continue
        mem = st.get("memory_stats") or {}
        out.append({"name": c.name, "pid": c.name.removeprefix("loopsmith-sbx-"), "cpu": container_cpu(c.name, st),
                    "memory": mem.get("usage", 0), "memory_limit": mem.get("limit", 0)})
    return out


def container_cpu(name: str, st: dict) -> float | None:
    """CPU % (100 = one core) since the previous poll; one-shot docker stats carry no previous sample of their own."""
    cpu = st.get("cpu_stats") or {}
    total = (cpu.get("cpu_usage") or {}).get("total_usage")
    system = cpu.get("system_cpu_usage")
    if total is None or system is None:
        return None
    with _prev_lock:
        prev = _cpu_prev.get(name)
        _cpu_prev[name] = (total, system)
    if not prev or system <= prev[1]:
        return None
    cores = cpu.get("online_cpus") or 1
    return round((total - prev[0]) / (system - prev[1]) * cores * 100, 1)


def _host(url: str) -> str:
    return (urllib.parse.urlparse(url).hostname or "").lower()


def is_remote(base_url: str) -> bool:
    """True when the model endpoint is a cloud API (billed per token) rather than a machine on this network."""
    host = _host(base_url)
    if not host:
        return False
    if host in ("localhost", "host.docker.internal") or host.endswith((".local", ".lan", ".internal", ".home")):
        return False
    if host in {_host(config.MODEL_HOST_URL), _host(config.OLLAMA_URL)} - {""}:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." in host  # a public DNS name; a bare name ("gpu-pc") is a LAN machine
    return not (ip.is_private or ip.is_loopback or ip.is_link_local)


def endpoint() -> dict:
    return {"base_url": config.LLM_BASE_URL, "model": config.LLM_MODEL, "remote": is_remote(config.LLM_BASE_URL),
            "priced": bool(config.PRICE_INPUT_PER_M or config.PRICE_OUTPUT_PER_M)}


def snapshot() -> dict:
    return {"t": time.time(), "local": local(), "model_host": model_host(), "ollama": ollama(),
            "sandboxes": sandboxes(), "endpoint": endpoint()}
