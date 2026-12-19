"""Per-project sandbox containers.

Each project gets a long-lived container `loopsmith-sbx-<project>` that sees ONLY that project's main workspace
(mounted at /workspace), and every feature being built gets one of its own, `loopsmith-sbx-<project>-<feature>`, that
sees ONLY the feature's clone (app/workspace/clones.py). Agent commands, setup commands and acceptance checks run in
the sandbox of the workspace they run in, with `docker exec`. A sandbox has no Docker socket, no Loopsmith
settings/secrets, no other project and no other feature. Installed packages persist until reset; a feature's sandbox
is removed with its clone. The workspace is mounted read-write, .loopsmith/ included: the locked checks are restored
from outside every sandbox before they run (clones.sync_checks), so the app may use .loopsmith/ at runtime.

The user has a sandbox of their own too, `loopsmith-sbx-<project>-demo`, on a checkout of its own
(app/workspace/demo.py): the Sandboxes page starts the app there while the loop runs, on a new sandbox every time,
and Stop app removes it. Agents request the sandbox of their workspace with their first command and give it back
when they are done (app/workspace/leases.py).

Each sandbox also runs a virtual desktop (DISPLAY=:99, VNC on the container's 127.0.0.1:5900, see sandbox/desktop.sh).
The web UI shows it live through noVNC (Sandboxes tab); VNC traffic goes through `docker exec socat`, so no port is
published and the network setup does not matter. The app's own web UI is reached the same way (PortStream, tunnel.py,
app/api/webui.py).

The exploiter attacks the app in a sandbox of its own, `loopsmith-sbx-<project>-attack[-<feature>]`, on a throwaway
copy of the code (app/workspace/arena.py). Once the app is installed there, its network is cut (cut_off).

Profiles: every workspace has a `dev` sandbox (commands, tests, chats; the project's playbooks base + dev) and, once
the project has ansible/prod.yml, a `prod` one for the run gate (base + prod, `loopsmith-sbx-…-prod`). A prod sandbox
lives for one use only (`with fresh_prod(ws)`): made afresh, like a clean deploy, and removed when the use ends. The
main workspace's dev sandbox is removed once idle (app/workspace/idle.py). A sandbox is created with Terraform
(app/workspace/provision/, the SANDBOX_PROVIDER), or with the Docker SDK when no terraform binary is installed. Its
first start applies the profile's playbooks and saves the result as the project's provisioned image
(playbooks.env_tag); every later sandbox of that profile starts from it. A project without playbooks still runs the
old .loopsmith/sandbox/setup.sh.

Storage: in Docker, Loopsmith's data lives on a named volume (LOOPSMITH_DATA_VOLUME) and the sandbox mounts the
project's sub-path of it. Running Loopsmith natively, set LOOPSMITH_DATA_HOST_PATH to bind-mount instead.
"""
import os
import re
import shlex
import shutil
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from ..core import config
from . import playbooks, provision
from .provision import SandboxError
from .provision import terraform as tf

DATA_VOLUME = os.environ.get("LOOPSMITH_DATA_VOLUME", "")
DATA_HOST_PATH = os.environ.get("LOOPSMITH_DATA_HOST_PATH", "")
BUILD_CONTEXT = Path(__file__).resolve().parents[2] / "sandbox"
LABEL = "loopsmith.project"
DISPLAY = ":99"

_client = None
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()
_profile: ContextVar[str] = ContextVar("sandbox_profile", default="dev")
PROVISION_TIMEOUT = 1800
PROVISION_NOTE = playbooks.PROVISION_NOTE
_image_lock = threading.Lock()
IMAGE_STATE = {"status": "unknown", "error": ""}


def _docker():
    global _client
    if _client is None:
        import docker  # imported lazily: only needed when sandboxes are on
        _client = docker.from_env(version="auto", timeout=600)
    return _client


def enabled() -> bool:
    return config.SANDBOX == "container" and bool(DATA_VOLUME or DATA_HOST_PATH)


def problem() -> str:
    """Why commands run unsandboxed although sandboxes are wanted; '' when they do not. Asks no Docker."""
    if config.SANDBOX == "container" and not (DATA_VOLUME or DATA_HOST_PATH):
        return "no LOOPSMITH_DATA_VOLUME / LOOPSMITH_DATA_HOST_PATH configured; commands run unsandboxed"
    return ""


