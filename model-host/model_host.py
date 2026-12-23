#!/usr/bin/env python3
"""Loopsmith model host — runs on the GPU machine (Windows, Linux or in Docker). Python 3.10+, stdlib only.

* searches Hugging Face for GGUF models and downloads them (resumable, split files handled)
* starts / stops llama-server with the chosen model and settings
* reports GPU / RAM / disk so the UI can tell what fits

Loopsmith talks to it over HTTP; every request needs the shared token.

    python model_host.py --token SECRET --models-dir D:\\models --llama-server C:\\llama.cpp\\llama-server.exe
"""
import argparse
import json
import platform
import tarfile
import zipfile
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ARGS = None
SPLIT_RX = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)


# --------------------------------------------------------------------------- system info
def gpu_info() -> list[dict]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total,memory.used,utilization.gpu,temperature.gpu,"
                                   "power.draw,power.limit", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout
        gpus = []
        for line in out.strip().splitlines():
            name, total, used, util, temp, power, limit = [x.strip() for x in line.split(",")]
            gpus.append({"name": name, "vram_total": int(total) * 2**20, "vram_used": int(used) * 2**20,
                         "util": _num(util), "temp": _num(temp), "power": _num(power), "power_limit": _num(limit)})
        return gpus
    except Exception:  # noqa: BLE001
        return []


def _num(v: str):
    """nvidia-smi prints "[N/A]" or "[Not Supported]" for values a GPU does not report."""
    try:
        return float(v)
    except ValueError:
        return None


def cpu_load() -> dict:
    try:
        one, five, _ = os.getloadavg()
        return {"cores": os.cpu_count(), "load1": round(one, 2), "load5": round(five, 2)}
    except (AttributeError, OSError):  # Windows has no load average
        return {"cores": os.cpu_count(), "load1": None, "load5": None}


def stats() -> dict:
    """Cheap, frequently polled live numbers for Loopsmith's Debug page (no network, no installer lookups)."""
    return {"gpus": gpu_info(), "ram": ram_info(), "cpu": cpu_load(),
            "server": {"state": server_state(), "model": SERVER["model"], "started": SERVER["started"]}}


def cuda_driver() -> str:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return ""
    try:
        out = subprocess.run([exe], capture_output=True, text=True, timeout=10).stdout
        m = re.search(r"CUDA Version:\s*([\d.]+)", out)
        return m.group(1) if m else ""
    except Exception:  # noqa: BLE001
        return ""


def ram_info() -> dict:
    try:
        if os.name == "nt":
            import ctypes

            class MEMSTAT(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]

            m = MEMSTAT()
            m.dwLength = ctypes.sizeof(MEMSTAT)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return {"total": m.ullTotalPhys, "available": m.ullAvailPhys}
        if Path("/proc/meminfo").exists():
            info = {l.split(":")[0]: int(l.split()[1]) * 1024 for l in Path("/proc/meminfo").read_text().splitlines()}
            return {"total": info.get("MemTotal", 0), "available": info.get("MemAvailable", 0)}
        out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True).stdout
        return {"total": int(out.strip() or 0), "available": None}
    except Exception:  # noqa: BLE001
        return {"total": 0, "available": None}


def fit(size: int) -> str:
    """Rough guess of how a model of this size will run here."""
    vram = sum(g["vram_total"] for g in gpu_info())
    ram = ram_info().get("total") or 0
    overhead = 2.5 * 2**30  # context / KV cache / runtime
    if vram and size + overhead <= vram:
        return "gpu"  # fully in VRAM: fast
    if size + overhead <= vram + max(0, ram - 8 * 2**30):
        return "offload"  # split GPU + RAM: slower (fine for MoE)
    return "too_large"


# --------------------------------------------------------------------------- hugging face
def hf_get(path: str, params: dict | None = None):
    url = f"{ARGS.hf_endpoint}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=_hf_headers())
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def _hf_headers():
    h = {"User-Agent": "loopsmith-model-host/1.0"}
    if ARGS.hf_token:
        h["Authorization"] = f"Bearer {ARGS.hf_token}"
    return h


