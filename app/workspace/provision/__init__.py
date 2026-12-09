"""Sandbox provisioning: providers that describe and operate sandboxes, created and destroyed with Terraform.

`get(name)` returns the provider registered under that name (default: the SANDBOX_PROVIDER setting).
`terraform.apply(provider, spec, state_root)` / `terraform.destroy(name, state_root)` create and remove sandboxes.
"""
from collections.abc import Callable

from ...core import config
from .base import Mount, Provider, SandboxError, SandboxSpec
from .docker import DockerProvider

__all__ = ["Mount", "Provider", "SandboxError", "SandboxSpec", "get", "names"]

_FACTORIES: dict[str, Callable[[], Provider]] = {"docker": DockerProvider}
_instances: dict[str, Provider] = {}


def names() -> list[str]:
    return sorted(_FACTORIES)


def get(name: str | None = None) -> Provider:
    key = name or str(config.SANDBOX_PROVIDER)
    if key not in _FACTORIES:
        raise SandboxError(f"unknown sandbox provider {key!r} (known: {', '.join(names())})")
    if key not in _instances:
        _instances[key] = _FACTORIES[key]()
    return _instances[key]
