"""Per-project sandbox containers.

Each project gets a long-lived container `loopsmith-sbx-<project>` that sees ONLY that project's main workspace
(mounted at /workspace), and every feature being built gets one of its own, `loopsmith-sbx-<project>-<feature>`, that
sees ONLY the feature's clone (app/workspace/clones.py). Agent commands, setup commands and acceptance checks run in
the sandbox of the workspace they run in, with `docker exec`. A sandbox has no Docker socket, no Loopsmith
settings/secrets, no other project and no other feature. Installed packages persist until reset; a feature's sandbox
is removed with its clone. The workspace is mounted read-write, .loopsmith/ included: the locked checks are restored
from outside every sandbox before they run (clones.sync_checks), so the app may use .loopsmith/ at runtime.

Each sandbox also runs a virtual desktop (DISPLAY=:99, VNC on the container's 127.0.0.1:5900, see sandbox/desktop.sh).
The web UI shows it live through noVNC (Demo tab); VNC traffic goes through `docker exec socat`, so no port is
published and the network setup does not matter.

Storage: in Docker, Loopsmith's data lives on a named volume (LOOPSMITH_DATA_VOLUME) and the sandbox mounts the
project's sub-path of it. Running Loopsmith natively, set LOOPSMITH_DATA_HOST_PATH to bind-mount instead.
"""
import os
import threading
from pathlib import Path

from ..core import config

DATA_VOLUME = os.environ.get("LOOPSMITH_DATA_VOLUME", "")
DATA_HOST_PATH = os.environ.get("LOOPSMITH_DATA_HOST_PATH", "")
BUILD_CONTEXT = Path(__file__).resolve().parents[2] / "sandbox"
LABEL = "loopsmith.project"
DISPLAY = ":99"

_client = None
_lock = threading.Lock()
_image_lock = threading.Lock()
IMAGE_STATE = {"status": "unknown", "error": ""}


class SandboxError(Exception):
    pass


def _docker():
    global _client
    if _client is None:
        import docker  # imported lazily: only needed when sandboxes are on
        _client = docker.from_env(version="auto", timeout=600)
    return _client


def enabled() -> bool:
    return config.SANDBOX == "container" and bool(DATA_VOLUME or DATA_HOST_PATH)


def info() -> dict:
    out = {"mode": config.SANDBOX, "storage": "volume" if DATA_VOLUME else "bind" if DATA_HOST_PATH else "none",
           "image": config.SANDBOX_IMAGE, "image_status": IMAGE_STATE["status"], "enabled": enabled()}
    if config.SANDBOX == "container" and not (DATA_VOLUME or DATA_HOST_PATH):
        out["problem"] = "no LOOPSMITH_DATA_VOLUME / LOOPSMITH_DATA_HOST_PATH configured; commands run unsandboxed"
    if enabled():
        try:
            _docker().ping()
            out["docker"] = "ok"
        except Exception as e:  # noqa: BLE001
            out["docker"] = f"unreachable: {e}"
    return out


def name(pid: str, sid: str = "") -> str:
    return (f"loopsmith-sbx-{pid}-{sid.lower()}" if sid else f"loopsmith-sbx-{pid}")[:63]


def key_for(cwd: Path) -> tuple[str, str] | None:
    """(project id, feature id) of the workspace cwd is in: feature '' for the main workspace; None outside one."""
    from ..core import store
    try:
        rel = Path(cwd).resolve().relative_to(Path(store.PROJECTS_DIR).resolve())
    except ValueError:
        return None
    parts = rel.parts
    if len(parts) >= 2 and parts[1] == "workspace":
        return parts[0], ""
    if len(parts) >= 4 and parts[1] == "features" and parts[3] == "workspace":
        return parts[0], parts[2]
    return None


def pid_for(cwd: Path) -> str | None:
    """Project id if cwd is a project workspace (main or a feature's clone), else None."""
    key = key_for(cwd)
    return key[0] if key else None