def info() -> dict:
    out = {"mode": config.SANDBOX, "storage": "volume" if DATA_VOLUME else "bind" if DATA_HOST_PATH else "none",
           "image": config.SANDBOX_IMAGE, "image_status": IMAGE_STATE["status"], "enabled": enabled()}
    if why := problem():
        out["problem"] = why
    if enabled():
        try:
            _docker().ping()
            out["docker"] = "ok"
        except Exception as e:  # noqa: BLE001
            out["docker"] = f"unreachable: {e}"
    return out


def name(pid: str, sid: str = "", prof: str = "dev") -> str:
    base = f"loopsmith-sbx-{pid}-{sid.lower()}" if sid else f"loopsmith-sbx-{pid}"
    return base[:58] + ("-prod" if prof == "prod" else "")


@contextmanager
def profile(prof: str) -> Iterator[None]:
    """Commands inside the block run in the workspace's sandbox of that profile ("prod": the run gate)."""
    if prof not in playbooks.PROFILES:
        raise ValueError(f"unknown sandbox profile {prof!r}")
    token = _profile.set(prof)
    try:
        yield
    finally:
        _profile.reset(token)


_once_locks: dict[str, threading.RLock] = {}


@contextmanager
def fresh_prod(ws: Path, label: str = "run gate") -> Iterator[None]:
    """Commands inside the block run in a prod sandbox of workspace `ws` made for this use: a fresh one from the
    provisioned image, leased for the whole block and removed when it ends. One use of a workspace's prod sandbox at
    a time (a use inside a use, on the same thread, starts it afresh again)."""
    from . import leases
    key = key_for(ws)
    if not enabled() or key is None or effective_profile(*key, "prod") != "prod":  # no prod.yml: dev stands in
        with profile("prod"):
            yield
        return
    pid, sid = key
    sandbox_name = name(pid, sid, "prod")
    with _guard:
        lock = _once_locks.setdefault(sandbox_name, threading.RLock())
    with lock, leases.hold(sandbox_name, pid, sid, "prod", label):
        reset(pid, sid, profiles=("prod",))
        try:
            with profile("prod"):
                yield
        finally:
            _quiet_reset(pid, sid, "prod")


def _quiet_reset(pid: str, sid: str, prof: str) -> None:
    try:
        reset(pid, sid, profiles=(prof,))
    except Exception as e:  # a leftover is removed as idle (app/workspace/idle.py)
        from ..core import store
        store.emit(pid, "warn", f"could not remove the sandbox {name(pid, sid, prof)}: {e}")


DEMO = "demo"  # the user's own sandbox and checkout (app/workspace/demo.py), apart from the loop's
ARENA = "attack"  # the exploiter's throwaway sandbox and checkout (app/workspace/arena.py); "attack-F2" for a feature
_cut_off: set[str] = set()  # names of the sandboxes that have no network


def arena_box(sid: str = "") -> str:
    """The workspace the code of `sid` ('' main, or a feature) is attacked in."""
    return f"{ARENA}-{sid}" if sid else ARENA


def is_arena(sid: str) -> bool:
    return sid == ARENA or sid.startswith(f"{ARENA}-")


def cut_off(pid: str, sid: str, prof: str) -> None:
    """Take the workspace's running `prof` sandbox off every network. It stays so for any sandbox of this workspace
    that is made or started later, whatever its profile (a command could change the playbooks and so get a new one).
    Raises SandboxError when it still has a network."""
    with _guard:
        _cut_off.update(name(pid, sid, p) for p in playbooks.PROFILES)
    _disconnect(_docker().containers.get(name(pid, sid, prof)))


def allow_network(pid: str, sid: str) -> None:
    """The next sandbox of the workspace gets a network again (a running one that is cut off stays so)."""
    with _guard:
        _cut_off.difference_update(name(pid, sid, p) for p in playbooks.PROFILES)


def _networks(c) -> dict:
    return (c.attrs.get("NetworkSettings") or {}).get("Networks") or {}


def _disconnect(c) -> None:
    c.reload()
    for net in list(_networks(c)):
        _docker().networks.get(net).disconnect(c, force=True)
    c.reload()
    if _networks(c):
        raise SandboxError(f"{c.name} could not be taken off the network: {', '.join(_networks(c))}")


LEAF_SEP = "."  # a leaf's workspace is "F1.TKT-7": feature ids and ticket ids never hold a dot


