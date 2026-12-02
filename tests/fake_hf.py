"""Fake Hugging Face endpoint for testing the model host's search / file listing / resumable downloads."""
import time

from fastapi import FastAPI, Request, Response
from fastapi.responses import StreamingResponse

app = FastAPI()
MB = 2**20
FILES = {"Test-Coder-Q4_K_M.gguf": 24 * MB, "Test-Coder-Q8_0-00001-of-00002.gguf": 10 * MB,
         "Test-Coder-Q8_0-00002-of-00002.gguf": 10 * MB, "mmproj-F16.gguf": 1 * MB}
REPO = "tiny/Test-Coder-GGUF"


@app.get("/api/models")
def search(search: str = ""):
    return [{"id": REPO, "downloads": 1234, "likes": 5}] if search.lower() in REPO.lower() else []


@app.get("/api/models/{owner}/{name}/tree/main")
def tree(owner: str, name: str):
    return [{"type": "file", "path": "README.md", "size": 10}] + [
        {"type": "file", "path": f, "size": 135, "lfs": {"size": s}} for f, s in FILES.items()]


@app.api_route("/{owner}/{name}/resolve/main/{fname}", methods=["GET", "HEAD"])
def resolve(owner: str, name: str, fname: str, request: Request):
    size = FILES[fname]
    if request.method == "HEAD":
        return Response(headers={"Content-Length": str(size), "X-Linked-Size": str(size)})
    start = 0
    rng = request.headers.get("range")
    if rng:
        start = int(rng.split("=")[1].split("-")[0])

    def gen():
        sent = start
        while sent < size:
            n = min(MB, size - sent)
            time.sleep(0.15)  # ~6 MB/s so progress is visible
            yield b"\0" * n
            sent += n

    headers = {"Content-Length": str(size - start)}
    if rng:
        headers["Content-Range"] = f"bytes {start}-{size - 1}/{size}"
    return StreamingResponse(gen(), status_code=206 if rng else 200, headers=headers,
                             media_type="application/octet-stream")


# --- fake GitHub releases for the llama.cpp installer -----------------------------------------
import io  # noqa: E402
import platform  # noqa: E402
import tarfile  # noqa: E402
from pathlib import Path  # noqa: E402

ARCH = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
ASSET = f"llama-b9999-bin-ubuntu-{ARCH}.tar.gz"


def _tarball() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        src = Path(__file__).with_name("fake_llama_server.py").read_bytes()
        info = tarfile.TarInfo("build/bin/llama-server")
        info.size, info.mode = len(src), 0o755
        t.addfile(info, io.BytesIO(src))
    return buf.getvalue()


@app.get("/repos/ggml-org/llama.cpp/releases")
def releases(request: Request):
    base = str(request.base_url).rstrip("/")
    return [{"tag_name": "b9999", "assets": [{"name": ASSET, "size": len(_tarball()),
                                              "browser_download_url": f"{base}/dl/{ASSET}"}]}]


@app.get("/dl/{name}")
def dl(name: str):
    return Response(_tarball(), media_type="application/gzip")