def _from_registry(image: str) -> bool:
    """True for a registry reference like ghcr.io/owner/loopsmith-sandbox:latest (published by CI), which is pulled.
    A bare local tag like loopsmith-sandbox:3 is never pulled, so nothing of that name is fetched from Docker Hub."""
    first = image.split("/", 1)[0]
    return "/" in image and ("." in first or ":" in first or first == "localhost")


def ensure_image():
    """Make sure the sandbox image exists: use it if present, pull it if it is a registry image, else build it."""
    with _image_lock:
        client = _docker()
        try:
            client.images.get(config.SANDBOX_IMAGE)
            IMAGE_STATE.update(status="ready", error="")
            return
        except Exception:
            pass
        if _from_registry(config.SANDBOX_IMAGE):
            IMAGE_STATE.update(status="pulling", error="")
            try:
                client.images.pull(config.SANDBOX_IMAGE)
                IMAGE_STATE.update(status="ready")
                return
            except Exception:  # offline or private registry: build it locally instead
                pass
        IMAGE_STATE.update(status="building", error="")
        try:
            client.images.build(path=str(BUILD_CONTEXT), tag=config.SANDBOX_IMAGE, rm=True, pull=True)
            IMAGE_STATE.update(status="ready")
        except Exception as e:
            IMAGE_STATE.update(status="error", error=str(e))
            raise SandboxError(f"could not build sandbox image: {e}") from e


MOUNTS = "v3"  # one read-write mount of the workspace (v2 had .loopsmith/ read-only on top)


def subpath(pid: str, sid: str = "") -> str:
    """The workspace's path inside Loopsmith's data."""
    return f"projects/{pid}/features/{sid}/workspace" if sid else f"projects/{pid}/workspace"


def _mounts(pid: str, sid: str = "") -> list[dict]:
    """Only the workspace (main, or the feature's clone), read-write."""
    ws = subpath(pid, sid)
    if DATA_VOLUME:
        return [{"Type": "volume", "Source": DATA_VOLUME, "Target": "/workspace", "VolumeOptions": {"Subpath": ws}}]
    return [{"Type": "bind", "Source": str(Path(DATA_HOST_PATH) / ws), "Target": "/workspace"}]


def ensure(pid: str, sid: str = ""):
    """Return a running sandbox container for the project's main workspace (or feature sid's clone), creating it if
    needed."""
    import docker
    client = _docker()
    created = False
    with _lock:
        try:
            c = client.containers.get(name(pid, sid))
            # created with an older mount layout, or before the virtual desktop: recreate
            if c.labels.get("loopsmith.mounts") != MOUNTS or c.labels.get("loopsmith.desktop") != "1" \
                    or c.labels.get("loopsmith.image", config.SANDBOX_IMAGE) != config.SANDBOX_IMAGE:
                c.remove(force=True)
                raise docker.errors.NotFound("outdated sandbox")
        except docker.errors.NotFound:
            created = True
            ensure_image()
            mem = config.SANDBOX_MEMORY
            c = client.containers.create(
                config.SANDBOX_IMAGE, name=name(pid, sid), working_dir="/workspace",  # image CMD starts the desktop
                labels={LABEL: pid, "loopsmith.feature": sid, "loopsmith.mounts": MOUNTS, "loopsmith.desktop": "1",
                        "loopsmith.image": config.SANDBOX_IMAGE}, init=True,
                mounts=_mounts(pid, sid), hostname="sandbox", shm_size="256m",
                mem_limit=mem or None, nano_cpus=int(float(config.SANDBOX_CPUS) * 1e9) if config.SANDBOX_CPUS else None,
                environment={"CI": "1", "TERM": "dumb", "HOME": "/root", "DISPLAY": DISPLAY})
        if c.status != "running":
            c.start()
        if created:
            _apply_env_script(pid, c)
        return c


ENV_SCRIPT = "/workspace/.loopsmith/sandbox/setup.sh"


def env_script_command() -> list[str]:
    """Runs the DevOps agent's setup script if the project has one (a fresh container has none of its installs)."""
    return ["bash", "-lc", f"[ ! -f {ENV_SCRIPT} ] || timeout -k 5 1800 bash {ENV_SCRIPT}"]