def leaf_box(sid: str, tid: str) -> str:
    """The workspace of leaf `tid` of feature `sid` built in a clone of its own (app/workspace/leafclones.py)."""
    return f"{sid}{LEAF_SEP}{tid}"


def split_leaf(box: str) -> tuple[str, str] | None:
    """(feature, leaf) of a leaf's workspace, None for any other."""
    sid, sep, tid = box.partition(LEAF_SEP)
    return (sid, tid) if sep and sid and tid else None


def _rel(sid: str) -> str:
    """The workspace's folder inside the project's data: main, the user's demo, an arena, a feature's clone or the
    clone of one of its leaves."""
    if is_arena(sid):
        return f"{ARENA}/{sid}/workspace"
    if parts := split_leaf(sid):
        return f"features/{parts[0]}/leaves/{parts[1]}/workspace"
    return "workspace" if not sid else "demo/workspace" if sid == DEMO else f"features/{sid}/workspace"


def workspace_dir(pid: str, sid: str = "") -> Path:
    from ..core import store
    return Path(store.PROJECTS_DIR) / pid / _rel(sid)


def effective_profile(pid: str, sid: str = "", prof: str | None = None) -> str:
    """The profile a command gets: prod only once the project has ansible/prod.yml, else dev stands in."""
    prof = prof or _profile.get()
    return prof if prof == "dev" or playbooks.has_profile(workspace_dir(pid, sid), prof) else "dev"


def state_root(pid: str) -> Path:
    """Where the project's sandboxes keep their Terraform state."""
    from ..core import store
    return Path(store.PROJECTS_DIR) / pid / "infra"


def uses_terraform() -> bool:
    return shutil.which(str(config.TERRAFORM_BIN)) is not None


def key_for(cwd: Path) -> tuple[str, str] | None:
    """(project id, feature id) of the workspace cwd is in: feature '' for the main workspace, DEMO for the user's
    demo, arena_box(...) for the exploiter's, leaf_box(...) for a leaf's clone; None outside one."""
    from ..core import store
    try:
        rel = Path(cwd).resolve().relative_to(Path(store.PROJECTS_DIR).resolve())
    except ValueError:
        return None
    parts = rel.parts
    if len(parts) >= 2 and parts[1] == "workspace":
        return parts[0], ""
    if len(parts) >= 3 and parts[1] == DEMO and parts[2] == "workspace":
        return parts[0], DEMO
    if len(parts) >= 6 and parts[1] == "features" and parts[3] == "leaves" and parts[5] == "workspace":
        return parts[0], leaf_box(parts[2], parts[4])
    if len(parts) >= 4 and parts[1] in ("features", ARENA) and parts[3] == "workspace":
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
    return f"projects/{pid}/{_rel(sid)}"


def _mounts(pid: str, sid: str = "") -> list[provision.Mount]:
    """Only the workspace (main, or the feature's clone), read-write."""
    ws = subpath(pid, sid)
    if DATA_VOLUME:
        return [{"type": "volume", "source": DATA_VOLUME, "target": "/workspace", "subpath": ws}]
    return [{"type": "bind", "source": str(Path(DATA_HOST_PATH) / ws), "target": "/workspace"}]


def _labels(pid: str, sid: str, env_tag: str) -> dict[str, str]:
    return {LABEL: pid, "loopsmith.feature": sid, "loopsmith.mounts": MOUNTS, "loopsmith.desktop": "1",
            "loopsmith.image": config.SANDBOX_IMAGE, "loopsmith.env": env_tag}


def spec(pid: str, sid: str, prof: str, image: str, env_tag: str) -> provision.SandboxSpec:
    """What the sandbox of this workspace and profile is (the image CMD starts the desktop)."""
    return provision.SandboxSpec(
        name=name(pid, sid, prof), image=image, mounts=_mounts(pid, sid), labels=_labels(pid, sid, env_tag),
        env={"CI": "1", "TERM": "dumb", "HOME": "/root", "DISPLAY": DISPLAY}, hostname="sandbox", shm_size="256m",
        memory=config.SANDBOX_MEMORY or None, cpus=float(config.SANDBOX_CPUS) if config.SANDBOX_CPUS else None)


def _lock_for(key: str) -> threading.Lock:
    with _guard:
        return _locks.setdefault(key, threading.Lock())