def hf_search(q: str) -> list[dict]:
    rows = hf_get("/api/models", {"search": q, "filter": "gguf", "sort": "downloads", "limit": 30})
    return [{"repo": r["id"], "downloads": r.get("downloads", 0), "likes": r.get("likes", 0),
             "updated": r.get("lastModified") or r.get("createdAt")} for r in rows]


def hf_files(repo: str) -> list[dict]:
    """GGUF variants of a repo; split files are grouped into one variant."""
    tree = hf_get(f"/api/models/{repo}/tree/main", {"recursive": "true"})
    groups: dict[str, dict] = {}
    for f in tree:
        path = f.get("path", "")
        if f.get("type") != "file" or not path.lower().endswith(".gguf"):
            continue
        size = (f.get("lfs") or {}).get("size") or f.get("size") or 0
        key = SPLIT_RX.sub(".gguf", path)
        g = groups.setdefault(key, {"name": Path(key).name, "files": [], "size": 0,
                                    "mmproj": "mmproj" in path.lower()})
        g["files"].append(path)
        g["size"] += size
    out = []
    for g in groups.values():
        g["files"].sort()
        g["fit"] = fit(g["size"])
        m = re.search(r"((?:UD-)?(?:IQ|Q|BF|F)\d+[A-Z0-9_]*|MXFP4[A-Z0-9_]*)", g["name"], re.I)
        g["quant"] = m.group(1) if m else ""
        out.append(g)
    return sorted(out, key=lambda g: (g["mmproj"], g["size"]))


# --------------------------------------------------------------------------- downloads
DOWNLOADS: dict[str, dict] = {}
SPARE = 2**30  # bytes a download leaves free on the disk
_dl_lock = threading.Lock()


def local_dir(repo: str) -> Path:
    return Path(ARGS.models_dir) / repo.replace("/", "__")


def start_download(repo: str, files: list[str]) -> dict:
    sizes = {}
    for v in hf_files(repo):
        for f in v["files"]:
            sizes[f] = None
    bad = [f for f in files if f not in sizes]
    if bad or not files:
        raise ValueError(f"unknown files: {bad or 'none given'}")
    did = uuid.uuid4().hex[:8]
    d = {"id": did, "repo": repo, "files": files, "total": 0, "done": 0, "status": "queued", "error": "",
         "speed": 0, "started": time.time(), "cancel": False}
    with _dl_lock:
        DOWNLOADS[did] = d
    threading.Thread(target=_download, args=(d,), daemon=True).start()
    return _public(d)


def _public(d):
    return {k: v for k, v in d.items() if k != "cancel"}


def _download(d):
    try:
        d["status"] = "downloading"
        dest = local_dir(d["repo"])
        dest.mkdir(parents=True, exist_ok=True)
        # total size first, via HEAD
        totals = {}
        for f in d["files"]:
            url = f"{ARGS.hf_endpoint}/{d['repo']}/resolve/main/{urllib.parse.quote(f)}"
            req = urllib.request.Request(url, method="HEAD", headers=_hf_headers())
            with urllib.request.urlopen(req, timeout=60) as r:
                totals[f] = int(r.headers.get("X-Linked-Size") or r.headers.get("Content-Length") or 0)
        d["total"] = sum(totals.values())
        there = sum(p.stat().st_size for f in d["files"] for p in (dest / Path(f).name, dest / f"{Path(f).name}.part")
                    if p.exists())
        short = d["total"] - there + SPARE - shutil.disk_usage(dest).free
        if short > 0:
            raise OSError(f"the disk is too small: {short / 2**30:.1f} GB more are needed in {dest.parent}")
        for f in d["files"]:
            target = dest / Path(f).name
            if target.exists() and target.stat().st_size == totals[f]:
                d["done"] += totals[f]
                continue
            part = target.with_suffix(target.suffix + ".part")
            have = part.stat().st_size if part.exists() else 0
            url = f"{ARGS.hf_endpoint}/{d['repo']}/resolve/main/{urllib.parse.quote(f)}"
            headers = _hf_headers()
            if have:
                headers["Range"] = f"bytes={have}-"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as r:
                if have and r.status != 206:
                    have = 0  # server ignored Range: start over
                d["done"] += have
                t0, n0 = time.time(), d["done"]
                with open(part, "ab" if have else "wb") as out:
                    while True:
                        if d["cancel"]:
                            d["status"] = "cancelled"
                            return
                        chunk = r.read(4 * 2**20)
                        if not chunk:
                            break
                        out.write(chunk)
                        d["done"] += len(chunk)
                        dt = time.time() - t0
                        if dt > 2:
                            d["speed"] = int((d["done"] - n0) / dt)
                            t0, n0 = time.time(), d["done"]
            if part.stat().st_size != totals[f] and totals[f]:
                raise IOError(f"{f}: size mismatch ({part.stat().st_size} != {totals[f]})")
            part.replace(target)
        (dest / "source.json").write_text(json.dumps({"repo": d["repo"]}))
        d["status"] = "done"
    except urllib.error.HTTPError as e:
        d["status"] = "error"
        d["error"] = f"HTTP {e.code}: {'gated/private model — set an HF token' if e.code in (401, 403) else e.reason}"
    except Exception as e:  # noqa: BLE001
        d["status"] = "error"
        d["error"] = str(e)