def _apply_env_script(pid: str, c) -> None:
    from ..core import store
    res = c.exec_run(env_script_command(), workdir="/workspace", environment={"CI": "1", "TERM": "dumb"})
    if res.exit_code:
        out = (res.output or b"").decode("utf-8", "replace")
        store.emit(pid, "warn", f"sandbox recreated, but the environment script failed (exit {res.exit_code}):\n"
                                f"{out[-1500:]}")


def run(pid: str, cmd: str, timeout: int, sid: str = "") -> tuple[int, str]:
    c = ensure(pid, sid)
    res = c.exec_run(["timeout", "-k", "5", str(int(timeout)), "bash", "-lc", cmd], workdir="/workspace",
                     environment={"CI": "1", "TERM": "dumb", "DISPLAY": DISPLAY})
    out = (res.output or b"").decode("utf-8", "replace")
    code = res.exit_code if res.exit_code is not None else 1
    if code == 124:
        out += f"\n[timed out after {timeout}s and was killed]"
    return code, out


def status(pid: str) -> dict:
    import docker
    base = {"name": name(pid), "sandboxed": enabled(), "image": config.SANDBOX_IMAGE,
            "cpus": config.SANDBOX_CPUS, "memory": config.SANDBOX_MEMORY}
    if not enabled():
        return {**base, "state": "off"}
    try:
        c = _docker().containers.get(name(pid))
        return {**base, "state": c.status, "created": c.attrs.get("Created", ""),
                "desktop": c.status == "running" and c.labels.get("loopsmith.desktop") == "1"}
    except docker.errors.NotFound:
        return {**base, "state": "not created (starts with the first command)"}
    except Exception as e:  # noqa: BLE001
        return {**base, "state": f"error: {e}"}


def stop(pid: str):
    import docker
    try:
        _docker().containers.get(name(pid)).stop(timeout=5)
    except docker.errors.NotFound:
        pass


def reset(pid: str, sid: str = ""):
    """Throw the container away (installed packages, caches). Project files are untouched."""
    import docker
    try:
        _docker().containers.get(name(pid, sid)).remove(force=True)
    except docker.errors.NotFound:
        pass


def remove_feature(pid: str, sid: str) -> None:
    """A feature's clone is gone: so is its sandbox. Quiet when sandboxes are off or Docker is unreachable."""
    if not enabled():
        return
    try:
        reset(pid, sid)
    except Exception as e:  # a leftover container is recreated or removed with the next reset
        from ..core import store
        store.emit(pid, "warn", f"could not remove the sandbox of {sid}: {e}")


def _running(pid: str):
    import docker
    if not enabled():
        raise SandboxError("sandboxes are off")
    try:
        c = _docker().containers.get(name(pid))
    except docker.errors.NotFound:
        raise SandboxError("sandbox not started") from None
    if c.status != "running":
        raise SandboxError("sandbox not running")
    if c.labels.get("loopsmith.desktop") != "1":
        raise SandboxError("this sandbox has no desktop yet: reset it")
    return c


def screenshot(pid: str, quality: int = 70) -> bytes:
    """JPEG of the sandbox's virtual desktop. Never starts a stopped sandbox."""
    c = _running(pid)
    shot = "/tmp/.loopsmith-shot.jpg"
    res = c.exec_run(["sh", "-c", f"scrot -o -z -q {int(quality)} {shot} >/dev/null 2>&1 && cat {shot}"],
                     environment={"DISPLAY": DISPLAY}, demux=True)
    out = (res.output or (None, None))[0] or b""
    if res.exit_code != 0 or not out:
        raise SandboxError("the desktop is not ready yet")
    return out