def _current(c, env_tag: str) -> bool:
    """The container matches what it should be now (mount layout, desktop, base image, provisioned playbooks)."""
    want = _labels("", "", env_tag)
    return all(c.labels.get(k, want[k] if k == "loopsmith.image" else "") == want[k]
               for k in ("loopsmith.mounts", "loopsmith.desktop", "loopsmith.image", "loopsmith.env"))


def _create(s: provision.SandboxSpec, pid: str) -> None:
    """Create the sandbox: with Terraform when it is installed, else with the Docker SDK."""
    if uses_terraform():
        tf.apply(provision.get(), s, state_root(pid))
        return
    m = s.mounts[0]
    mount: dict[str, object] = {"Type": m["type"], "Source": m["source"], "Target": m["target"]}
    if m.get("subpath"):
        mount["VolumeOptions"] = {"Subpath": m["subpath"]}
    _docker().containers.create(
        s.image, name=s.name, working_dir=s.working_dir, labels=s.labels, init=s.init, mounts=[mount],
        hostname=s.hostname, shm_size=s.shm_size, mem_limit=s.memory,
        nano_cpus=int(s.cpus * 1e9) if s.cpus else None, environment=s.env)


def _destroy(sandbox_name: str, pid: str) -> None:
    """Remove a sandbox however it was made (its Terraform state, or the bare container)."""
    import docker
    if (state_root(pid) / sandbox_name / tf.CONFIG_FILE).exists() and uses_terraform():
        try:
            tf.destroy(sandbox_name, state_root(pid))
            return
        except SandboxError:  # its state or provider is broken: the container is what has to go
            pass
    try:
        _docker().containers.get(sandbox_name).remove(force=True)
    except docker.errors.NotFound:
        pass
    tf_dir = state_root(pid) / sandbox_name
    if tf_dir.exists():
        shutil.rmtree(tf_dir, ignore_errors=True)


def ensure(pid: str, sid: str = "", prof: str | None = None):
    """Return the running sandbox container of the project's main workspace (or feature sid's clone) for the
    profile (default: the current one), creating and provisioning it if needed."""
    import docker
    prof = effective_profile(pid, sid, prof)
    sandbox_name = name(pid, sid, prof)
    env_tag = playbooks.env_tag(pid, prof, workspace_dir(pid, sid), config.SANDBOX_IMAGE)
    client = _docker()
    with _lock_for(sandbox_name):
        try:
            c = client.containers.get(sandbox_name)
        except docker.errors.NotFound:
            c = None
        if c is not None and not _current(c, env_tag):  # older layout, or the playbooks changed: a new one
            _destroy(sandbox_name, pid)
            c = None
        if c is None:
            ensure_image()
            image = _start_image(env_tag)
            _create(spec(pid, sid, prof, image, env_tag), pid)
            c = client.containers.get(sandbox_name)
            if c.status != "running":
                c.start()
            if env_tag and image == config.SANDBOX_IMAGE:
                _provision(pid, sid, prof, sandbox_name, env_tag)
            elif not env_tag:
                _apply_env_script(pid, c)
        elif c.status != "running":
            c.start()
        if sandbox_name in _cut_off:  # whatever made or started it: an attack never reaches the network
            _disconnect(c)
        return c


def _start_image(env_tag: str) -> str:
    """The image a new sandbox starts from: the provisioned one of its playbooks; where those failed before, the
    sandbox as far as they got (playbooks.failed_tag: they are not run again until they change, DevOps fixes them);
    else the base image, and the playbooks run."""
    if not env_tag:
        return config.SANDBOX_IMAGE
    p = provision.get()
    if p.image_exists(env_tag):
        return env_tag
    if p.image_exists(failed := playbooks.failed_tag(env_tag)):
        return failed
    return config.SANDBOX_IMAGE


