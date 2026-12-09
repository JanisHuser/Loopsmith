"""What a sandbox is, independent of where it runs.

A `SandboxSpec` describes one sandbox container (image, mounts, labels, env, limits). A `Provider` turns a spec into
Terraform JSON (`render`) and handles what Terraform does not: running commands in a live sandbox, snapshotting it
into an image (the cached, provisioned image per project) and managing those images. Creating and destroying the
sandbox itself is Terraform's job (see `terraform.py`).

Mounts are read-write unless a mount asks for `read_only`.
"""
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypedDict


class SandboxError(Exception):
    """A sandbox could not be created, destroyed or used."""


class _MountRequired(TypedDict):
    type: Literal["volume", "bind"]
    source: str
    target: str


class Mount(_MountRequired, total=False):
    subpath: str  # volume mounts only: the directory inside the volume to mount
    read_only: bool


@dataclass
class SandboxSpec:
    name: str
    image: str
    mounts: list[Mount] = field(default_factory=list)
    labels: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    working_dir: str = "/workspace"
    cpus: float | None = None  # e.g. 4.0; None = no limit
    memory: str | None = None  # e.g. "6g", "512m"; None = no limit
    shm_size: str | None = None  # e.g. "256m"
    init: bool = True
    hostname: str | None = None


class Provider(Protocol):
    name: str

    def render(self, spec: SandboxSpec) -> dict[str, Any]:
        """The Terraform configuration (the content of main.tf.json) that creates this sandbox."""
        ...

    def exec(self, name: str, argv: list[str], workdir: str | None = None, env: dict[str, str] | None = None,
             timeout: int | None = None) -> tuple[int, str]:
        """Run argv in the running sandbox; (exit code, combined output). Exit 124 means it timed out."""
        ...

    def snapshot(self, name: str, tag: str) -> str | None:
        """Save the sandbox's current filesystem as image `tag`; the image id, or None if there is no such sandbox."""
        ...

    def image_exists(self, tag: str) -> bool:
        ...

    def remove_image(self, tag: str) -> None:
        """Remove the image; no error if it does not exist."""
        ...

    def list_images(self, prefix: str) -> list[str]:
        """Tags of all images whose tag starts with prefix."""
        ...