class VncStream:
    """Raw TCP stream to the sandbox's VNC server, tunnelled through `docker exec socat` (stdin/stdout)."""

    def __init__(self, pid: str):
        from docker.utils import socket as dsock
        c = _running(pid)
        api = _docker().api
        ex = api.exec_create(c.id, ["socat", "-", "TCP:127.0.0.1:5900"], stdin=True, stdout=True, stderr=False,
                             tty=False)
        self._dsock = dsock
        self._sock = api.exec_start(ex["Id"], socket=True)
        self._raw = getattr(self._sock, "_sock", self._sock)
        self._raw.settimeout(None)

    def read(self) -> bytes:
        """Next chunk from VNC; b'' when the stream ended. Output is multiplexed (tty=False): 8-byte frame headers."""
        while True:
            kind, size = self._dsock.next_frame_header(self._sock)
            if size <= 0:
                return b""
            try:
                data = self._dsock.read_exactly(self._sock, size)
            except (OSError, self._dsock.SocketError):
                return b""
            if kind == 1:  # stdout; skip anything else
                return data

    def write(self, data: bytes):
        self._raw.sendall(data)

    def close(self):
        import socket
        try:
            self._raw.shutdown(socket.SHUT_RDWR)  # wakes a thread blocked in read()
        except Exception:  # noqa: BLE001
            pass
        for s in (self._raw, self._sock):
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass


# --------------------------------------------------------------------------- "Start app" on the desktop
APP_PID_FILE = "/tmp/loopsmith-app.pid"

# Runs detached in the sandbox. Stops the previous app (its whole process group), opens a terminal window on the
# desktop that runs $APP_CMD, then - for web apps - waits until it answers and opens $APP_URL in the browser.
_APP_SCRIPT = r"""
pidf=%(pidf)s
if [ -f "$pidf" ]; then
  pg=$(cat "$pidf"); kill -TERM -- "-$pg" 2>/dev/null; sleep 1; kill -KILL -- "-$pg" 2>/dev/null; rm -f "$pidf"
fi
[ "$APP_STOP_ONLY" = 1 ] && exit 0
cd /workspace
i=0  # a sandbox that was just created may still be starting its X server
while [ ! -S /tmp/.X11-unix/X99 ] && [ $i -lt 150 ]; do sleep 0.1; i=$((i + 1)); done
setsid xterm -geometry 120x32+0+0 -T "Loopsmith app" -e bash -lc \
  'echo "\$ $APP_CMD"; echo; eval "$APP_CMD"; c=$?; echo; echo "[app exited with code $c - press Enter to close]"; read _' \
  >/tmp/loopsmith-app.log 2>&1 &
echo $! >"$pidf"
[ -z "$APP_URL" ] && exit 0
i=0
while [ $i -lt "$APP_WAIT" ]; do
  kill -0 "$(cat "$pidf")" 2>/dev/null || exit 0
  if [ -n "$APP_READY" ]; then sh -c "$APP_READY" >/dev/null 2>&1 && break
  else curl -s -o /dev/null --max-time 2 "$APP_URL" && break; fi
  sleep 1; i=$((i + 1))
done
browser "$APP_URL"
""" % {"pidf": APP_PID_FILE}


def app_start(pid: str, command: str, url: str = "", ready: str = "", wait: int = 300):
    """Start the project's app in a terminal window on the sandbox desktop (replacing a running one)."""
    if not command.strip():
        raise SandboxError("no start command")
    c = ensure(pid)
    if c.labels.get("loopsmith.desktop") != "1":
        raise SandboxError("this sandbox has no desktop yet: reset it")
    c.exec_run(["bash", "-c", _APP_SCRIPT], detach=True, workdir="/workspace",
               environment={"DISPLAY": DISPLAY, "APP_CMD": command, "APP_URL": url, "APP_READY": ready,
                            "APP_WAIT": str(int(wait)), "APP_STOP_ONLY": "0"})


def app_stop(pid: str):
    """Stop the app started with app_start. No-op if the sandbox is not running."""
    try:
        c = _running(pid)
    except SandboxError:
        return
    c.exec_run(["bash", "-c", _APP_SCRIPT], environment={"APP_STOP_ONLY": "1"})


def app_running(pid: str) -> bool:
    try:
        c = _running(pid)
    except Exception:  # noqa: BLE001
        return False
    res = c.exec_run(["sh", "-c", f'[ -f {APP_PID_FILE} ] && kill -0 "$(cat {APP_PID_FILE})"'])
    return res.exit_code == 0