# --------------------------------------------------------------------------- local models
def local_models() -> list[dict]:
    root = Path(ARGS.models_dir)
    root.mkdir(parents=True, exist_ok=True)
    groups: dict[str, dict] = {}
    for f in root.rglob("*.gguf"):
        if "mmproj" in f.name.lower():
            continue
        m = SPLIT_RX.search(f.name)
        if m and m.group(1) != "00001":
            key = str(f.parent / SPLIT_RX.sub("-00001-of-" + m.group(2) + ".gguf", f.name))
        else:
            key = str(f)
        g = groups.setdefault(key, {"id": str(Path(key).relative_to(root)).replace("\\", "/"),
                                    "name": SPLIT_RX.sub(".gguf", Path(key).name), "size": 0, "parts": 0,
                                    "repo": Path(key).parent.name.replace("__", "/")})
        g["size"] += f.stat().st_size
        g["parts"] += 1
    out = list(groups.values())
    for g in out:
        g["fit"] = fit(g["size"])
    return sorted(out, key=lambda g: g["name"].lower())


def model_path(mid: str) -> Path:
    root = Path(ARGS.models_dir).resolve()
    p = (root / mid).resolve()
    if root not in p.parents or not p.exists():
        raise ValueError(f"unknown model {mid}")
    return p


def delete_model(mid: str) -> None:
    p = model_path(mid)
    if SERVER.get("model") == mid and SERVER["proc"] and SERVER["proc"].poll() is None:
        raise ValueError("stop the server before deleting the running model")
    m = SPLIT_RX.search(p.name)
    victims = [p] if not m else list(p.parent.glob(SPLIT_RX.sub("-*-of-" + m.group(2) + ".gguf", p.name)))
    for v in victims:
        v.unlink()
    if not any(p.parent.glob("*.gguf")):
        shutil.rmtree(p.parent, ignore_errors=True)


# --------------------------------------------------------------------------- llama.cpp installer
INSTALL = {"status": "idle", "variant": "", "tag": "", "total": 0, "done": 0, "error": "", "files": []}
STATE_FILE = Path(__file__).with_name("model_host_state.json")


def _save_state():
    STATE_FILE.write_text(json.dumps({"llama_server": ARGS.llama_server}))


def llama_variants() -> list[dict]:
    """Which official builds make sense for this machine."""
    osname = "win" if os.name == "nt" else "ubuntu" if sys.platform.startswith("linux") else "other"
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    drv = cuda_driver()
    major = int(drv.split(".")[0]) if drv else 0
    out = []
    if osname == "win":
        out += [{"id": "cuda-12.4", "label": "NVIDIA CUDA 12.4", "ok": major >= 12},
                {"id": "cuda-13", "label": "NVIDIA CUDA 13 (newest driver)", "ok": major >= 13},
                {"id": "vulkan", "label": "Vulkan (any GPU)", "ok": True}, {"id": "cpu", "label": "CPU only", "ok": True}]
    elif osname == "ubuntu":
        out += [{"id": "cuda-12", "label": "NVIDIA CUDA 12", "ok": major >= 12},
                {"id": "cuda-13", "label": "NVIDIA CUDA 13 (newest driver)", "ok": major >= 13},
                {"id": "vulkan", "label": "Vulkan (any GPU)", "ok": True}, {"id": "cpu", "label": "CPU only", "ok": True}]
    rec = next((v["id"] for v in out if v["ok"] and v["id"].startswith("cuda")), "vulkan" if out else "")
    for v in out:
        v["recommended"] = v["id"] == rec
    return [dict(v, os=osname, arch=arch) for v in out]