def _provision(pid: str, sid: str, prof: str, sandbox_name: str, env_tag: str) -> None:
    """Apply the profile's playbooks in a fresh sandbox and save it as the project's provisioned image."""
    from ..core import store
    kinds = playbooks.kinds_for(workspace_dir(pid, sid), prof)
    p = provision.get()
    code, out = p.exec(sandbox_name, ["bash", "-lc", playbooks.apply_command(kinds)], workdir="/workspace",
                       env={"CI": "1", "TERM": "dumb"}, timeout=PROVISION_TIMEOUT)
    if code != 0:
        store.emit(pid, "warn", f"sandbox {sandbox_name}: the playbooks ({'+'.join(kinds)}) failed (exit {code}); "
                                f"later sandboxes start from where they stopped and do not run them again until "
                                f"the playbooks change:\n{out[-1500:]}")
        note = f"the playbooks ({'+'.join(kinds)}) failed (exit {code}):\n{out[-1500:]}"
        p.exec(sandbox_name, ["bash", "-c", f"mkdir -p {shlex.quote(str(Path(PROVISION_NOTE).parent))} && "
                                            f"printf '%s\\n' {shlex.quote(note)} > {PROVISION_NOTE}"],
               workdir="/workspace", timeout=30)
        _keep(pid, prof, sandbox_name, playbooks.failed_tag(env_tag))
        return
    _keep(pid, prof, sandbox_name, env_tag)
    store.emit(pid, "info", f"sandbox {sandbox_name}: provisioned with {'+'.join(kinds)}, cached as {env_tag}")


_WORKSPACES = ("workspace", "demo/workspace", "features/*/workspace", "features/*/leaves/*/workspace",
               f"{ARENA}/*/workspace")


def _in_use(pid: str, prof: str) -> set[str]:
    """The images of this profile some workspace of the project still starts from: its playbooks' tag, and that tag's
    failed one. Leaves built side by side can have playbooks of their own (one broke base.yml, the feature's is fine):
    pruning their images by "not the newest" made each evict the other's, and every sandbox ran the playbooks again."""
    root = workspace_dir(pid).parent
    tags = {playbooks.env_tag(pid, prof, ws, config.SANDBOX_IMAGE)
            for pattern in _WORKSPACES for ws in root.glob(pattern) if ws.is_dir()}
    return {t for tag in tags if tag for t in (tag, playbooks.failed_tag(tag))}


def _keep(pid: str, prof: str, sandbox_name: str, tag: str) -> None:
    """Save the sandbox as image `tag`; the profile's images no workspace starts from any more (older playbooks) go."""
    p = provision.get()
    p.snapshot(sandbox_name, tag)
    keep = _in_use(pid, prof) | {tag}
    for old in p.list_images(playbooks.image_prefix(pid, prof)):
        if old not in keep:
            p.remove_image(old)


ENV_SCRIPT = "/workspace/.loopsmith/sandbox/setup.sh"


def env_script_command() -> list[str]:
    """Runs the DevOps agent's old setup script if the project has one and no playbooks yet."""
    return ["bash", "-lc", f"[ ! -f {ENV_SCRIPT} ] || timeout -k 5 1800 bash {ENV_SCRIPT}"]


def _apply_env_script(pid: str, c) -> None:
    from ..core import store
    res = c.exec_run(env_script_command(), workdir="/workspace", environment={"CI": "1", "TERM": "dumb"})
    if res.exit_code:
        out = (res.output or b"").decode("utf-8", "replace")
        store.emit(pid, "warn", f"sandbox recreated, but the environment script failed (exit {res.exit_code}):\n"
                                f"{out[-1500:]}")


def run(pid: str, cmd: str, timeout: int, sid: str = "") -> tuple[int, str]:
    return _exec(ensure(pid, sid), cmd, timeout)


def run_in_running(pid: str, cmd: str, timeout: int, sid: str) -> tuple[int, str]:
    """The command in a sandbox that runs already: it is never made or replaced for it (SandboxError instead)."""
    return _exec(_running(pid, sid), cmd, timeout)


def _exec(c, cmd: str, timeout: int) -> tuple[int, str]:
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
        extra = _inventory(pid)
        c = _docker().containers.get(name(pid))
        return {**base, **extra, "state": c.status, "created": c.attrs.get("Created", ""),
                "desktop": c.status == "running" and c.labels.get("loopsmith.desktop") == "1"}
    except docker.errors.NotFound:
        return {**base, **extra, "state": "not created (starts with the first command)"}
    except Exception as e:  # noqa: BLE001
        return {**base, "state": f"error: {e}"}


def boxes(pid: str) -> list[dict]:
    """All of the project's sandboxes: main, features, the demo, prod."""
    found = [{"name": c.name, "state": c.status, "feature": c.labels.get("loopsmith.feature", ""),
              "env": c.labels.get("loopsmith.env", ""), "terraform": (state_root(pid) / c.name).is_dir()}
             for c in _docker().containers.list(all=True, filters={"label": f"{LABEL}={pid}"})]
    return sorted(found, key=lambda b: b["name"])


