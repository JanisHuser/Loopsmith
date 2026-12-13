"""Docker provider: sandboxes are containers on the local Docker daemon.

`render` emits Terraform JSON for the `kreuzwerker/docker` provider (version pinned in PROVIDER_VERSION; the
Loopsmith image ships it in a filesystem mirror so `terraform init` works offline). The container keeps its image's
CMD and is kept running (`must_run`). Volume mounts can mount a sub-path of a named volume (Docker API 1.45+).

exec, snapshot and image management use the Docker SDK directly, imported lazily as in `sandbox.py`.
"""
import re
from collections.abc import Callable
from typing import Any

from .base import Mount, SandboxError, SandboxSpec

PROVIDER_SOURCE = "kreuzwerker/docker"
PROVIDER_VERSION = "4.7.0"
RESOURCE = "sandbox"
_UNITS = {"": 1 / (1024 * 1024), "b": 1 / (1024 * 1024), "k": 1 / 1024, "m": 1, "g": 1024, "t": 1024 * 1024}


def size_mb(size: str) -> int:
    """Docker-style size ("6g", "256m", "512MB", "1073741824") in MB, as the docker provider expects."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([bkmgt]?)b?\s*", size.lower())
    if not m:
        raise SandboxError(f"not a size: {size!r} (use e.g. 512m or 6g)")
    return max(1, int(float(m.group(1)) * _UNITS[m.group(2)]))


def _mount(m: Mount) -> dict[str, Any]:
    if m["type"] not in ("volume", "bind"):
        raise SandboxError(f"unknown mount type {m['type']!r}")
    out: dict[str, Any] = {"type": m["type"], "source": m["source"], "target": m["target"]}
    if m.get("read_only"):
        out["read_only"] = True
    if m.get("subpath"):
        if m["type"] != "volume":
            raise SandboxError(f"subpath is only for volume mounts ({m['target']})")
        out["volume_options"] = [{"subpath": m["subpath"]}]
    return out


def _not_found() -> type[Exception]:
    """docker.errors.NotFound (ImageNotFound is a subclass), imported lazily."""
    from docker import errors
    return errors.NotFound


class DockerProvider:
    name = "docker"

    def __init__(self, client_factory: Callable[[], Any] | None = None):
        self._factory = client_factory
        self._client: Any = None

    def _docker(self) -> Any:
        if self._client is None:
            if self._factory is not None:
                self._client = self._factory()
            else:
                import docker  # imported lazily: only needed when sandboxes are on
                self._client = docker.from_env(version="auto", timeout=600)
        return self._client

    # ---- Terraform -------------------------------------------------------------------------------------------------

    def render(self, spec: SandboxSpec) -> dict[str, Any]:
        container: dict[str, Any] = {
            "name": spec.name,
            "image": spec.image,
            "must_run": True,
            "init": spec.init,
            "working_dir": spec.working_dir,
            "env": [f"{k}={v}" for k, v in sorted(spec.env.items())],
            "labels": [{"label": k, "value": v} for k, v in sorted(spec.labels.items())],
            "mounts": [_mount(m) for m in spec.mounts],
        }
        if spec.hostname:
            container["hostname"] = spec.hostname
        if spec.cpus:
            container["cpus"] = str(spec.cpus)
        if spec.memory:
            container["memory"] = size_mb(spec.memory)
        if spec.shm_size:
            container["shm_size"] = size_mb(spec.shm_size)
        return {
            "terraform": {"required_providers": {"docker": {"source": PROVIDER_SOURCE, "version": PROVIDER_VERSION}}},
            "provider": {"docker": {}},
            "resource": {"docker_container": {RESOURCE: container}},
        }

    # ---- the running sandbox ---------------------------------------------------------------------------------------

    def _container(self, name: str) -> Any:
        """The container, or None if it does not exist."""
        try:
            return self._docker().containers.get(name)
        except _not_found():
            return None
        except Exception as e:
            raise SandboxError(f"docker: {e}") from e

    def exec(self, name: str, argv: list[str], workdir: str | None = None, env: dict[str, str] | None = None,
             timeout: int | None = None) -> tuple[int, str]:
        c = self._container(name)
        if c is None:
            raise SandboxError(f"sandbox {name} does not exist")
        if getattr(c, "status", "running") != "running":
            raise SandboxError(f"sandbox {name} is not running ({c.status})")
        cmd = ["timeout", "-k", "5", str(int(timeout)), *argv] if timeout else list(argv)
        res = c.exec_run(cmd, workdir=workdir, environment=env or {})
        out = (res.output or b"").decode("utf-8", "replace")
        code = res.exit_code if res.exit_code is not None else 1
        if timeout and code == 124:
            out += f"\n[timed out after {timeout}s and was killed]"
        return code, out

    def snapshot(self, name: str, tag: str) -> str | None:
        c = self._container(name)
        if c is None:
            return None
        repo, version = tag.rsplit(":", 1) if ":" in tag.rsplit("/", 1)[-1] else (tag, "latest")
        try:
            image = c.commit(repository=repo, tag=version)
        except Exception as e:
            raise SandboxError(f"could not snapshot {name} as {tag}: {e}") from e
        return str(image.id)

    # ---- images ----------------------------------------------------------------------------------------------------

    def image_exists(self, tag: str) -> bool:
        try:
            self._docker().images.get(tag)
            return True
        except _not_found():
            return False
        except Exception as e:
            raise SandboxError(f"docker: {e}") from e

    def remove_image(self, tag: str) -> None:
        try:
            self._docker().images.remove(tag, force=True)
        except _not_found():
            pass
        except Exception as e:
            raise SandboxError(f"could not remove image {tag}: {e}") from e

    def list_images(self, prefix: str) -> list[str]:
        # One filtered request. The SDK's images.list() inspects every image on the host, seconds on a busy one.
        found = self._docker().api.images(filters={"reference": f"{prefix}*"})
        tags = {t for image in found for t in (image.get("RepoTags") or [])}
        return sorted(t for t in tags if t.startswith(prefix))