def _pick_assets(assets: list[dict], variant: str) -> list[dict]:
    osname = "win" if os.name == "nt" else "ubuntu"
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    names = {a["name"]: a for a in assets}

    def find(rx):
        return next((a for n, a in names.items() if re.fullmatch(rx, n)), None)

    ext = r"\.zip" if osname == "win" else r"\.tar\.gz"
    if variant.startswith("cuda"):
        ver = r"12\.\d+" if variant.startswith("cuda-12") else r"13\.\d+"
        if variant == "cuda-12.4":
            ver = r"12\.4"
        main = find(rf"llama-b\d+-bin-{osname}-cuda-{ver}-{arch}{ext}")
        cudart = find(rf"cudart-llama-(?:b\d+-)?bin-{osname}-cuda-{ver}-{arch}{ext}")
        return [a for a in (main, cudart) if a] if main else []
    if variant == "vulkan":
        main = find(rf"llama-b\d+-bin-{osname}-vulkan-{arch}{ext}")
    else:
        main = find(rf"llama-b\d+-bin-{osname}-{'cpu-' if osname == 'win' else ''}{arch}{ext}")
    return [main] if main else []


def install_llama(variant: str) -> dict:
    if INSTALL["status"] in ("downloading", "extracting"):
        raise ValueError("an installation is already running")
    req = urllib.request.Request(f"{ARGS.github_api}/repos/ggml-org/llama.cpp/releases?per_page=10",
                                 headers={"User-Agent": "loopsmith-model-host/1.0", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        releases = json.loads(r.read())
    for rel in releases:
        assets = _pick_assets(rel.get("assets", []), variant)
        if assets:
            break
    else:
        raise ValueError(f"no llama.cpp build found for {variant} on this OS/arch")
    INSTALL.update(status="downloading", variant=variant, tag=rel["tag_name"], error="", done=0,
                   total=sum(a["size"] for a in assets), files=[a["name"] for a in assets])
    threading.Thread(target=_install, args=(assets, rel["tag_name"]), daemon=True).start()
    return dict(INSTALL)


def _install(assets, tag):
    try:
        root = Path(ARGS.llama_dir).resolve()
        dest = root / tag
        tmp = root / "_downloads"
        tmp.mkdir(parents=True, exist_ok=True)
        dest.mkdir(parents=True, exist_ok=True)
        for a in assets:
            f = tmp / a["name"]
            req = urllib.request.Request(a["browser_download_url"], headers={"User-Agent": "loopsmith-model-host/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r, open(f, "wb") as out:
                while chunk := r.read(4 * 2**20):
                    out.write(chunk)
                    INSTALL["done"] += len(chunk)
        INSTALL["status"] = "extracting"
        for a in assets:
            f = tmp / a["name"]
            if f.suffix == ".zip":
                with zipfile.ZipFile(f) as z:
                    for m in z.namelist():  # flatten: binaries and DLLs must sit next to each other
                        if m.endswith("/"):
                            continue
                        target = dest / Path(m).name
                        with z.open(m) as src, open(target, "wb") as out:
                            shutil.copyfileobj(src, out)
            else:
                with tarfile.open(f) as t:
                    for m in t.getmembers():
                        if not m.isfile():
                            continue
                        src = t.extractfile(m)
                        target = dest / Path(m.name).name
                        with open(target, "wb") as out:
                            shutil.copyfileobj(src, out)
                        os.chmod(target, m.mode | 0o755)
            f.unlink()
        exe = dest / ("llama-server.exe" if os.name == "nt" else "llama-server")
        if not exe.exists():
            raise IOError("llama-server binary not found in the downloaded archive")
        ARGS.llama_server = str(exe)
        _save_state()
        INSTALL["status"] = "done"
    except Exception as e:  # noqa: BLE001
        INSTALL.update(status="error", error=str(e))


def llama_version() -> str:
    exe = ARGS.llama_server or shutil.which("llama-server")
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=20)
        m = re.search(r"version:\s*(\S+.*)", out.stdout + out.stderr)
        return m.group(1).strip() if m else "installed"
    except Exception as e:  # noqa: BLE001
        return f"error: {e}"


# --------------------------------------------------------------------------- llama-server
SERVER = {"proc": None, "model": None, "params": {}, "started": None, "log": deque(maxlen=400)}


def server_state() -> str:
    proc = SERVER["proc"]
    if not proc:
        return "stopped"
    if proc.poll() is not None:
        return f"exited ({proc.returncode})"
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{ARGS.llm_port}/health", timeout=2) as r:
            return "ready" if r.status == 200 else "loading"
    except Exception:  # noqa: BLE001
        return "loading"


def stop_server():
    proc = SERVER["proc"]
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
    SERVER["proc"] = None


def start_server(body: dict) -> dict:
    exe = ARGS.llama_server or shutil.which("llama-server")
    if not exe:
        raise ValueError("llama.cpp is not installed yet: install it from the Models page first")
    path = model_path(body["model"])
    alias = body.get("alias") or SPLIT_RX.sub("", path.stem).replace(".gguf", "")
    params = {"ctx": int(body.get("ctx") or 65536), "ngl": int(body.get("ngl") if body.get("ngl") is not None else 99),
              "n_cpu_moe": int(body.get("n_cpu_moe") or 0), "extra": str(body.get("extra") or ""),
              "alias": alias}
    cmd = [exe, "-m", str(path), "--jinja", "-c", str(params["ctx"]), "-ngl", str(params["ngl"]),
           "--host", "0.0.0.0", "--port", str(ARGS.llm_port), "--alias", alias]
    if params["n_cpu_moe"]:
        cmd += ["--n-cpu-moe", str(params["n_cpu_moe"])]
    api_key = body.get("api_key") or ARGS.llm_api_key
    if api_key:
        cmd += ["--api-key", api_key]
    if params["extra"]:
        cmd += shlex.split(params["extra"], posix=os.name != "nt")
    stop_server()
    SERVER["log"].clear()
    SERVER["log"].append("$ " + " ".join(shlex.quote(c) for c in cmd).replace(api_key or "\0", "***"))
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                            bufsize=1)
    SERVER.update(proc=proc, model=body["model"], params=params, started=time.time())

    def pump():
        for line in proc.stdout:
            SERVER["log"].append(line.rstrip())

    threading.Thread(target=pump, daemon=True).start()
    return status()


def status() -> dict:
    disk = shutil.disk_usage(Path(ARGS.models_dir))
    return {"version": 2, "gpus": gpu_info(), "ram": ram_info(), "cuda_driver": cuda_driver(),
            "os": f"{platform.system()} {platform.machine()}",
            "llama": {"path": ARGS.llama_server or shutil.which("llama-server") or "",
                      "install": dict(INSTALL), "variants": llama_variants()},
            "disk": {"total": disk.total, "free": disk.free}, "models_dir": str(Path(ARGS.models_dir).resolve()),
            "llama_server": ARGS.llama_server or shutil.which("llama-server") or "",
            "server": {"state": server_state(), "model": SERVER["model"], "params": SERVER["params"],
                       "port": ARGS.llm_port, "started": SERVER["started"]},
            "downloads": [_public(d) for d in DOWNLOADS.values()]}


# --------------------------------------------------------------------------- http
class Handler(BaseHTTPRequestHandler):
    server_version = "loopsmith-model-host"

    def log_message(self, fmt, *a):
        pass

    def _send(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _route(self, method):
        if ARGS.token and self.headers.get("Authorization") != f"Bearer {ARGS.token}":
            return self._send(401, {"error": "bad or missing token"})
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        body = {}
        if method in ("POST", "PUT"):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
        try:
            p = u.path.rstrip("/")
            if method == "GET" and p == "/status":
                return self._send(200, status())
            if method == "GET" and p == "/stats":
                return self._send(200, stats())
            if method == "GET" and p == "/models":
                return self._send(200, local_models())
            if method == "DELETE" and p == "/models":
                delete_model(q["id"])
                return self._send(200, {"ok": True})
            if method == "GET" and p == "/hf/search":
                return self._send(200, hf_search(q.get("q", "")))
            if method == "GET" and p == "/hf/files":
                return self._send(200, hf_files(q["repo"]))
            if method == "POST" and p == "/downloads":
                return self._send(200, start_download(body["repo"], body["files"]))
            if method == "GET" and p == "/downloads":
                return self._send(200, [_public(d) for d in DOWNLOADS.values()])
            if method == "DELETE" and p.startswith("/downloads/"):
                d = DOWNLOADS.get(p.split("/")[-1])
                if d:
                    if d["status"] in ("downloading", "queued"):
                        d["cancel"] = True
                    else:
                        DOWNLOADS.pop(d["id"], None)
                return self._send(200, {"ok": True})
            if method == "POST" and p == "/server/start":
                return self._send(200, start_server(body))
            if method == "POST" and p == "/server/stop":
                stop_server()
                return self._send(200, status())
            if method == "POST" and p == "/llama/install":
                return self._send(200, install_llama(body.get("variant") or ""))
            if method == "GET" and p == "/llama/version":
                return self._send(200, {"version": llama_version()})
            if method == "GET" and p == "/server/logs":
                return self._send(200, {"lines": list(SERVER["log"])[-int(q.get("n", 200)):]})
            return self._send(404, {"error": "not found"})
        except (KeyError, ValueError) as e:
            return self._send(400, {"error": str(e)})
        except urllib.error.URLError as e:
            return self._send(502, {"error": f"Hugging Face unreachable: {e}"})
        except Exception as e:  # noqa: BLE001
            return self._send(500, {"error": str(e)})

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_DELETE(self):
        self._route("DELETE")


def main():
    global ARGS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    env = os.environ.get
    ap.add_argument("--port", type=int, default=int(env("HOST_PORT", "8079")))
    ap.add_argument("--token", default=env("HOST_TOKEN", ""), help="shared secret Loopsmith must send")
    ap.add_argument("--models-dir", default=env("MODELS_DIR", "./models"))
    ap.add_argument("--llama-server", default=env("LLAMA_SERVER", ""), help="path to llama-server(.exe)")
    ap.add_argument("--llm-port", type=int, default=int(env("LLM_PORT", "8080")))
    ap.add_argument("--llm-api-key", default=env("LLM_API_KEY", ""), help="passed to llama-server --api-key")
    ap.add_argument("--hf-token", default=env("HF_TOKEN", ""), help="for gated models")
    ap.add_argument("--hf-endpoint", default=env("HF_ENDPOINT", "https://huggingface.co").rstrip("/"))
    ap.add_argument("--llama-dir", default=env("LLAMA_DIR", "./llama.cpp"), help="where llama.cpp gets installed")
    ap.add_argument("--github-api", default=env("GITHUB_API", "https://api.github.com"))
    ap.add_argument("--autostart", default=env("AUTOSTART_MODEL", ""), help="model id to start on launch")
    ARGS = ap.parse_args()
    if not ARGS.llama_server and STATE_FILE.exists():  # installed earlier from the web UI
        saved = json.loads(STATE_FILE.read_text()).get("llama_server") or ""
        if Path(saved).exists():
            ARGS.llama_server = saved
    if len(ARGS.token) < 12 or ARGS.token.lower().replace("_", "-") in ("change-me-please", "change-me"):
        made = secrets.token_urlsafe(24)
        sys.exit(f"The model host does not start without a token of its own: whoever knows it controls this machine's "
                 f"models. Here is one, made just now:\n\n    {made}\n\nPass it with --token (or HOST_TOKEN, or $Token "
                 f"in start-model-host.ps1) and enter the same one in Loopsmith: Settings > Model host token.")
    Path(ARGS.models_dir).mkdir(parents=True, exist_ok=True)
    if ARGS.autostart:
        try:
            start_server({"model": ARGS.autostart})
        except Exception as e:  # noqa: BLE001
            print(f"autostart failed: {e}", file=sys.stderr)
    srv = ThreadingHTTPServer(("0.0.0.0", ARGS.port), Handler)
    print(f"model host on :{ARGS.port}  models={Path(ARGS.models_dir).resolve()}  llama-server port {ARGS.llm_port}")
    try:
        srv.serve_forever()
    finally:
        stop_server()


if __name__ == "__main__":
    main()