def _inventory(pid: str) -> dict:
    """The project's sandboxes and its provisioned images."""
    p = provision.get()
    images = [t for prof in playbooks.PROFILES for t in p.list_images(playbooks.image_prefix(pid, prof))]
    return {"sandboxes": boxes(pid), "images": images,
            "provisioner": "terraform" if uses_terraform() else "docker"}


def existing() -> list[tuple[str, str, str, str]]:
    """(project id, workspace: '' main / a feature id / DEMO, profile, container name) of every Loopsmith sandbox."""
    out = []
    for c in _docker().containers.list(all=True, filters={"label": LABEL}):
        out.append((c.labels.get(LABEL, ""), c.labels.get("loopsmith.feature", ""),
                    "prod" if c.name.endswith("-prod") else "dev", c.name))
    return out


def stop(pid: str):
    import docker
    try:
        _docker().containers.get(name(pid)).stop(timeout=5)
    except docker.errors.NotFound:
        pass


def reset(pid: str, sid: str = "", images: bool = False, profiles: tuple[str, ...] = tuple(playbooks.PROFILES)):
    """Throw the workspace's sandboxes away (dev and prod: installed packages, caches). Project files are untouched.
    images: also drop the project's provisioned images, so the playbooks run again. profiles: only those sandboxes
    (the prod check starts from a fresh prod sandbox)."""
    for prof in profiles:
        with _lock_for(name(pid, sid, prof)):
            _destroy(name(pid, sid, prof), pid)
    if images:
        p = provision.get()
        for prof in playbooks.PROFILES:
            for tag in p.list_images(playbooks.image_prefix(pid, prof)):
                p.remove_image(tag)


def remove_feature(pid: str, sid: str) -> None:
    """A feature's clone is gone: so is its sandbox. Quiet when sandboxes are off or Docker is unreachable."""
    if not enabled():
        return
    try:
        reset(pid, sid)
    except Exception as e:  # a leftover container is recreated or removed with the next reset
        from ..core import store
        store.emit(pid, "warn", f"could not remove the sandbox of {sid}: {e}")


def _running(pid: str, box: str = "", prof: str = "dev"):
    import docker
    if not enabled():
        raise SandboxError("sandboxes are off")
    try:
        c = _docker().containers.get(name(pid, box, prof))
    except docker.errors.NotFound:
        raise SandboxError("sandbox not started") from None
    if c.status != "running":
        raise SandboxError("sandbox not running")
    if c.labels.get("loopsmith.desktop") != "1":
        raise SandboxError("this sandbox has no desktop yet: reset it")
    return c


def screenshot(pid: str, quality: int = 70, box: str = "", prof: str = "dev") -> bytes:
    """JPEG of the sandbox's virtual desktop (the workspace `box`: '' main, a feature, DEMO). Never starts a stopped
    sandbox."""
    c = _running(pid, box, prof)
    shot = "/tmp/.loopsmith-shot.jpg"
    res = c.exec_run(["sh", "-c", f"scrot -o -z -q {int(quality)} {shot} >/dev/null 2>&1 && cat {shot}"],
                     environment={"DISPLAY": DISPLAY}, demux=True)
    out = (res.output or (None, None))[0] or b""
    if res.exit_code != 0 or not out:
        raise SandboxError("the desktop is not ready yet")
    return out


VNC_PORT = 5900


class PortStream:
    """Raw TCP stream to a port inside the sandbox (its VNC server, the app's web server), tunnelled through
    `docker exec socat` (stdin/stdout). Servers that listen on IPv6 only (Node's "localhost") are reached too."""

    def __init__(self, pid: str, box: str = "", prof: str = "dev", port: int = VNC_PORT):
        from docker.utils import socket as dsock
        c = _running(pid, box, prof)
        api = _docker().api
        connect = f"socat - TCP4:127.0.0.1:{int(port)} || exec socat - 'TCP6:[::1]:{int(port)}'"
        ex = api.exec_create(c.id, ["sh", "-c", connect], stdin=True, stdout=True, stderr=False, tty=False)
        self._dsock = dsock
        self._sock = api.exec_start(ex["Id"], socket=True)
        self._raw = getattr(self._sock, "_sock", self._sock)
        self._raw.settimeout(None)

    def read(self) -> bytes:
        """Next chunk from the port; b'' when the stream ended. Output is multiplexed (tty=False): 8-byte frames."""
        while True:
            try:
                kind, size = self._dsock.next_frame_header(self._sock)
                if size <= 0:
                    return b""
                data = self._dsock.read_exactly(self._sock, size)
            except (OSError, ValueError, self._dsock.SocketError):  # ValueError: close() from the other thread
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
APP_OUTPUT = "/tmp/loopsmith-app-output.log"  # what the app prints, for the console view
CONSOLE_CHARS = 40_000

# Runs detached in the sandbox. Stops the previous app (its whole process group), opens a terminal window on the
# desktop that runs $APP_CMD, then - for web apps - waits until it answers and opens $APP_URL in the browser.
_APP_SCRIPT = r"""
pidf=%(pidf)s
if [ -f "$pidf" ]; then
  pg=$(cat "$pidf"); kill -TERM -- "-$pg" 2>/dev/null; sleep 1; kill -KILL -- "-$pg" 2>/dev/null; rm -f "$pidf"
fi
[ "$APP_STOP_ONLY" = 1 ] && exit 0
cd /workspace
rm -f %(out)s
i=0  # a sandbox that was just created may still be starting its X server
while [ ! -S /tmp/.X11-unix/X99 ] && [ $i -lt 150 ]; do sleep 0.1; i=$((i + 1)); done
setsid xterm -geometry 120x32+0+0 -T "Loopsmith app" -e bash -lc \
  'echo "\$ $APP_CMD"; echo; SHELL=/bin/bash script -qefc "$APP_CMD" %(out)s; c=$?; echo; \
   echo "[app exited with code $c - press Enter to close]"; read _' \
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
""" % {"pidf": APP_PID_FILE, "out": APP_OUTPUT}


def app_start(pid: str, command: str, url: str = "", ready: str = "", wait: int = 300, box: str = ""):
    """Start the project's app in a terminal window on the desktop of the workspace's sandbox (replacing a running
    one); box=DEMO: the user's demo."""
    if not command.strip():
        raise SandboxError("no start command")
    c = ensure(pid, box, "dev")
    if c.labels.get("loopsmith.desktop") != "1":
        raise SandboxError("this sandbox has no desktop yet: reset it")
    c.exec_run(["bash", "-c", _APP_SCRIPT], detach=True, workdir="/workspace",
               environment={"DISPLAY": DISPLAY, "APP_CMD": command, "APP_URL": url, "APP_READY": ready,
                            "APP_WAIT": str(int(wait)), "APP_STOP_ONLY": "0"})


def app_stop(pid: str, box: str = ""):
    """Stop the app started with app_start. No-op if the sandbox is not running."""
    try:
        c = _running(pid, box)
    except SandboxError:
        return
    c.exec_run(["bash", "-c", _APP_SCRIPT], environment={"APP_STOP_ONLY": "1"})


def app_running(pid: str, box: str = "") -> bool:
    try:
        c = _running(pid, box)
    except Exception:
        return False
    res = c.exec_run(["sh", "-c", f'[ -f {APP_PID_FILE} ] && kill -0 "$(cat {APP_PID_FILE})"'])
    return res.exit_code == 0


_ESCAPES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\^_=>])"  # colours, cursor
                      r"|[\x00-\x08\x0b\x0c\x0e-\x1f]")
_SCRIPT_LINES = re.compile(r"^Script (?:started|done) on .*\n?", re.M)


def plain_text(raw: str) -> str:
    """Terminal output as text: no colours or cursor codes, and of a redrawn line (progress bars) the last state."""
    text = _SCRIPT_LINES.sub("", _ESCAPES.sub("", raw.replace("\r\n", "\n")))
    return "\n".join(line.rstrip("\r").rsplit("\r", 1)[-1] for line in text.split("\n"))


def app_output(pid: str, box: str = "") -> str:
    """The end of what the app started with app_start printed; '' when its sandbox is not running."""
    try:
        c = _running(pid, box)
    except SandboxError:
        return ""
    res = c.exec_run(["sh", "-c", f"tail -c {CONSOLE_CHARS} {APP_OUTPUT} 2>/dev/null"])
    return plain_text((res.output or b"").decode("utf-8", "replace"))
